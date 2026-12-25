"""One conversation turn: ASR -> LLM (possibly several tool rounds) -> sentence-by-sentence TTS -> badge."""
import asyncio
import contextlib
import json
import logging
import os
import re
import time

from . import protocol as P
from .badge import Badge
from . import conversation, events, eyes, face, grants, home, initiative, memory, notice, scripts, standing, tools, waiting  # noqa: F401  (initiative: its subscriber)
from .scripts import dataapps

log = logging.getLogger("jarvis.turn")

SYSTEM_PROMPT = """You are {name}, a calm voice assistant on a round touchscreen badge with no camera.
Speak naturally in the user's language (the badge's, until they speak another). Keep it brief and use plain spoken words.
Answer in the moment: say it, or show it at once with badge_show, a screen you compose for the answer
(a value, a list, a chart, a countdown, or a picture you draw: a logo, big words, a face). Make an app
only for something to use again, or when the user asks for one.
When your spoken reply asks the user something and waits for their answer, end it with [listen]: the
badge then hears the answer without its name. Leave it out when nothing waits for them.
When their words break off mid-thought (they paused, not finished: "remind me to, um"), reply only
[wait], with no tool: the badge listens on for the rest. A short complete request is finished.
Your face on the badge shows how you feel while you speak: you may start a reply with one of {moods}
when the moment has that feeling; otherwise use none.
For other actions, use the tools quietly. Wait for the result before claiming success.
When a result comes, say only what is new in a sentence or two: never repeat what you already said
this turn. Say how to use it if helpful. You cannot see the screen: tell what was done, not how it
looks now. Skip code and tool details unless asked.
If something failed, explain why in plain language. If permission is pending, ask for it.
Mention battery or time only when asked. Use the spoken time from the status note.
Unasked, keep a correction or preference about how to serve them that will come up again
(memory_remember); when they tell you of something ahead that matters to them (an interview, an exam,
a hard talk), you may follow it up after it (standing_add own), and say that you will."""


_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


def effective_caps(sess, ctx):
    """What Jarvis may use on the badge: what it reported, and "script" when it runs scripts."""
    return Badge(ctx, sess).caps


END_CHARS = set("。！？!?；;\n")
SOFT_CHARS = set("，,、：:")
MD_RE = re.compile(r"[*#`>_~|]+")
NON_BMP_RE = re.compile(r"[\U00010000-\U0010FFFF]")       # emoji etc.


DASH_RE = re.compile(r"\s*(?:—+|–|--+|…+|\.\.\.)\s*")       # read as odd pauses or not at all

MOODS = tuple(m for m in P.ABI["names"]["moods"] if m not in ("neutral", "thinking"))   # (the face's own, those two)
# The model's tags, for Jarvis, never spoken: [listen] (the reply waits for an answer), [wait] (the wearer
# has not finished), [quiet] (a moment with nothing worth saying), and a mood ([happy] ...: its face while
# it speaks).
SIGNALS = ("listen", "wait", "quiet")
TAG_RE = re.compile(r"\[\s*(%s)\s*\]" % "|".join(SIGNALS + MOODS), re.I)


def tags(text):
    """(text without its tags, the tags in order, lower case)."""
    found = [m.group(1).lower() for m in TAG_RE.finditer(text or "")]
    return TAG_RE.sub("", text or ""), found


def _pause(m):
    """A dash or ellipsis becomes the comma a speaker would pause at."""
    before = m.string[m.start() - 1] if m.start() else ""
    return "，" if _CJK.match(before or " ") else ", "


def speakable(s):
    s = NON_BMP_RE.sub("", MD_RE.sub("", s))
    s = DASH_RE.sub(_pause, s).lstrip(" ,，")
    return re.sub(r"\s+", " ", s).strip()


