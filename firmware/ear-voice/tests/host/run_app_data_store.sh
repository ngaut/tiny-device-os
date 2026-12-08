#!/bin/bash
# firmware/common/app_data_store/app_data_store.c's file store on a PC (AddressSanitizer), ESP-IDF and the platform stubbed.
set -eo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$HERE/../.."
source "$HERE/../../../../scripts/checkout_tmp.sh"; T="$CHECKOUT_TMP"
cc -std=gnu11 -fsanitize=address,undefined -I"$HERE/stub_ads" -I"$FW/../common/badge_hal" \
  "$FW/../common/badge_hal/appdata_mount.c" "$HERE/test_appdata_mount.c" -o "$T/test_appdata_mount"
"$T/test_appdata_mount"
cc -std=gnu11 -O1 -g -Wall -Wextra -Wno-unused-parameter -Wno-unused-result -fsanitize=address,undefined \
  -I"$FW/main" -I"$FW/main/jarvis" -I"$FW/../common/kernel_abi/include" \
  "$FW/main/app_source_store.c" "$FW/main/jarvis/jv_crypto.c" \
  -I"$HERE/stub_ads" -I"$FW/../common/app_data_store" "$FW/../common/app_data_store/app_data_store.c" "$HERE/test_app_data_store.c" -o "$T/test_app_data_store"
"$T/test_app_data_store" absent >/dev/null
"$T/test_app_data_store" unavailable >/dev/null
"$T/test_app_data_store" | grep -v "^[IW] " | tail -1
