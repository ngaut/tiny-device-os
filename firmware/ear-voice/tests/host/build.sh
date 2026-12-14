#!/bin/bash
# Builds the badge's Jarvis client for a PC: $CHECKOUT_TMP/badge_sim (scripts/checkout_tmp.sh) (cJSON from ESP-IDF, or a system copy),
# with the badge's Lua scripting (lua_runtime.c, firmware/common/badge_script, firmware/common/lua).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$HERE/../.."; COMMON="$FW/../common"
CJSON="${IDF_PATH:-$HOME/esp/esp-idf}/components/json/cJSON"
SAN="-fsanitize=address,undefined"
ROOT="$HERE/../../../.."
source "$ROOT/scripts/checkout_tmp.sh"; T="$CHECKOUT_TMP"
python3 "$ROOT/scripts/bundle_system_libraries.py" --output "$T/offline_libraries.inc" "$ROOT"/badge_scripts/lib/*.lua
O="$T/badge_sim_lua_b"; mkdir -p "$O"
for f in "$COMMON"/lua/*.c; do                       # Lua itself: built once, its warnings are not ours
  o="$O/$(basename "$f" .c).o"; [ "$o" -nt "$f" ] || cc -O1 -g -w $SAN -DLUAI_MAXCCALLS=40 -DLUA_BADGE -I"$COMMON/lua" -c "$f" -o "$o"
done
MAIN="$HERE/badge_sim.c"; RUNTIME="$FW/main/lua_runtime.c $FW/main/app_host.c"; OUT="$T/badge_sim"
if [ "${1:-}" = "--studio" ]; then
  mkdir -p "$ROOT/output/simulator"; OUT="$ROOT/output/simulator/StudioSimulator"
elif [ "${1:-}" = "--screen-test" ]; then
  MAIN="$HERE/test_screen_snapshot.c"; RUNTIME="$FW/main/app_host.c"; OUT="$T/badge_screen_test"  # (it includes lua_runtime.c)
elif [ "${1:-}" = "--motion-test" ]; then
  MAIN="$HERE/test_motion_api.c"; RUNTIME="$FW/main/app_host.c"; OUT="$T/badge_motion_test"
fi
cc -O1 -ffp-contract=off -g -Wall -Wextra -Wno-unused-parameter $SAN -pthread -DLUAI_MAXCCALLS=40 -DLUA_BADGE -DJV_TEST_TRANSPORT \
  -I"$T" -I"$FW/main/jarvis" -I"$FW/main" -I"$CJSON" -I"$COMMON/badge_script/include" -I"$COMMON/kernel_abi/include" -I"$COMMON/lua" -I"$COMMON/motion" -I"$FW/main/fonts" \
  "$FW/main/jarvis/jv_ws.c" "$FW/main/jarvis/jv_client.c" "$FW/main/jarvis/jv_crypto.c" \
  "$FW/main/app_catalog.c" "$FW/main/app_state.c" "$FW/main/app_preview.c" \
  "$FW/main/system_ui.c" $RUNTIME "$FW/main/text.c" "$FW/main/fonts/si_yuan_black_icon_16.c" "$FW/main/fonts/badge_zh16.c" \
  "$FW/main/fonts/lv_font_montserrat_32.c" "$COMMON/badge_script/badge_script.c" "$COMMON/badge_script/raster.c" \
  "$FW/main/pose.c" "$COMMON/motion/motion_fusion.c" \
  "$CJSON/cJSON.c" "$HERE/jv_port_host.c" "$MAIN" "$O"/*.o -lm -o "$OUT"
# The badge's check on a PC (tests, the app corpus): the kernel, the fonts and badge_scripts/lib.
cc -O1 -ffp-contract=off -g -Wall -Wextra -Wno-unused-parameter $SAN -DLUAI_MAXCCALLS=40 -DLUA_BADGE \
  -DLIB_DIR="\"$ROOT/badge_scripts/lib\"" -I"$FW/main" -I"$CJSON" -I"$COMMON/badge_script/include" \
  -I"$COMMON/kernel_abi/include" -I"$COMMON/lua" -I"$FW/main/fonts" \
  "$HERE/check_app.c" "$COMMON/badge_script/badge_script.c" "$COMMON/badge_script/raster.c" "$FW/main/text.c" "$FW/main/fonts/si_yuan_black_icon_16.c" \
  "$FW/main/fonts/badge_zh16.c" "$FW/main/fonts/lv_font_montserrat_32.c" "$CJSON/cJSON.c" "$O"/*.o -lm -o "$T/check_app"
