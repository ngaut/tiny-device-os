"""Load config.toml; anything missing falls back to these defaults."""
import copy
import logging
import os
import tomllib
from pathlib import Path

DEFAULTS = {
    "standing": {
        "quiet": "",                # "23:00-07:00": timed standing instructions wait (or are skipped) then
    },
    "scripts": {
        "fetch": True,              # badge scripts may GET public web pages and APIs (never the Mac or the LAN)
    },
    "server": {
        "host": "0.0.0.0",          # the badge connects over the LAN (or through 27-usb-badge on 127.0.0.1)
        "port": 8765,
        "discovery_port": 8766,     # UDP: the badge finds Jarvis on the LAN (0 = off)
        "device_key": "change-me",  # the shared key (test clients); the badge gets its own when paired
        "devices_file": "devices.json",   # paired badges and their keys (private; relative to the repo)
        "log_dir": "logs",
        "standing_file": "standing.json",  # standing instructions (standing.py; local data, relative to the repo)
        "grants_file": "grants.json",      # what the badge's scripts may do (grants.py; local data)
        "workspace_dir": "",  # configure a private directory per authenticated badge on shared servers
        "scripts_dir": "badge_scripts",   # Lua for the badge: <dir>/badge.lua, libraries in <dir>/lib (scripts.py; relative to the repo)
        "face_dir": "face_styles",  # face styles Jarvis wrote for the badge, and the one in use (faces.py; local data)
        "admin_from_lan": False,    # admin page / API: localhost only by default
        "admin_token": "",          # when set (JARVIS_ADMIN_TOKEN): the admin page and API answer anyone who
                                    # has it (a cloud Jarvis), instead of only this computer
        "log_cap_mb": 40,           # the newest logs only: older ones go past this (logs.py)
    },
    "llm": {
        # Any OpenAI-compatible chat service (OpenAI by default). The key comes from the environment
        # variable JARVIS_LLM_API_KEY, or api_key here.
        "url": "https://api.openai.com/v1",
        "model": "",
        "api_key": "",
        "token_field": "",          # the reply-length field the service takes: "" = max_completion_tokens for
                                    # api.openai.com (its newer models refuse max_tokens), else max_tokens
        "temperature": 1.0,         # a service that takes only its own default gets none (backends.LLM.stream)
        "max_tokens": 4096,         # includes reasoning tokens
        "timeout": 120,
        # What Jarvis remembers of the conversation: about this many tokens. Past it the history drops
        # to the newest half at once.
        "history_tokens": 32000,
        "history_messages": 0,      # also at most this many messages; 0 = no count limit
        "extra": {},                # merged verbatim into the request body (e.g. reasoning_effort)
    },
    "asr": {
        "backend": "mlx",           # mlx | openai (a cloud service: api_key, or the LLM's) | mock
        "api_key": "",
        "url": "http://127.0.0.1:8001/v1",
        "model": "mlx-community/Qwen3-ASR-0.6B-8bit",
        "language": "",             # empty = auto-detect
        "mock_text": "make a happy face",
        "timeout": 30,
    },
    "tts": {
        "backend": "mlx",           # mlx | openai (raw 24 kHz pcm, streamed; api_key, or the LLM's) | say | tone
        "api_key": "",
        "url": "http://127.0.0.1:8001/v1",
        "model": "mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-bf16",
        "voice": "Ryan",
        "voice_zh": "",             # Kokoro: the voice for sentences in Chinese (default zm_yunxi)
        "instruct": "",
        "lang_code": "auto",         # follows the reply language
        "streaming_interval": 0.32,
        "sample_rate": 0,           # 0 = probe at startup
        "say_voice": "Tingting",    # macOS voice used by backend = say (and as fallback)
        "timeout": 60,
    },
    "jarvis": {
        "name": "Jarvis",
        "system_prompt": "",        # empty = built-in prompt
        "error_phrase": "Sorry, something went wrong on my end.",   # spoken to the user when a turn fails
    },
}


def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def apply_key(cfg, env=None):
    """Secrets come from the environment, so they need not be in a file: the LLM key (JARVIS_LLM_API_KEY,
    also the cloud speech services' unless they have their own), the admin page's token
    (JARVIS_ADMIN_TOKEN) and paired badges (JARVIS_DEVICES: devices.json's "devices", for a server whose
    disk does not last, such as a cloud container). PORT is the port a host gives the server."""
    env = os.environ if env is None else env
    if not cfg["llm"].get("api_key"):
        cfg["llm"]["api_key"] = env.get("JARVIS_LLM_API_KEY", "")
    for part in ("asr", "tts"):
        if cfg[part]["backend"] == "openai" and not cfg[part].get("api_key"):
            cfg[part]["api_key"] = cfg["llm"]["api_key"]
    if env.get("JARVIS_ADMIN_TOKEN"):
        cfg["server"]["admin_token"] = env["JARVIS_ADMIN_TOKEN"].strip()
    if env.get("JARVIS_BADGE_PINS"):
        cfg["server"]["badge_pins"] = env["JARVIS_BADGE_PINS"].split()
    if env.get("JARVIS_DEVICES"):
        cfg["server"]["devices_env"] = env["JARVIS_DEVICES"]
    if env.get("PORT", "").isdigit():
        cfg["server"]["port"] = int(env["PORT"])
    return cfg


# [llm] settings of the local model server Jarvis no longer has: still read without error, but unused.
OLD_LLM = ("provider", "cloud_extra", "cloud_max_tokens", "late_system", "hint", "hint_zh", "prewarm")


def load(path):
    cfg = copy.deepcopy(DEFAULTS)
    p = Path(path)
    if p.exists():
        with open(p, "rb") as f:
            _merge(cfg, tomllib.load(f))
    old = [k for k in OLD_LLM if k in cfg["llm"]] + (["[jarvis] prompt"] if "prompt" in cfg["jarvis"] else [])
    if old:
        logging.getLogger("jarvis.config").warning(
            "%s: %s no longer used (the LLM is a cloud service: url, model, max_tokens, extra; see "
            "config.defaults.toml)", p.name, ", ".join(old))
    return apply_key(cfg)
