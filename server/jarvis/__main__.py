"""python -m jarvis [--config config.toml]"""
import argparse
import asyncio
import logging
from pathlib import Path

import aiohttp
from aiohttp import web

from . import config
from . import protocol as P
from .backends import ASR, LLM, TTS
from . import logs, pairing
from .gateway import make_app

ROOT = Path(__file__).resolve().parents[2]


async def _warmup(ctx):
    await asyncio.gather(ctx["tts"].warmup(), ctx["asr"].warmup())


def main():
    ap = argparse.ArgumentParser(description="Jarvis, the badge's assistant")
    ap.add_argument("--config", default=str(ROOT / "config.toml"))
    ap.add_argument("--port", type=int)
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    cfg = config.load(a.config)
    if a.port:
        cfg["server"]["port"] = a.port
    log_dir = Path(cfg["server"]["log_dir"])
    if not log_dir.is_absolute():                       # relative to the repo, not the current directory
        cfg["server"]["log_dir"] = str(ROOT / log_dir)
    logs.setup(cfg["server"]["log_dir"], cfg["server"]["log_cap_mb"], a.verbose)
    sd = Path(cfg["server"]["scripts_dir"])
    if not sd.is_absolute():
        cfg["server"]["scripts_dir"] = str(ROOT / sd)
    gf = Path(cfg["server"]["grants_file"])
    if not gf.is_absolute():
        cfg["server"]["grants_file"] = str(ROOT / gf)
    stf = Path(cfg["server"]["standing_file"])
    if not stf.is_absolute():
        cfg["server"]["standing_file"] = str(ROOT / stf)
    dev = Path(cfg["server"]["devices_file"])
    if not dev.is_absolute():
        cfg["server"]["devices_file"] = str(ROOT / dev)
    if cfg["server"]["device_key"] in ("", "change-me"):
        if cfg["server"]["host"] not in ("127.0.0.1", "localhost", "::1"):
            raise SystemExit("server.device_key in config.toml is still the default: anyone on the LAN could "
                             "connect as the badge. Set it to a random string first.")
        logging.warning("device_key is still the default (allowed because the server only listens locally)")

    ctx = {"cfg": cfg, "keeps_talk": True}      # (the conversation is kept on disk: memory.keep_talk)

    async def on_startup(app):
        http = aiohttp.ClientSession()
        ctx["http"] = http
        ctx["asr"], ctx["llm"], ctx["tts"] = ASR(cfg["asr"], http), LLM(cfg["llm"], http), TTS(cfg["tts"], http)
        ctx["warmup"] = asyncio.create_task(_warmup(ctx))
        ctx["pruning"] = asyncio.create_task(logs.keep_pruning(cfg["server"]["log_dir"], cfg["server"]["log_cap_mb"],
                                                               keep=("jarvis.log", "turns.jsonl", "badge_usb.log")))
        s = cfg["server"]
        if s.get("discovery_port") and s["host"] not in ("127.0.0.1", "localhost", "::1"):
            try:
                ctx["discovery"] = await pairing.start_discovery(s["host"], int(s["discovery_port"]), int(s["port"]))
            except OSError as e:
                logging.warning("discovery port %s unavailable: %s", s["discovery_port"], e)

    async def on_cleanup(app):
        ctx["warmup"].cancel()
        ctx["pruning"].cancel()
        if ctx.get("discovery"):
            ctx["discovery"].close()
        await ctx["http"].close()

    app = make_app(ctx)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    s = cfg["server"]
    logging.info("Jarvis server: ws://%s:%d%s   admin page: http://127.0.0.1:%d/", s["host"], s["port"], P.WS_PATH, s["port"])
    web.run_app(app, host=s["host"], port=s["port"], print=None)


if __name__ == "__main__":
    main()
