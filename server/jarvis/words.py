"""The badge's system words in the wearer's language, written by the model (badge_scripts/lib/lang.lua).

The English words are badge_scripts/words.txt. For a language chosen in the badge's Settings, the model
translates them once; the guard here keeps only what the shell can draw and fill (its %s and %t), and
the rest stays English. The table goes to the shell in parts of whole lines ({words: {lang, id, part,
parts, text}}), which it puts together and keeps in its store. Jarvis keeps it too, in <app_dir>/.words/<lang>.json, and writes it again only when the English
words change. The shell says which table it has (the id), so a table is sent once."""
import asyncio
import hashlib
import json
import logging
import re

from . import protocol as P
from .badge import LANGUAGES
from .scripts import install, screens

log = logging.getLogger("jarvis.words")

PROMPT = """You translate the words of a small round badge's own interface (its settings, status lines,
buttons and notices) from English into {language}. Answer with one JSON object: each English text given,
as a key, and its translation as the value, for every text. Keep each about as short as the English: the
screen is small (a button, a row, a status line). Keep %s and %t exactly as they are, once each: %s is
a value kept as it is (a name, a number), %t a word that is translated too. Keep names as they are:
Jarvis, Wi-Fi, USB, Mac, TLS, WebSocket, IP. Use the words phones use for their settings in {language}."""
SLOTS = re.compile(r"%[st]")
PART = 3000                     # bytes of words in one message to the shell (it puts the parts together)


def english(ctx):
    """The English words, in words.txt's order."""
    text = (install._dir(ctx) / "words.txt").read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.strip() and not line.startswith("#")]


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def guard(keys, got):
    """(the translations the shell can use, why each other one was left out). A translation is kept
    when it is one line of text the badge's font draws, with the key's %s and %t."""
    kept, why = {}, {}
    for key in keys:
        v = got.get(key) if isinstance(got, dict) else None
        if not isinstance(v, str) or not v.strip():
            why[key] = "missing"
        elif "\t" in v or "\n" in v:
            why[key] = "more than one line"
        elif sorted(SLOTS.findall(v)) != sorted(SLOTS.findall(key)):
            why[key] = f"must hold {' and '.join(SLOTS.findall(key)) or 'no %s or %t'}, as the English does"
        elif screens.undrawable(v):
            why[key] = f"the badge cannot draw {''.join(screens.undrawable(v))}"
        elif len(v) > 3 * len(key) + 12:
            why[key] = "far longer than the English"
        else:
            kept[key] = v.strip()
    return kept, why


def _json(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        got = json.loads(text)
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


async def translate(llm, code, keys):
    """The model's words for keys in the language, guarded; what it gets wrong it is asked again once."""
    language = LANGUAGES[code]
    system = {"role": "system", "content": PROMPT.format(language=language)}
    kept, ask, notes = {}, list(keys), ""
    for _ in range(2):
        st = {}
        text, _ = await llm.stream([system, {"role": "user", "content": notes + json.dumps(ask, ensure_ascii=False)}],
                                   None, lambda s: None, st, overrides={"temperature": 0.2, "max_tokens": 12000})
        log.info("words: %s: %d asked; tokens %s", code, len(ask), {k: st.get(k) for k in ("prompt", "cached", "out")})
        got, why = guard(ask, _json(text))
        kept.update(got)
        if not why:
            break
        ask = list(why)
        notes = "These need another try: " + "; ".join(f"{k!r}: {w}" for k, w in why.items()) + "\n"
    if not kept:
        raise ValueError("the model gave no usable words")
    left = [k for k in keys if k not in kept]
    if left:
        log.warning("words: %s: %d left in English: %s", code, len(left), left[:5])
    return kept


def _path(ctx, code):
    return install.app_dir(ctx) / ".words" / f"{code}.json"


def table(ctx, code):
    """The kept table for the language, made from today's English words: {id, text}, or None."""
    keys = english(ctx)
    try:
        kept = json.loads(_path(ctx, code).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(kept, dict) or kept.get("english") != _digest("\n".join(keys)):
        return None
    words = kept.get("words") or {}
    text = "".join(f"{k}\t{words[k]}\n" for k in keys if k in words)
    return {"id": _digest(text), "text": text}


def keep(ctx, code, words):
    p = _path(ctx, code)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"english": _digest("\n".join(english(ctx))), "words": words}, ensure_ascii=False,
                            indent=1), encoding="utf-8")


def offer(ctx, sess, code, have):
    """The shell is in language code and has the table `have` (its id, '' none): send it the words when
    they differ, writing them first (in the background: the model takes a while) when Jarvis has none."""
    if code not in LANGUAGES or code == "en":
        return
    t = table(ctx, code)
    if t and t["id"] == have:
        return
    writing = ctx.setdefault("words_writing", {})
    if t:
        asyncio.get_running_loop().create_task(_send(sess, code, t))
    elif code not in writing:
        writing[code] = asyncio.get_running_loop().create_task(_write(ctx, sess, code))


def parts(text, most=PART):
    """The table in parts of whole lines, each at most `most` bytes: a message the link carries easily."""
    out, cur = [], ""
    for line in text.splitlines(keepends=True):
        if cur and len((cur + line).encode("utf-8")) > most:
            out.append(cur)
            cur = ""
        cur += line
    return out + [cur] if cur else out


async def _send(sess, code, t):
    try:
        pieces = parts(t["text"])
        for i, piece in enumerate(pieces, 1):
            await sess.send(P.SHELL_MSG, data={"words": {"lang": code, "id": t["id"], "part": i,
                                                         "parts": len(pieces), "text": piece}})
        log.info("words: %s sent (%s, %d bytes)", code, t["id"], len(t["text"].encode("utf-8")))
    except Exception as e:                                     # noqa: BLE001 (it goes again next time)
        log.warning("words: %s not sent: %s", code, e)


async def _write(ctx, sess, code):
    try:
        keep(ctx, code, await translate(ctx["llm"], code, english(ctx)))
        if ctx.get("language") == code:                        # (still the badge's language: its link now)
            live = [s for s in (sess, *(ctx.get("sessions") or {}).values()) if not s.ws.closed]
            if live:
                await _send(live[-1], code, table(ctx, code))
    except Exception as e:                                     # noqa: BLE001 (tried again when chosen again)
        log.warning("words: %s not written: %s", code, e)
    finally:
        ctx.get("words_writing", {}).pop(code, None)
