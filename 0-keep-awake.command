#!/bin/bash
# Keeps the Mac awake and the screen from locking while this window is open
# (so Claude can restart servers and run the .command files). Close the window to stop.
echo "Keeping the Mac awake (display on, no idle sleep). Close this window to stop."
exec caffeinate -d -i -m -s