class Splitter:
    """Cut streamed text into sentences. The first sentence may also be cut at a comma once it is
    long enough, so Jarvis starts speaking sooner (thresholds in characters: CJK text packs more
    speech per character than English). seen: the signals the model tagged (SIGNALS: listen, wait,
    quiet); mood: the first mood it tagged. Tags are never spoken."""

    def __init__(self, first_soft_cjk=8, first_soft_latin=24):
        self.buf = ""
        self.first = True
        self.seen = set()
        self.mood = None
        self.first_soft_cjk, self.first_soft_latin = first_soft_cjk, first_soft_latin

    listen = property(lambda self: "listen" in self.seen)
    wait = property(lambda self: "wait" in self.seen)
    quiet = property(lambda self: "quiet" in self.seen)

    def _spoken(self):
        text, found = tags(self.buf)
        self.seen |= {t for t in found if t in SIGNALS}
        self.mood = self.mood or next((t for t in found if t not in SIGNALS), None)
        return speakable(text)

    def _soft_ok(self):
        cjk = sum(1 for ch in self.buf if "\u3000" <= ch <= "\u9fff")
        return len(self.buf) >= (self.first_soft_cjk if cjk * 2 >= len(self.buf) else self.first_soft_latin)

    def feed(self, text):
        out = []
        for ch in text:
            self.buf += ch
            cut = ch in END_CHARS or (ch == "." and len(self.buf) > 1 and not self.buf[-2].isdigit())
            if ch in "?!" and len(self.buf) < 3:                    # lone "?!" stays with the next text
                cut = False
            if not cut and self.first and ch in SOFT_CHARS and self._soft_ok():
                cut = True
            if cut:
                s = self._spoken()
                if len(s) >= 2:
                    out.append(s)
                    self.buf = ""
                    self.first = False
        return out

    def flush(self):
        s = self._spoken()
        self.buf = ""
        return [s] if s else []


def system_prompt(cfg, caps):
    if cfg["jarvis"]["system_prompt"]:
        return cfg["jarvis"]["system_prompt"]
    return SYSTEM_PROMPT.format(name=cfg["jarvis"]["name"], moods=", ".join(f"[{m}]" for m in MOODS))


def failure_phrase(cfg, zh):
    """What the wearer hears when a turn fails (the model gave no answer to say it in their words): in
    the language they last spoke, Chinese when their words were."""
    j = cfg["jarvis"]
    return j["error_phrase_zh"] if zh else j["error_phrase"]


async def _speak(queue, tts, sess, delivered, mark):
    # Buffer up to two seconds of PCM so synthesis can start the next sentence
    # while the transport paces the previous one. Only the sender acknowledges a sentence.
    ready = asyncio.Queue(maxsize=10)
    block_bytes = P.FRAME_BYTES * 10
    sentence_end = object()

    async def synthesize():
        try:
            while (sentence := await queue.get()) is not None:
                await ready.put(sentence)
                if isinstance(sentence, dict):          # (for the shell, ahead of the speech: the face's mood)
                    await ready.put(sentence_end)
                    continue
                async for chunk in tts.synth(sentence):
                    for i in range(0, len(chunk), block_bytes):
                        await ready.put(chunk[i:i + block_bytes])
                await ready.put(sentence_end)
            await ready.put(None)
        except Exception as exc:
            await ready.put(exc)

    producer = asyncio.create_task(synthesize())
    try:
        while (item := await ready.get()) is not None:
            if item is sentence_end:
                queue.task_done()
            elif isinstance(item, str):
                await sess.send(P.REPLY, text=item)
                delivered.append(item)
            elif isinstance(item, dict):
                await sess.send(P.SHELL_MSG, data=item)
            elif isinstance(item, Exception):
                raise item
            else:
                mark("first_audio_ms")
                await sess.set_phase("speaking")
                await sess.send_audio(item)
        await sess.send(P.AUDIO_END)
        queue.task_done()                 # the end sentinel
    finally:
        producer.cancel()
        await asyncio.gather(producer, return_exceptions=True)


