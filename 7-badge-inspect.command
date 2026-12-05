#!/bin/bash
# Read-only look at the badge plugged in over USB: chip, flash, partition table, installed app.
# (Opening the port restarts the badge once or twice; nothing is written.)
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
source scripts/_venv.sh
mkdir -p logs
make_venv .venv-flash "esptool>=4.8,<5"
.venv-flash/bin/python scripts/badge.py inspect 2>&1 | tee logs/badge.log
