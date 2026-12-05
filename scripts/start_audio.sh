#!/usr/bin/env bash
# Start the ASR + TTS service: mlx-audio (OpenAI-compatible API, port 8001, localhost only).
# The first use of a model downloads it from Hugging Face (ASR ~1 GB, TTS ~2 GB).
set -e
cd "$(dirname "$0")/.."
source scripts/_venv.sh
# misaki and spaCy's small English model: Kokoro's text-to-phonemes (English and Mandarin); spaCy's own
# download needs pip, which a uv environment lacks, so the model comes as a wheel here.
make_venv .venv-audio "mlx-audio[server,stt,tts]==0.6.8" "misaki[en,zh]" \
  "en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
exec .venv-audio/bin/mlx_audio.server --host 127.0.0.1 --port 8001 "$@"
