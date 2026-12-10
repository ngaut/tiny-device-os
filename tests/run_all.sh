#!/bin/bash
# Every test suite: Jarvis end to end, the badge's client (a PC copy of the badge) against Jarvis,
# standing instructions, script permissions, the flash tool, and the firmware host tests (Lua
# scripts and the shell's gestures, the badge's stored data, motion: the hand mount and fusion).
# Builds first, then the suites side by side; see tests/run_suite.py (--quick, --jobs N, job names).
cd "$(dirname "$0")/.." && exec python3 tests/run_suite.py "$@"
