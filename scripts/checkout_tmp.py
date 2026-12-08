"""This checkout's own scratch directory and free local ports for host tests (scripts/checkout_tmp.sh).

Suites in several worktrees run at once: each gets its own simulator binary (SIM), files and ports.
"""
import hashlib
import os
import socket
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(os.environ.get("HELMET_TMP") or "/tmp/helmet-" + hashlib.sha1(str(ROOT).encode()).hexdigest()[:10])
TMP.mkdir(parents=True, exist_ok=True)
SIM = TMP / "badge_sim"            # firmware/ear-voice/tests/host/build.sh


def free_port(kind=socket.SOCK_STREAM):
    """A local port nothing listens on now (TCP, or UDP with socket.SOCK_DGRAM)."""
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
