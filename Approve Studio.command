#!/bin/bash
cd "$(dirname "$0")" || exit 1
echo "Approve only the ID shown in your own Badge Studio tab."
read -r -p "Tab ID (or lock to revoke access): " code
if [[ "$code" == lock ]]; then
    exec .venv-flash/bin/python -m scripts.badge_studio --lock
fi
[[ "$code" =~ ^[a-fA-F0-9]{10}$ ]] || exit 1
echo "Trust remembers this browser profile for the connected badge until revoked."
echo "It replaces any previous trusted browser. Only trust a profile you own."
read -r -p "Type trust to remember this browser, or Return for 30 minutes: " duration || exit 1
[[ -z "$duration" || "$duration" == trust ]] || exit 1
read -r -p "View only? Press Return, or type control to allow gestures: " scope
[[ -z "$scope" || "$scope" == control ]] || exit 1
args=()
[[ "$duration" == trust ]] && args+=(--trust)
[[ "$scope" == control ]] && args+=(--control)
exec .venv-flash/bin/python -m scripts.badge_studio --approve "$code" "${args[@]}"
