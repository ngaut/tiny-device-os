# The badge's kernel (see main.c and abi/kernel.toml): the loop, the links to Jarvis, the two Lua
# states, text, Wi-Fi. The hardware is firmware/common/badge_hal; the Lua runtime common/badge_script.
idf_component_register(
    SRCS
        "main.c"
        "kernel.c"              # the loop: input to the shell, frames, the screen, safe mode
        "app_catalog.c"         # folders and verified storage jobs
        "app_state.c"           # each app's own store (store.get / store.set)
        "app_source_store.c"    # writable Lua source records
        "app_preview.c"         # asynchronous thumbnail cache
        "system_ui.c"           # versioned writable system shell and recovery
        "lua_runtime.c"         # the system shell and the app (two Lua states), their layers
        "app_host.c"            # which app runs: launch, stop, Jarvis installs, boot relaunch
        "text.c"                # the kernel's text, from the fonts below (no LVGL)
        "fonts/badge_zh16.c"    # font-derived Unicode coverage (tools/gen_zh16.py)
        "fonts/si_yuan_black_icon_16.c"
        "fonts/lv_font_montserrat_32.c"
        "voice.c"               # the microphone and speaker, and the client's glue
        "wake_word.c"           # local wake phrase, separate from audio capture and Lua
        "wifi.c"                # Wi-Fi: kept networks, set from Jarvis or the setup hotspot
        "usb_owner.c"
        "usb_debug.c"           # local screen, input and diagnostics over USB
        "debug_voice.c"
        "usb_link.c"            # Jarvis over the USB cable (scripts/usb_bridge.py on the Mac)
        "pose.c"
        "imu.c"
        # the Jarvis client (portable, also built on a PC by tests/host)
        "jarvis/jv_ws.c"
        "jarvis/jv_client.c"
        "jarvis/jv_crypto.c"
        "jarvis/jv_port_esp.c"
        "jarvis/jv_tls_usb.c"    # end-to-end TLS through the Mac's raw USB tunnel

    INCLUDE_DIRS
        "."
        "jarvis"
        "fonts"                 # (the font files include "lvgl.h": fonts/lvgl.h, the structures only)

    REQUIRES
        kernel_abi
        badge_hal
        badge_script
        motion
        sugarat_imu
        sugarat_audio
        sugarat_battery
        app_data_store
        driver
        esp_driver_usb_serial_jtag
        esp_app_format
        esp_hw_support
        esp_event
        esp_pm
        esp-tls
        mbedtls
        esp_http_server
        esp_http_client
        esp_netif
        esp_timer
        esp_wifi
        freertos
        hal
        heap
        log
        lwip
        json
        nvs_flash
)

# The offline shell is a build output. Never read an old source-tree bundle.
set(repo_root "${CMAKE_CURRENT_LIST_DIR}/../../..")
set(packer "${repo_root}/scripts/bundle_system_libraries.py")
file(GLOB shell_sources CONFIGURE_DEPENDS "${repo_root}/badge_scripts/lib/*.lua")
set(bundle "${CMAKE_CURRENT_BINARY_DIR}/offline_libraries.inc")
add_custom_command(OUTPUT "${bundle}"
    COMMAND "${PYTHON}" "${packer}" --output "${bundle}" ${shell_sources}
    DEPENDS "${packer}" ${shell_sources}
    VERBATIM)
target_sources(${COMPONENT_LIB} PRIVATE "${bundle}")
target_include_directories(${COMPONENT_LIB} PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")

# Keep the model in the app image so existing appdata partitions are untouched.
idf_component_get_property(sr_dir espressif__esp-sr COMPONENT_DIR)
set(wake_model "${CMAKE_CURRENT_BINARY_DIR}/wake_model.bin")
file(GLOB wake_inputs "${sr_dir}/model/wakenet_model/wn9_jarvis_tts/*")
add_custom_command(OUTPUT "${wake_model}"
    COMMAND "${PYTHON}" "${repo_root}/scripts/pack_wake_model.py" "${sr_dir}" "${wake_model}"
    DEPENDS "${repo_root}/scripts/pack_wake_model.py" ${wake_inputs} VERBATIM)
add_custom_target(wake_model_data DEPENDS "${wake_model}")
target_add_binary_data(${COMPONENT_LIB} "${wake_model}" BINARY DEPENDS wake_model_data)

# The text renderer draws every label: -O2, though the firmware builds at -Og.
set_source_files_properties(text.c PROPERTIES COMPILE_OPTIONS "-O2")
