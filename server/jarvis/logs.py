"""Jarvis's logs: only the newest, under server.log_cap_mb in all (40 MB). jarvis.log and turns.jsonl roll
over at a tenth of the cap each (a file and one older copy; jarvis.log two); at start and every hour the
oldest files in the log directory go until the rest fit (its subdirectories, such as backups/, are not
logs and stay)."""
import logging
import logging.handlers
import os
import time
from pathlib import Path

LOG_SUFFIXES = (".log", ".jsonl", ".out", ".json", ".txt", ".wav", ".1", ".2", ".3")


def part(cap_mb):
    return max(256 * 1024, int(cap_mb * 1024 * 1024 / 10))


def setup(log_dir, cap_mb, verbose=False):
    """The console (the terminal, or the host's log stream in the cloud) and log_dir/jarvis.log."""
    fmt = logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    f = logging.handlers.RotatingFileHandler(Path(log_dir) / "jarvis.log", maxBytes=part(cap_mb), backupCount=2,
                                             encoding="utf-8")
    f.setFormatter(fmt)
    root.addHandler(f)


class Rolling:
    """An append-only text file that rolls over to <name>.1 past `limit` bytes."""

    def __init__(self, path, limit):
        self.path, self.limit = Path(path), limit
        self.f = open(self.path, "a", encoding="utf-8")

    def write(self, text):
        if self.f.tell() + len(text) > self.limit:
            self.f.close()
            os.replace(self.path, self.path.with_name(self.path.name + ".1"))
            self.f = open(self.path, "a", encoding="utf-8")
        self.f.write(text)
        self.f.flush()


def prune(log_dir, cap_mb, keep=()):
    """Remove the oldest log files in log_dir (not its subdirectories) until the rest fit in cap_mb. Files
    named in `keep` (the ones being written) go last."""
    cap = cap_mb * 1024 * 1024
    try:
        files = [p for p in Path(log_dir).iterdir() if p.is_file() and p.name.endswith(LOG_SUFFIXES)]
    except OSError:
        return []
    files.sort(key=lambda p: (p.name in keep, p.stat().st_mtime))
    total = sum(p.stat().st_size for p in files)
    gone = []
    for p in files:
        if total <= cap:
            break
        if p.name in keep:
            continue
        total -= p.stat().st_size
        try:
            p.unlink()
            gone.append(p.name)
        except OSError:
            pass
    if gone:
        logging.getLogger("jarvis.logs").info("logs over %d MB: removed %s", cap_mb, ", ".join(gone))
    return gone


async def keep_pruning(log_dir, cap_mb, keep=()):
    import asyncio
    while True:
        prune(log_dir, cap_mb, keep)
        await asyncio.sleep(3600)
