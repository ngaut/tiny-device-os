#!/bin/bash
# Every test suite: Jarvis end to end, the badge's client (a PC copy of the badge) against Jarvis,
# standing instructions, script permissions, the flash tool, and the firmware host tests (Lua
# scripts and the shell's gestures, the badge's stored data, motion: the hand mount and fusion).
set -eo pipefail                      # (a suite that fails stops the run, even behind | tail)
cd "$(dirname "$0")/.."
source scripts/checkout_tmp.sh        # this checkout's own binaries and files: worktrees run suites at once
T="$CHECKOUT_TMP"
export JV_FILES_DIR="$T/jv_files" JV_KEY_FILE="$T/jv_key"   # the simulator's defaults, per checkout
PY=python3                            # Jarvis's own environment when there is one (aiohttp, numpy...)
[ -x .venv/bin/python ] && PY=.venv/bin/python
bash firmware/ear-voice/tests/host/build.sh
python3 tests/test_abi.py | tail -1        # the kernel interface (abi/kernel.toml) on both sides
$PY -m unittest tests.test_device_approval
$PY tests/test_badge_workspaces.py
$PY -m unittest tests.test_staged_edits
$PY tests/test_cloud.py
$PY tests/test_script_sync.py
$PY tests/test_release_inputs.py
$PY -m unittest tests.test_text
$PY -m unittest tests.test_turn_ack tests.test_clarification
$PY tests/test_e2e.py | tail -1
$PY -u tests/test_badge_client.py
$PY tests/test_library_transport.py
$PY tests/test_badge_ui_update.py
$PY tests/test_standing.py | tail -1
$PY tests/test_grants.py | tail -1
$PY tests/test_badge_tool.py | tail -1
USBPY=$PY                             # the USB bridge's own (pyserial), as 27-usb-badge makes it
[ -x .venv-usb/bin/python ] && USBPY=.venv-usb/bin/python
$USBPY tests/test_usb_bridge.py | tail -1
$USBPY -m unittest tests.test_badge_debug tests.test_usb_debug_transport tests.test_badge_studio tests.test_badge_journeys tests.test_native_journeys tests.test_quiet_voice
if [ -x .venv-flash/bin/python ]; then .venv-flash/bin/python -m unittest tests.test_usb_secure tests.test_studio_trust; fi
$PY -m unittest tests.test_ws_send tests.test_physical_key tests.test_halo_mask tests.test_wake_word
$PY -m unittest tests.test_shell_policy      # the shell's pure decisions in plain Lua: milliseconds
$PY -m unittest tests.test_recorded_touches  # real finger contacts from the badge, replayed
$PY -m unittest tests.test_ui_sleep tests.test_ui_performance tests.test_app_preview_pixels tests.test_chess_app tests.test_xiangqi_touch tests.test_voice_uplink tests.test_tls_usb
bash firmware/ear-voice/tests/host/build.sh --screen-test
ASAN_OPTIONS=detect_leaks=0 "$T/badge_screen_test"
bash firmware/ear-voice/tests/host/build.sh --motion-test
ASAN_OPTIONS=detect_leaks=0 "$T/badge_motion_test"
bash firmware/common/badge_script/tests/run.sh | tail -1
bash firmware/ear-voice/tests/host/run_app_data_store.sh
(cd firmware/common/motion/tests && cc -O1 -I.. test_motion_fusion.c ../motion_fusion.c -lm -o "$T/test_motion_fusion" \
  && "$T/test_motion_fusion")
FW=firmware/ear-voice
cc -std=gnu11 -fsanitize=address,undefined -pthread -I"$FW/main" -I"$FW/main/jarvis" \
  -Ifirmware/common/kernel_abi/include "$FW/tests/host/test_app_preview.c" \
  "$FW/tests/host/jv_port_host.c" "$FW/main/app_preview.c" -o "$T/helmet_preview"
"$T/helmet_preview"
cc -std=gnu11 -fsanitize=address,undefined -pthread -I"$FW/main" -I"$FW/main/jarvis" -Ifirmware/common/kernel_abi/include \
  "$FW/tests/host/test_app_state.c" "$FW/main/app_state.c" "$FW/tests/host/jv_port_host.c" -o "$T/helmet_app_state"
"$T/helmet_app_state"
cc -std=c11 -fsanitize=address,undefined firmware/ear-voice/tests/host/test_thumbnail.c -o "$T/helmet_thumbnail" && "$T/helmet_thumbnail"
cc -std=c11 firmware/ear-voice/tests/host/test_touch_irq.c -o "$T/helmet_touch_irq" && "$T/helmet_touch_irq"
cc -std=c11 firmware/ear-voice/tests/host/test_frame_clock.c -o "$T/helmet_frame_clock" && "$T/helmet_frame_clock"
$PY tests/test_badge_navigation.py
cc -std=c11 firmware/ear-voice/tests/host/test_wifi_retry.c -o "$T/helmet_wifi_retry" && "$T/helmet_wifi_retry"
