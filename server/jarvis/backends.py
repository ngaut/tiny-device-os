"""The three backends: speech recognition (ASR), the language model (LLM) and speech synthesis (TTS).
All of them are HTTP services:
- LLM: an OpenAI-compatible chat service in the cloud (OpenAI by default)
- ASR / TTS: mlx-audio's OpenAI-compatible server (default 127.0.0.1:8001), or OpenAI's own ("openai")
mock / say / tone backends allow debugging without models.
"""
import asyncio
import json
import logging
import math
import os
import re
import shutil
import tempfile
import time

import aiohttp
import numpy as np

from . import audio
from .protocol import AUDIO_RATE

log = logging.getLogger("jarvis.backends")

# A service out of reach is known in seconds, not after the whole reply's timeout: the Mac's network may be
# down or just waking. The model is asked once more then (nothing was sent, so nothing is billed twice).
CONNECT_S = 6               # to connect
SILENT_S = 60               # between two pieces of a reply, the first included
_UNREACHED = (aiohttp.ClientConnectorError, aiohttp.ConnectionTimeoutError)


# ---------------------------------------------------------------- ASR
class ASR:
    def __init__(self, cfg, http: aiohttp.ClientSession):
        self.c, self.http = cfg, http

    async def warmup(self):
        if self.c["backend"] != "mlx":
            return
        try:
            await self.transcribe(b"\0\0" * 8000)          # the first request loads the model
            log.info("ASR model ready")
        except Exception as e:
            log.warning("ASR warm-up failed (the model will load on the first utterance): %r", e)

    async def transcribe(self, pcm16k: bytes) -> str:
        if self.c["backend"] == "mock":
            return self.c["mock_text"]
        form = aiohttp.FormData()
        form.add_field("file", audio.pcm_to_wav(pcm16k, AUDIO_RATE), filename="turn.wav", content_type="audio/wav")
        form.add_field("model", self.c["model"])
        form.add_field("response_format", "json")
        if self.c.get("language"):
            form.add_field("language", self.c["language"])
        async with self.http.post(self.c["url"] + "/audio/transcriptions", data=form, headers=_auth(self.c),
                                  timeout=aiohttp.ClientTimeout(total=self.c["timeout"])) as r:
            body = await r.text()
            if r.status != 200:
                raise RuntimeError(f"ASR server returned {r.status}: {body[:300]}")
        try:
            text = json.loads(body).get("text", "")
        except json.JSONDecodeError:
            text = body
        return clean_transcript(text)


def clean_transcript(text: str) -> str:
    # Qwen3-ASR sometimes prefixes the text with "language Chinese<asr_text>"
    text = re.sub(r"^\s*language\s+\w+\s*<asr_text>", "", text)
    return text.replace("<asr_text>", "").strip()


# ---------------------------------------------------------------- LLM
# A service that refuses any temperature but its own (it then gets none, LLM.stream).
_FIXED_TEMPERATURE = re.compile(r"returned 400.*'temperature'.*(does not support|Only the default|Unsupported)", re.S)


def _pictured(messages):
    return any(isinstance(m.get("content"), list) for m in messages)


def _words_only(messages):
    """The messages without their pictures (eyes.py): a message of parts becomes its text."""
    return [dict(m, content=" ".join(p.get("text", "") for p in m["content"] if p.get("type") == "text"))
            if isinstance(m.get("content"), list) else m for m in messages]