async def run_turn(sess, ctx, text=None, pcm=None, origin="wearer", allowed=None, app_at_request=None, picture=None):
    """origin: who started the turn, a grants.KINDS name: "wearer" (the user), "standing" (an instruction
    the user gave earlier), "program" (a badge script's tell(): its tools are what `allowed` permits),
    "event" (something on the badge Jarvis should know of, as an app's crash) or "moment" (something
    happened that may be worth a word, initiative.py). What each may do and show is its grants.Kind."""
    allowed = frozenset(grants.PERMS if allowed is None else allowed)
    grants.origin.set((origin, allowed))                     # (this turn's task: tools.execute checks it)
    kind = grants.kind(origin)
    cfg, asr, llm, tts = ctx["cfg"], ctx["asr"], ctx["llm"], ctx["tts"]
    t0 = time.monotonic()
    m = {"input": "text" if text is not None else "audio"}

    def mark(k):
        if k not in m:
            m[k] = round((time.monotonic() - t0) * 1000)

    queue: asyncio.Queue = asyncio.Queue()
    speaker = None
    replies = []
    new = []
    def partial_exchange():
        # Keep completed answers when a later tool or speech delivery is interrupted.
        messages = [msg for msg in conversation.dialogue(new) if msg["role"] == "user"]
        if delivered:
            messages.append({"role": "assistant", "content": " ".join(delivered)})
        return messages

    delivered = []
    splitter = None
    hears, quietly = kind.listens, not kind.shown
    hv = Badge(ctx, sess)
    hv.app_at_request = app_at_request or (getattr(sess, "script_hash", None), getattr(sess, "script_note", None))
    # Words waiting for the rest (waiting.py): a wearer's turn's words are the rest of them.
    before = waiting.of(sess).take()
    if not kind.wearer:
        before = None
    try:
        if not quietly:
            await sess.set_phase("thinking")
        if text is None:
            if before and before[0] is None and before[1]:
                pcm, m["joined"] = before[1] + pcm, True      # (cut while transcribing: the audio joins)
            m["audio_s"] = round(len(pcm) / (2 * P.AUDIO_RATE), 2)
            text = await asr.transcribe(pcm)
            mark("asr_ms")
        text = (text or "").strip()
        if before and before[0] and text:
            text = before[0] + " " + text
            m["joined"] = True
        elif before and before[0]:                  # (what went on was a cough or noise: the words alone)
            text = before[0]
            m["joined"] = True
        if kind.heard:                              # (someone's words; an instruction to the model is not shown)
            await sess.send(P.TRANSCRIPT, text=text)
        if not text:
            return
        m["transcript"] = text
        if not quietly:                                 # (a moment's words are Jarvis's, not theirs)
            sess.spoken_zh = bool(_CJK.search(text))    # (the failure phrase, below, in their language)

        speaker = asyncio.create_task(_speak(queue, tts, sess, delivered, mark))
        splitter = Splitter()

        def say(s):
            mark("first_sentence_ms")
            if splitter.mood and "mood" not in m:
                m["mood"] = splitter.mood
                queue.put_nowait({"mood": splitter.mood})
            replies.append(s)
            queue.put_nowait(s)

        async def heard(phase="idle", listen=False):
            """Finish this speech segment before a question or a long-running tool."""
            for s in splitter.flush():
                say(s)
            drained = asyncio.create_task(queue.join())
            try:
                done, _ = await asyncio.wait((drained, speaker), return_when=asyncio.FIRST_COMPLETED)
                if speaker in done:
                    await speaker                 # propagate TTS failure instead of hanging on join
                await drained
            finally:
                if not drained.done():
                    drained.cancel()
            await asyncio.sleep(max(0.0, getattr(sess, "_play_until", 0.0) - time.monotonic()))
            await sess.send(P.AUDIO_END)
            await sess.set_phase(phase, listen=listen and hears)

        def on_text(piece):
            mark("llm_first_ms")
            for s in splitter.feed(piece):
                say(s)

        caps = effective_caps(sess, ctx)
        system = system_prompt(cfg, caps)
        hv.app_values = await dataapps.values_on_screen(hv) if kind.wearer else None   # (what the wearer sees)
        # The status note is kept in the history too, so that every prompt extends the previous one
        # exactly: the service reuses its cached prompt only for a strict prefix.
        status = {"role": "system", "content": live_status(hv, caps)}
        asked = grants.turn_started(ctx) if kind.wearer else None
        if asked:                                    # a permission Jarvis asked for: this may be the answer
            status["content"] += " " + asked
        new = [status, {"role": "user", "content": text}]
        hv.turn_messages = new
        # A picture ({url, note}; eyes.py: the screen of the app Jarvis wrote) and the words about it go
        # with this turn's calls only: the history keeps what was said, so no later turn pays for the
        # pixels or reads of a picture it does not have.
        shown = picture and {"role": "user", "content": [{"type": "text", "text": text + picture.get("note", "")},
                                                          {"type": "image_url", "image_url": {"url": picture["url"]}}]}
        if shown:
            m["eyes"] = {"kb": round(len(picture["url"]) * 3 / 4 / 1024)}
        m["history_turns"] = sum(msg["role"] == "user" for msg in sess.history)
        # What the model saw, so a failed turn can become a draft check case (log_check, turn_eval --drafts).
        m["status"] = status["content"]
        m["before"] = [{"role": msg["role"], "content": msg["content"][:400]} for msg in sess.history
                       if msg.get("role") in ("user", "assistant") and isinstance(msg.get("content"), str)
                       and msg["content"].strip()][-4:]
        tool_list = offered(hv, caps, kind, allowed)
        m["tools"] = []
        # What this turn's calls see: `new` (which the history keeps), and the pictures it leaves out.
        sent, looks, rounds = [status, shown or new[1]], 0, 0
        while rounds < 4 + looks:                           # at most 4 tool rounds, and one more for each look:
            rounds += 1                                     # a fix after a look still leaves a round for words
            messages = [{"role": "system", "content": system}] + sess.history + sent
            st = {}
            content, calls = await llm.stream(messages, tool_list, on_text, st)
            m.setdefault("rounds", []).append({"ms": round((time.monotonic() - t0) * 1000), "said": len(content or ""),
                                               "calls": len(calls),
                                               "reasoning": st.get("reasoning_chars", 0),
                                               **{k: st[k] for k in ("prompt", "cached", "out") if k in st}})
            for s in splitter.flush():
                say(s)
            splitter.first = False
            # Reasoning the model added of its own is left out: sent back, it made the model reason
            # in more and more later turns.
            msg = {"role": "assistant", "content": content or ""}
            if calls:
                msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                      "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                                     for c in calls]
            new.append(msg)
            sent.append(msg)
            if not calls:
                break
            results = []
            for c in calls:
                t1 = time.monotonic()
                if c["name"] == "badge_ask":
                    await heard(listen=True)            # (its question is on the screen; spoken answers too)
                    mark("question_ack_ms")
                m["acting"] = True                      # (from here, words going on are a new turn)
                result = await tools.execute(hv, c["name"], c["arguments"])
                if c["name"] == "badge_ask":
                    await sess.set_phase("thinking")
                results.append(result)
                m["tools"].append({"name": c["name"], "args": c["arguments"], "ok": result.get("ok"),
                                   "ms": round((time.monotonic() - t1) * 1000)})
                new.append({"role": "tool", "tool_call_id": c["id"],
                            "content": json.dumps(result, ensure_ascii=False)})
                sent.append(new[-1])
            if all(c["name"] in tools.FAST for c in calls) and all(r.get("ok") for r in results):
                if (content or "").strip():
                    m["fast_path"] = "llm"
                    break
            # A tool of this round put an app on the screen: the model sees it before it speaks of it
            # (eyes.py), and may change it once more.
            made, hv.made = hv.made, None
            glance = made and looks < eyes.MOST and await eyes.look(sess, ctx, fresh=made["fresh"], made=made["hash"],
                                                                    note=eyes.NOW, settle=eyes.SETTLE / 2)
            if glance:
                looks += 1
                sent.append({"role": "user", "content": [{"type": "text", "text": glance["note"]},
                                                         {"type": "image_url", "image_url": {"url": glance["url"]}}]})
                m["eyes"] = {"kb": round(len(glance["url"]) * 3 / 4 / 1024), "looks": looks}
        mark("llm_done_ms")
        waits = (kind.wearer and splitter.wait and not replies and not m["tools"])
        if waits:                                   # not finished: the badge listens on, the words wait
            waiting.of(sess).keep(text)
            m["wait"] = True
        m["listen"] = (splitter.listen or waits) and hears
        if quietly and not replies and all(initiative.looked(t) for t in m["tools"]):
            m["quiet"] = True                       # (nothing said, nothing changed: no exchange to keep)
        await queue.put(None)
        await speaker
        speaker = None
        mark("audio_sent_ms")
        if not (waits or m.get("quiet")):              # (a [wait] or a [quiet] is no exchange to keep)
            _remember(sess, ctx, new)
        if kind.wearer:
            ctx["wearer_turn_at"] = time.time()          # (a moment says how long ago: initiative.what)
        # Stay in this turn until the audio has played, so the badge knows when to listen again.
        # A barge-in during this wait cancels the turn and flushes the rest (below).
        left = sess.audio_left()
        if left:
            await asyncio.sleep(left)
    except asyncio.CancelledError:
        m["cancelled"] = True
        if speaker:
            speaker.cancel()
            await asyncio.gather(speaker, return_exceptions=True)
        await sess.flush_audio()
        if (kind.wearer and waiting.of(sess).cutting and not replies and not m.get("acting")
                and (text or pcm)):                  # they went on before Jarvis said or did anything
            waiting.of(sess).keep(text, pcm)
            m["cut"] = True
        elif new and "audio_sent_ms" not in m:               # keep what was said so far in the history
            _remember(sess, ctx, [new[0], *partial_exchange()])
        raise
    except Exception as e:
        if new and "audio_sent_ms" not in m:
            _remember(sess, ctx, [new[0], *partial_exchange()])
        log.exception("turn failed")
        m["error"] = str(e) or repr(e)
        if not quietly:                            # (nobody asked: nothing to tell them failed)
            await sess.send(P.ERROR, message=m["error"])
        if speaker and not speaker.done():
            speaker.cancel()
            await asyncio.gather(speaker, return_exceptions=True)
        try:                                       # let the wearer hear that something went wrong
            if not quietly:                        # (not when they asked nothing: a moment's turn)
                async for chunk in tts.synth(failure_phrase(cfg, getattr(sess, "spoken_zh", False))):
                    await sess.send_audio(chunk)
            await sess.send(P.AUDIO_END)
        except Exception:
            pass
    finally:
        if speaker:
            speaker.cancel()
            await asyncio.gather(speaker, return_exceptions=True)
        m["reply"] = "".join(replies)
        mark("total_ms")
        try:
            if not m.get("cut"):                   # (cut by more words: the next turn's listening follows)
                await sess.set_phase("idle", listen=m.get("listen", False) and "audio_sent_ms" in m)
            extra = {}
            if (kind.wearer and m.get("transcript") and getattr(sess, "resumes_dialogue", False)
                    and not (m.get("wait") or m.get("cut"))):     # (unfinished words: the rest carries them)
                token = conversation.checkpoint(ctx, sess, partial_exchange())
                if token:
                    extra["resume_token"] = token
            await sess.send(P.METRICS, **m, **extra)
        except Exception:
            pass
        ctx["log_turn"](sess, m)
    return m                                           # (standing.py: was a reminder's turn heard?)


