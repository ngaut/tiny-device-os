#!/bin/bash
# The badge talks to Jarvis over its USB cable instead of Wi-Fi (no 2.4 GHz network needed).
# Cloud: run with --cloud --badge A1:B2; the Mac supplies internet, TLS stays on the badge.
# Local Jarvis: start 3-jarvis-server, then run without --cloud. Keep this bridge open.
# The badge's log goes to logs/badge_usb.log. Close this before flashing the badge (8-badge-flash).
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
source scripts/_venv.sh
mkdir -p logs
make_venv .venv-usb "pyserial==3.5"
.venv-usb/bin/python scripts/usb_bridge.py "$@"
echo; read -n 1 -s -r -p "Press any key to close."
