#!/bin/bash
# The badge talks to Jarvis over its USB cable instead of Wi-Fi (no 2.4 GHz network needed).
# It relays both this Mac's Jarvis (start 3-jarvis-server) and Jarvis Cloud (the Mac supplies
# internet, TLS stays on the badge); the badge picks one in Settings → Jarvis. --badge A1:B2 picks a badge.
# The badge's log goes to logs/badge_usb.log. Close this before flashing the badge (8-badge-flash).
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.homebrew/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
source scripts/_venv.sh
mkdir -p logs
make_venv .venv-usb "pyserial==3.5"
.venv-usb/bin/python scripts/usb_bridge.py "$@"
echo; read -n 1 -s -r -p "Press any key to close."
