#!/bin/bash
# Start Badge Studio for the connected badge and open it with this Mac's owner link.
# If Studio is already running, this just opens the link again. To revoke every
# browser: .venv-flash/bin/python -m scripts.badge_studio --lock
cd "$(dirname "$0")" || exit 1
exec .venv-flash/bin/python -m scripts.badge_studio "$@"