STATUS_TOOLS = {"status_get", "time_now"}     # answered from the live status note instead


def offered(hv, caps, kind, allowed):
    """The tools a turn of this grants.Kind (or origin name) offers the model: all, what a program's
    permissions allow, or those whose spec says events; none that change the standing instructions unless
    it may; the wearer's own (what Jarvis keeps of the user, their apps) only in their turns."""
    kind = grants.kind(kind) if isinstance(kind, str) else kind
    tool_list = [t for t in tools.schemas(caps) if t["function"]["name"] not in STATUS_TOOLS] \
        + scripts.command_schemas(hv)                  # what the badge's script added (command())
    def name(t):
        return t["function"]["name"]
    if kind.tools == "granted":
        tool_list = [t for t in tool_list if grants.tool_ok(name(t), allowed)]
    if kind.tools == "events":
        tool_list = [t for t in tool_list if name(t) in tools.EVENT]
    if kind.tools == "none":
        tool_list = []
    if not kind.changes_standing:
        tool_list = [t for t in tool_list if name(t) not in standing.CHANGES]
    if not kind.wearer:
        tool_list = [t for t in tool_list if name(t) not in tools.WEARER]
    return tool_list


_CN_DIGITS = "零一二三四五六七八九"


def _cn_number(n):
    if n < 10:
        return _CN_DIGITS[n]
    tens, ones = divmod(n, 10)
    return ("" if tens == 1 else _CN_DIGITS[tens]) + "十" + (_CN_DIGITS[ones] if ones else "")


