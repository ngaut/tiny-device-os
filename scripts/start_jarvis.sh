#!/usr/bin/env bash
# Start the Jarvis server (port 8765). Arguments go to `python -m jarvis`, e.g. -v
set -e
cd "$(dirname "$0")/.."
source scripts/_venv.sh
make_venv .venv -r requirements.txt
ensure_config
export PYTHONPATH="$PWD/server"
exec .venv/bin/python -m jarvis "$@"
