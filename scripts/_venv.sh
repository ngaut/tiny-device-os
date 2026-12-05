# Sourced by the other scripts: create / reuse a Python 3.11+ virtualenv; reinstall when dependencies change.
# Usage: make_venv <dir> <pip args...>
export PYTHONUNBUFFERED=1      # live output through `tee`

make_venv() {
  local dir="$1"; shift
  local want; want="$(printf '%s\n' "$@"; [ -f requirements.txt ] && cat requirements.txt)"
  want="$(printf '%s' "$want" | shasum | cut -c1-16)"
  if [ ! -x "$dir/bin/python" ]; then
    if command -v uv >/dev/null 2>&1; then
      uv venv --python 3.12 "$dir"
    else
      local py=""
      for c in python3.13 python3.12 python3.11 python3; do
        if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then py="$c"; break; fi
      done
      [ -n "$py" ] || { echo "Python 3.11+ is required: brew install python@3.12 (or install uv: brew install uv)"; exit 1; }
      "$py" -m venv "$dir"
    fi
  fi
  if [ "$(cat "$dir/.deps" 2>/dev/null)" != "$want" ]; then
    if command -v uv >/dev/null 2>&1; then uv pip install --python "$dir/bin/python" "$@"
    else "$dir/bin/pip" install -q "$@"; fi
    echo "$want" > "$dir/.deps"
  fi
}

# Create config.toml from config.defaults.toml if missing, with a random device key
ensure_config() {
  if [ ! -f config.toml ]; then
    local key; key=$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(12))')
    sed "s/device_key = \"change-me\"/device_key = \"$key\"/" config.defaults.toml > config.toml
    echo "Created config.toml, device key: $key (test clients use it; the badge gets its own key when it is paired)"
  fi
}