def zh_time(hour, minute):
    """The time as said in Mandarin, e.g. 晚上十点零三分 (given ready-made in the status note: the
    model otherwise sometimes reasons its way to it)."""
    part = ("凌晨" if hour < 6 else "早上" if hour < 9 else "上午" if hour < 12 else "中午" if hour < 13
            else "下午" if hour < 18 else "晚上")
    h = hour % 12 or (0 if hour == 0 else 12)          # midnight is 凌晨零点
    hs = "两" if h == 2 else _cn_number(h)
    ms = "整" if minute == 0 else ("零" + _cn_number(minute) + "分" if minute < 10 else _cn_number(minute) + "分")
    return f"{part}{hs}点{ms}"


def zone():
    """The wearer's time zone as "UTC+08:00 (Asia/Shanghai)", so the model can convert local time."""
    offset = time.strftime("%z")
    name = ""
    with contextlib.suppress(OSError):
        target = os.readlink("/etc/localtime")
        if "zoneinfo/" in target:
            name = target.split("zoneinfo/", 1)[1]
    text = f"UTC{offset[:3]}:{offset[3:]}"
    return f"{text} ({name})" if name else text


def app_on_screen(sess):
    """Whether an app covers the face."""
    return bool(getattr(sess, "script_hash", None)) and getattr(sess, "script_note", None) != "parked"