class LLM:
    """Any OpenAI-compatible chat service ([llm] in config.toml)."""

    def __init__(self, cfg, http: aiohttp.ClientSession):
        self.c, self.http = cfg, http

    def _limit_field(self, body):
        """The reply-length limit under the name the service takes (token_field in config.py)."""
        field = self.c.get("token_field") or ("max_completion_tokens" if "api.openai.com" in self.c.get("url", "")
                                              else "max_tokens")
        if field != "max_tokens" and "max_tokens" in body:
            body[field] = body.pop("max_tokens")

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.c.get("api_key"):
            h["Authorization"] = "Bearer " + self.c["api_key"]
        return h

    async def stream(self, messages, tools, on_text, stats=None, overrides=None):
        """_stream, once more when the service could not be reached (a request never sent)."""
        try:
            return await self._stream(messages, tools, on_text, stats, overrides)
        except _UNREACHED as e:
            log.warning("the LLM service could not be reached (%r): trying once more", e)
            return await self._stream(messages, tools, on_text, stats, overrides)

    async def _stream(self, messages, tools, on_text, stats=None, overrides=None):
        """stream_once; a service that takes only its own temperature (OpenAI's reasoning models: "Only the
        default (1) value is supported") is asked once more without one, and gets none from then on. So
        is one that refuses a picture (eyes.py: a model with no vision): it gets the words alone."""
        said = []

        def heard(s):
            said.append(s)
            return on_text(s)
        try:
            return await self.stream_once(messages, tools, heard, stats, overrides)
        except RuntimeError as e:
            if not said and not self.c.get("_no_usage") and "stream_options" in str(e):
                log.warning("the LLM service takes no stream_options: token use goes unrecorded from now on")
                self.c["_no_usage"] = True
                return await self._stream(messages, tools, on_text, stats, overrides)
            if (not said and not self.c.get("_no_pictures") and _pictured(messages) and "returned 400" in str(e)
                    and not _FIXED_TEMPERATURE.search(str(e))):
                # Words only, once: when that is taken, it was the picture (a refusal for another reason
                # fails again and leaves pictures on).
                out = await self._stream(_words_only(messages), tools, on_text, stats, overrides)
                log.warning("the LLM service refused a turn with a picture (%s): words only from now on", str(e)[:200])
                self.c["_no_pictures"] = True
                return out
            if said or self.c.get("_fixed_temperature") or not _FIXED_TEMPERATURE.search(str(e)):
                raise
            log.warning("the LLM service takes no temperature: sending none from now on")
            self.c["_fixed_temperature"] = True
            return await self.stream_once(messages, tools, heard, stats, overrides)

    async def stream_once(self, messages, tools, on_text, stats=None, overrides=None):
        """Streaming chat completion. Visible text is passed to on_text(str) as it arrives; when that returns
        True the caller has all it wants: the stream ends there (stats["stopped"]; no token counts then).
        Returns (full visible text, list of tool calls). stats, if given, gets reasoning_chars and the
        reasoning text when the service sends it, and the tokens it billed: prompt (of them cached: the
        prefix it had seen) and out.
        overrides: request fields that replace the configured ones (temperature, max_tokens)."""
        body = {
            "model": self.c["model"],
            "messages": _words_only(messages) if self.c.get("_no_pictures") else messages,
            "stream": True,
            "temperature": self.c["temperature"],
            "max_tokens": self.c["max_tokens"],
        }
        if tools:
            body["tools"] = tools
        if not self.c.get("_no_usage"):
            body["stream_options"] = {"include_usage": True}     # (what a turn costs: the last chunk says)
        body.update(self.c.get("extra") or {})
        body.update(overrides or {})
        self._limit_field(body)
        if self.c.get("_fixed_temperature"):              # the service takes only its own default
            body.pop("temperature", None)
            body.pop("top_p", None)

        content, calls = [], {}
        finish = None
        think = _ThinkFilter()

        enough = False

        def visible_text(s):
            content.append(s)
            return on_text(s) is True
        limits = aiohttp.ClientTimeout(total=self.c["timeout"], connect=CONNECT_S, sock_read=SILENT_S)
        async with self.http.post(self.c["url"] + "/chat/completions", json=body, headers=self._headers(),
                                  timeout=limits) as r:
            if r.status != 200:
                raise RuntimeError(f"LLM server returned {r.status}: {(await r.text())[:300]}")
            async for raw in r.content:
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]" or enough:
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if chunk.get("error"):
                    raise RuntimeError(f"LLM error: {chunk['error']}")
                usage = chunk.get("usage")
                if stats is not None and isinstance(usage, dict):
                    stats["prompt"] = usage.get("prompt_tokens") or 0
                    stats["cached"] = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
                    stats["out"] = usage.get("completion_tokens") or 0
                for ch in chunk.get("choices") or []:
                    finish = ch.get("finish_reason") or finish
                    d = ch.get("delta") or {}
                    if stats is not None:
                        r = d.get("reasoning_content") or d.get("reasoning") or ""
                        stats["reasoning_chars"] = stats.get("reasoning_chars", 0) + len(r)
                        if r:
                            stats["reasoning"] = stats.get("reasoning", "") + r
                    piece = d.get("content")                 # reasoning is not spoken
                    if piece:
                        visible = think.feed(piece)
                        if visible and visible_text(visible):
                            enough = True
                    for tc in d.get("tool_calls") or []:
                        slot = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "arguments": ""})
                        slot["id"] = tc.get("id") or slot["id"]
                        fn = tc.get("function") or {}
                        slot["name"] += fn.get("name") or ""
                        slot["arguments"] += fn.get("arguments") or ""
        tail = think.flush()
        if tail and not enough:
            visible_text(tail)
        if enough and stats is not None:
            stats["stopped"] = True
        if finish == "length":
            log.warning("LLM output was cut off at max_tokens=%s (reasoning counts too); raise [llm] max_tokens",
                        self.c["max_tokens"])
        tool_calls = [calls[i] for i in sorted(calls)]
        for i, tc in enumerate(tool_calls):
            tc["id"] = tc["id"] or f"call_{i}"
        return "".join(content), tool_calls


