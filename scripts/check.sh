#!/usr/bin/env bash
# Self-check: the LLM settings (no request to the cloud model), TTS, ASR and their latencies.
set -e
cd "$(dirname "$0")/.."
source scripts/_venv.sh
make_venv .venv -r requirements.txt
ensure_config
export PYTHONPATH="$PWD/server"
exec .venv/bin/python -m jarvis.check "$@"
