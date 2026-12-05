# Sugarat firmware foundation

This source template targets the Sugarat ESP32-S3 Round Badge with 32 MiB Flash, 8 MiB Octal PSRAM, a 360x360 ST77916 display and CST816 touch. The [Sugarat hardware kit](https://github.com/suoyousheng-bot/sugarat-hardware-kit) documents this board. See the included NOTICE for source credits and licenses.

Use ESP-IDF 5.5.4 and the Sugarat-managed Python/toolchain environment. LVGL 8.3.11 core sources are pinned locally under ../common/lvgl; no component-registry download is needed. LVGL examples, demos, tests and documentation are excluded. The minimal application has ASCII fonts and no Wi-Fi/BLE integration. Add and validate requested networking or Chinese font support explicitly.

Develop the requested application in main/apps/ui_helloapp.c. Keep apps_registry.c and main/CMakeLists.txt in sync when adding sources. Board pins and drivers belong to ../common/sdgoods_board; use its public headers. Keep UI in the circular screen's 240x240 safe rectangle at (60,60). Preserve power-key sleep/wake and GPIO7 power-latch behavior.

Sugarat modifications: project naming is supplied at installation; ESP-IDF is pinned to 5.5.4; LVGL is a local 8.3.11 component with the retained GIF/PSRAM patches; the greeting wraps within the safe width; startup does not run the persistence example; failed FAT mounts and NVS initialization do not erase user data; the panel color-done callback requests the context switch that esp_lcd drops, so synchronous panel writes no longer wait about 1.5 ms for the next interrupt; internal-RAM panel writes skip the heap statistics walk; sdgoods_lvgl_fast_loop() lets a continuously animating application keep the 2 ms loop wakeup without touch. Files bearing the Sugarat modification notice carry these changes. No vendor cloud, marketplace scripts, credentials, personal paths, SDK installation, build outputs or historical device observations are distributed.

The partition table is the reference single-application layout, not a detected device layout or a managed update system. Compare the actual device layout and obtain backup/reset/overwrite acceptance before device writes. Never call launcher host cleanup from application firmware. An unformatted or damaged data partition requires a separately designed explicit recovery flow.

A successful build establishes compilation only. Inspect each connected device and separately verify written bytes, boot, display, touch, power and other requested behavior. The device preview needs a project-owned native adapter; this firmware template does not emulate peripherals.