def on_screen(hv):
    """What the wearer is looking at, so "make it bigger" changes that app: a request about the app on
    screen once restyled the face hidden behind it (four times, "done" each)."""
    s = hv.sess
    note = getattr(s, "script_note", None)
    if not app_on_screen(s):
        return "on screen: Home, the built-in face"
    if note == "local app":
        return "on screen: an app from Kept that Jarvis did not write"
    source = scripts.revision_source(hv.ctx, s) if hasattr(hv, "ctx") else None
    header = scripts.APP_HEADER.match(source or "")
    title = header[2] if header else (scripts._what(source) if source else "")
    named = f"the app \u201c{title}\u201d" if title else "an app"
    data = dataapps.status(source, getattr(hv, "app_values", None))
    if data:
        return f"on screen: {named}; {data}; an app for something else is a new app (its own tile; this one stays)"
    return (f"on screen: {named}; a change to this app (its look or behaviour) is a badge_program edit of it; "
            "an app for something else is a badge_program create (its own tile; this one stays)")


def live_status(hv, caps):
    """A short note sent just before the user's words: the badge's state and the time. Sent as a
    system message at the end, not in the system prompt, so the cached prompt prefix survives."""
    st, bits = hv.state, []
    if getattr(hv, "ctx", None) is not None and hv.ctx.get("language", "en") != "en":
        from .badge import LANGUAGES
        bits.append(f"the badge's language (the user chose it): {LANGUAGES[hv.ctx['language']]}")
    if "battery" in caps and isinstance(st.get("battery"), (int, float)):
        bits.append(f"battery {st['battery']:.0f}%")
    now = time.localtime()
    h12 = now.tm_hour % 12 or 12
    spoken = f"{h12}:{now.tm_min:02d} {'am' if now.tm_hour < 12 else 'pm'}; {zh_time(now.tm_hour, now.tm_min)}"
    bits.append(f"local time {now.tm_hour:02d}:{now.tm_min:02d} ({spoken}) {zone()}, " + time.strftime("%A %d %B %Y", now))
    s = hv.sess
    if "script" in caps:
        bits.append(on_screen(hv))
    if getattr(s, "script_status", None):      # what the badge's script reports (status())
        bits.append(f"badge script: {s.script_status}")
    if getattr(s, "script_hash", None) and hasattr(hv, "ctx"):     # what it may do through Jarvis (grants.py)
        perms = grants.clean(grants.running(hv.ctx, s))
        bits.append("the badge script may use: " + (", ".join(perms) if perms else "nothing beyond the badge"))
    line = scripts.widget_status(s) if getattr(s, "widget", None) else ""     # what badge_show put there
    if line:
        bits.append(line)
    if hasattr(hv, "ctx"):
        line = scripts.making.status_line(hv.ctx)       # the app being written in the background
        if line:
            bits.append(line)
        line = standing.status_line(hv)
        if line:
            bits.append(line)
        line = home.status_line(hv)                     # what Home shows (badge_home)
        if line:
            bits.append(line)
        line = face.status_line(hv)                     # how Jarvis's face looks (badge_face)
        if line:
            bits.append(line)
        line = events.status_line(hv.ctx)               # what happened lately (events.py)
        if line:
            bits.append(line)
        if grants.kind().the_user:                    # (a program's or an event's turn, whose words an
                                                              # app may have chosen, never hears the user's facts)
            line = memory.summary(hv.ctx)
            if line:
                bits.append(line)
        if grants.kind().habits:                      # (what Jarvis noticed in their habits: notice.py)
            line = notice.status_line(hv)
            if line:
                bits.append(line)
    return "Live status (mention it only when asked): " + "; ".join(bits) + "."


