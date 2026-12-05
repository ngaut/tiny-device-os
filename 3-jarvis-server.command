#!/bin/bash
# Double-click to run (opens Terminal). Jarvis also writes logs/jarvis.log (the newest only: server/jarvis/logs.py).
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p logs
scripts/start_jarvis.sh
