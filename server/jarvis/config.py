"""Load config.toml; anything missing falls back to these defaults."""
import copy
import os
import tomllib
from pathlib import Path

DEFAULTS = {
    "standing": {
        "quiet": "",                # "23:00-07:00": timed standing instructions wait (or are skipped) then
    },
    "initiative": {
        "on": True,                 # Jarvis may speak first at a moment (initiative.py): each moment is a model turn
    },
    "scripts": {
        "fetch": True,              # badge scripts may GET public web pages and APIs (never the Mac or the LAN)
    },
    "server": {
        "host": "0.0.0.0",          # the badge connects over the LAN (or through 27-usb-badge on 127.0.0.1)
        "port": 8765,
        "discovery_port": 8766,     # UDP: the badge finds Jarvis on the LAN (0 = off)
        "device_key": "change-me",  # the shared key (test clients); the badge gets its own when paired
        "devices_file": "devices.sqlite3",   # paired badges and their keys (private; relative to the repo)
        "log_dir": "logs",
        "standing_file": "standing.json",  # standing instructions (standing.py; local data, relative to the repo)
        "grants_file": "grants.json",      # what the badge's scripts may do (grants.py; local data)
        "memory_file": "",          # Jarvis's memory of the user and the apps' (memory.py; local data):
                                    # "" = memory.json beside the badge's app (<scripts_dir>/memory.json)
        "workspace_dir": "",  # configure a private directory per authenticated badge on shared servers
        "scripts_dir": "badge_scripts",   # Lua for the badge: libraries in <dir>/lib, app versions in <dir>/.revisions (relative to the repo)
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
        "notes": True,              # before a part of the conversation leaves, the model writes its own notes of
                                    # it (memory.py; one short model call at each cut)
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
        "error_phrase_zh": "抱歉，我这边出了点问题。",            # ... when they last spoke Chinese
        "app_answers": 5,           # what writing one app may cost: the model's answers (scripts/writer.py),
        "app_seconds": 300,         # and how long it may take; past either the writer stops and Jarvis says so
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
    """Read private service credentials and the deployment port from the environment."""
    env = os.environ if env is None else env
    if not cfg["llm"].get("api_key"):
        cfg["llm"]["api_key"] = env.get("JARVIS_LLM_API_KEY", "")
    for part in ("asr", "tts"):
        if cfg[part]["backend"] == "openai" and not cfg[part].get("api_key"):
            cfg[part]["api_key"] = cfg["llm"]["api_key"]
    if env.get("JARVIS_ADMIN_TOKEN"):
        cfg["server"]["admin_token"] = env["JARVIS_ADMIN_TOKEN"].strip()
    for setting, name in (("registry_url", "TURSO_DATABASE_URL"), ("registry_token", "TURSO_AUTH_TOKEN")):
        if env.get(name):
            cfg["server"][setting] = env[name]
    if env.get("PORT", "").isdigit():
        cfg["server"]["port"] = int(env["PORT"])
    return cfg


def load(path):
    cfg = copy.deepcopy(DEFAULTS)
    p = Path(path)
    if p.exists():
        with open(p, "rb") as f:
            _merge(cfg, tomllib.load(f))
    return apply_key(cfg)