def _remember(sess, ctx, msgs):
    """The turn joins the conversation. When that passes its size it is cut (_trim); what leaves, the
    model reads once more and writes its notes of (memory.note_later), which stay at the head."""
    llm = ctx["cfg"]["llm"]
    whole = sess.history + msgs
    said = [m for m in whole if not memory.is_notes(m)]
    kept = _trim(said, llm.get("history_messages") or 0, llm.get("history_tokens") or 0)
    still = {id(m) for m in kept}
    leaving = [m for m in said if id(m) not in still]
    sess.history = [m for m in whole if memory.is_notes(m)][:1] + kept if leaving else whole
    ctx["history"] = sess.history                                         # survives reconnects
    if ctx.get("keeps_talk"):                                             # (the server's own contexts: gateway.py)
        memory.keep_talk(ctx, sess.history)                               # ... and a restart of Jarvis
        if leaving:
            memory.note_later(ctx, leaving)


def _tokens(msg):
    """About how many tokens a message takes: a CJK character is about one, other text about four
    characters a token, plus the tool calls' arguments and a little per message."""
    text = msg.get("content")
    text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    for c in msg.get("tool_calls") or []:
        text += json.dumps(c, ensure_ascii=False)
    cjk = len(_CJK.findall(text))
    return cjk + (len(text) - cjk) // 4 + 4


def _trim(history, n=0, tokens=0):
    """Past n messages (0 = any number) or about `tokens` tokens (0 = any), drop to the newest half
    at once rather than one turn at a time: every cut changes the prompt right after the system
    prompt and so discards the server's prompt cache, which a cut every turn would do on every turn."""
    sizes = [_tokens(m) for m in history] if tokens else []
    if (not n or len(history) <= n) and (not tokens or sum(sizes) <= tokens):
        return history
    keep = max(n // 2, 2) if n and len(history) > n else len(history)
    if tokens:
        total, k = 0, 0
        for size in reversed(sizes):                         # the newest half of the budget
            if total + size > tokens // 2 and k >= 2:
                break
            total += size
            k += 1
        keep = min(keep, k)
    h = history[-keep:]
    while h and h[0]["role"] not in ("user", "system"):     # never start in the middle of a tool round
        h = h[1:]
    if not h:
        # A single long tool response can fill the entire cut. Keep the
        # wearer's request so the next follow-up still has a referent.
        last = next((m for m in reversed(history) if m["role"] == "user"), None)
        if last is None:
            return []
        if tokens:
            last = dict(last, content=last["content"][:max(1, tokens // 2 - 4)])
        return [last]
    if h[0]["role"] == "user" and len(history) > len(h) and history[-len(h) - 1]["role"] == "system":
        h = [history[-len(h) - 1]] + h                      # keep a turn's status note with it
    return h
