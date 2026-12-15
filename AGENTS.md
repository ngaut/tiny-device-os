# Project review

Before changing firmware, Lua UI, synchronization or LLM prompts, read [REVIEW.md](REVIEW.md) and apply its relevant checks (each rule lists the paths it applies to). Keep it current when a new failure exposes a missing check: add a rule with a new ID, in the format its top describes. Do not turn it into an approval gate or require unrelated tests.

Start every task with `python3 scripts/log_check.py`: what went wrong on the badge and in Jarvis since the last check (watchdogs, crashes, dropped links, refused apps, failed or slow turns). Look into what is serious before your task, and run it again after testing on the badge; the wearer should not be the one who finds what the logs already show.

`python3 tests/run_suite.py --changed` runs the test jobs that cover what you changed. `scripts/badge.py` is the one command for the badge on USB (`--help`; see [USB_DEBUG.md](USB_DEBUG.md)).