class _ThinkFilter:
    """Streaming filter: <think>…</think> (a model's reasoning written into its answer) is not spoken."""
    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self):
        self.buf, self.inside = "", False

    def feed(self, s):
        self.buf += s
        out = []
        while True:
            if self.inside:
                j = self.buf.find(self.CLOSE)
                if j < 0:
                    return "".join(out)
                self.buf, self.inside = self.buf[j + len(self.CLOSE):], False
            else:
                j = self.buf.find(self.OPEN)
                if j < 0:
                    k = self.buf.rfind("<")                     # the tail may be half a tag
                    cut = k if k >= 0 and self.OPEN.startswith(self.buf[k:]) else len(self.buf)
                    out.append(self.buf[:cut])
                    self.buf = self.buf[cut:]
                    return "".join(out)
                out.append(self.buf[:j])
                self.buf, self.inside = self.buf[j + len(self.OPEN):], True

    def flush(self):
        """End of stream: a held-back partial tag was really text; an unclosed tag is dropped."""
        out = "" if self.inside else self.buf
        self.buf, self.inside = "", False
        return out


def _auth(c):
    return {"Authorization": f"Bearer {c['api_key']}"} if c.get("api_key") else {}


# ---------------------------------------------------------------- TTS
class TTS:
    """synth(text) is an async generator yielding 16 kHz pcm16 chunks."""

    def __init__(self, cfg, http: aiohttp.ClientSession):
        self.c, self.http = cfg, http
        self.rate = cfg.get("sample_rate") or (24000 if cfg["backend"] == "openai" else 0)   # (OpenAI's pcm)
        self._fallback_until = 0.0

    async def warmup(self):
        audio.resample(b"\0\0" * 480, 24000, AUDIO_RATE)          # import scipy now, not on the first sentence
        if self.c["backend"] != "mlx" or self.rate:
            return
        try:
            body = self._body("Hello.", stream=False, fmt="wav")    # also loads the model
            async with self.http.post(self.c["url"] + "/audio/speech", json=body,
                                      timeout=aiohttp.ClientTimeout(total=300)) as r:
                data = await r.read()
                if r.status != 200:
                    raise RuntimeError(data[:200])
            self.rate = audio.wav_rate(data)
            log.info("TTS sample rate %d Hz", self.rate)
        except Exception as e:
            self.rate = 24000
            log.warning("could not probe the TTS sample rate (%r); assuming 24000 Hz", e)

    def _body(self, text, stream, fmt):
        if self.c["backend"] == "openai":          # OpenAI's own fields only (it streams pcm by itself)
            b = {"model": self.c["model"], "input": text, "response_format": fmt, "voice": self.c.get("voice") or "fable"}
            if self.c.get("instruct"):
                b["instructions"] = self.c["instruct"]
            return b
        voice, lang = self.c.get("voice"), self.c["lang_code"]
        if lang == "auto" and "kokoro" in self.c["model"].lower():
            # Kokoro has no "auto": each voice speaks one language, named by its first letter
            # (b British, a American, z Mandarin...). A sentence with Chinese characters takes voice_zh.
            # A voice not named that way (e.g. Qwen3-TTS's "Ryan") would make every sentence fail.
            if re.search(r"[一-鿿]", text):
                voice = _kokoro_voice(self.c.get("voice_zh"), "zm_yunxi")
            else:
                voice = _kokoro_voice(voice, "bm_george")
            lang = voice[0]
        b = {"model": self.c["model"], "input": text, "response_format": fmt, "stream": stream,
             "lang_code": lang, "streaming_interval": self.c["streaming_interval"]}
        if voice:
            b["voice"] = voice
        if self.c.get("instruct"):
            b["instruct"] = self.c["instruct"]
        return b

    async def synth(self, text):
        be = self.c["backend"]
        if be == "tone":
            async for x in _tone(text):
                yield x
            return
        if be == "say":
            yield await _say(text, self.c["say_voice"])
            return
        if time.monotonic() < self._fallback_until:          # TTS server was unreachable: use say for a minute
            yield await _say(text, self.c["say_voice"])
            return
        if not self.rate:
            await self.warmup()
        try:
            async for x in self._mlx(text):
                yield x
        except aiohttp.ClientConnectorError as e:
            if not shutil.which("say"):
                raise RuntimeError(f"cannot reach the TTS server {self.c['url']}: {e}")
            log.warning("cannot reach the TTS server %s; using macOS say for now", self.c["url"])
            self._fallback_until = time.monotonic() + 60
            yield await _say(text, self.c["say_voice"])

    async def _mlx(self, text):
        rs = audio.StreamResampler(self.rate, AUDIO_RATE)
        async with self.http.post(self.c["url"] + "/audio/speech", json=self._body(text, True, "pcm"),
                                  headers=_auth(self.c), timeout=aiohttp.ClientTimeout(total=self.c["timeout"])) as r:
            if r.status != 200:
                raise RuntimeError(f"TTS server returned {r.status}: {(await r.text())[:300]}")
            async for chunk in r.content.iter_any():
                out = rs.feed(chunk)
                if out:
                    yield out
        tail = rs.flush()
        if tail:
            yield tail


