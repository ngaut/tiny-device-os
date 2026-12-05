#!/bin/bash
# Write the badge's firmware (ear-voice) to the badge plugged in over USB.
# Shows the plan and asks before writing; saves a full private backup to logs/backups/ first.
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
source scripts/_venv.sh
mkdir -p logs
make_venv .venv-flash "esptool>=4.8,<5"
.venv-flash/bin/python scripts/badge.py flash
echo; read -n 1 -s -r -p "Press any key to close."
