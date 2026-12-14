#!/bin/bash
# Host tests for badge_script (Lua on the badge), with AddressSanitizer.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; LUA="$HERE/../../lua"
CJSON="${IDF_PATH:-$HOME/esp/esp-idf}/components/json/cJSON"
source "$HERE/../../../../scripts/checkout_tmp.sh"; O="$CHECKOUT_TMP/badge_script_test"; mkdir -p "$O"
SAN="-fsanitize=address,undefined"
for f in "$LUA"/*.c; do cc -O1 -g -w $SAN -DLUAI_MAXCCALLS=40 -DLUA_BADGE -I"$LUA" -c "$f" -o "$O/$(basename "$f" .c).o"; done
cc -O1 -g -w $SAN -I"$CJSON" -c "$CJSON/cJSON.c" -o "$O/cJSON.o"
cc -O1 -g -Wall -Wextra -Werror -Wno-unused-parameter $SAN -DLUAI_MAXCCALLS=40 -DLUA_BADGE -DLIB_DIR="\"$HERE/../../../../badge_scripts/lib\"" -I"$HERE/../include" -I"$HERE/../../kernel_abi/include" -I"$LUA" -I"$CJSON" \
  "$HERE/../badge_script.c" "$HERE/../raster.c" "$HERE/test_badge_script.c" "$O"/*.o -lm -o "$O/test_badge_script"
"$O/test_badge_script"