_warned_voices = set()


def _kokoro_voice(voice, default):
    """A Kokoro voice name (language letter, f/m, "_": bm_george), else the default (logged once)."""
    if voice and re.fullmatch(r"[a-z][fm]_[a-z]+", voice):
        return voice
    if voice and voice not in _warned_voices:
        _warned_voices.add(voice)
        log.warning("[tts] voice %r is not a Kokoro voice; using %s", voice, default)
    return default


async def _tone(text):
    """Debug backend: an 80 ms beep per character."""
    n = max(1, len(text))
    t = np.arange(int(AUDIO_RATE * 0.08 * n)) / AUDIO_RATE
    y = (0.2 * 32767 * np.sin(2 * math.pi * 440 * t)).astype("<i2").tobytes()
    step = AUDIO_RATE // 5 * 2
    for i in range(0, len(y), step):
        await asyncio.sleep(0)
        yield y[i:i + step]


async def _say(text, voice):
    """macOS built-in `say`: audible output without any model (not streaming)."""
    if not shutil.which("say"):
        raise RuntimeError("no `say` command on this machine (macOS only)")
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        p = await asyncio.create_subprocess_exec(
            "say", "-v", voice, "-o", path, "--file-format=WAVE", f"--data-format=LEI16@{AUDIO_RATE}", text,
            stderr=asyncio.subprocess.PIPE)
        _, err = await p.communicate()
        if p.returncode:
            raise RuntimeError(f"say failed (voice {voice!r}?): {err.decode(errors='ignore').strip()}")
        with open(path, "rb") as f:
            pcm, rate = audio.wav_to_pcm(f.read())
        return audio.resample(pcm, rate, AUDIO_RATE)
    finally:
        os.unlink(path)
