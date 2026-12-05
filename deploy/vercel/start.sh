#!/bin/sh
# The container's start: Jarvis's files on the container's own disk (/tmp/jarvis), seeded from the image
# (the badge's public libraries), a fresh shared key (no test clients in the cloud), then Jarvis.
set -e
S=/tmp/jarvis
mkdir -p "$S/logs"
[ -d "$S/badge_scripts" ] || cp -r /app/badge_scripts "$S/badge_scripts"
mkdir -p "$S/face_styles"
key=$(python -c 'import secrets; print(secrets.token_hex(24))')
sed "s/@DEVICE_KEY@/$key/" /app/deploy/vercel/cloud.toml > "$S/config.toml"
cd /app
PYTHONPATH=/app/server exec python -m jarvis --config "$S/config.toml"
