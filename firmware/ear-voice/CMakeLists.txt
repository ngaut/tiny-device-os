# Copyright (c) 2026 SDGOODS. SPDX-License-Identifier: Apache-2.0
# Modified by Sugarat: a named, version-pinned product application.
cmake_minimum_required(VERSION 3.16)
# From firmware/common: the hardware (badge_hal), the IMU, the data store, the motion fusion, Lua and
# the badge's Lua runtime, and the kernel's interface (kernel_abi, from abi/kernel.toml).
set(_C "${CMAKE_CURRENT_LIST_DIR}/../common")
set(EXTRA_COMPONENT_DIRS "${_C}/badge_hal" "${_C}/sugarat_imu" "${_C}/app_data_store" "${_C}/motion"
    "${_C}/lua" "${_C}/badge_script" "${_C}/kernel_abi")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
# cJSON recurses about 64 bytes of stack a level (Xtensa, -Og); the default limit of 1000 levels
# would let a deep message overflow the 8 KB network task. Nothing the badge exchanges nests past ~10.
idf_build_set_property(COMPILE_DEFINITIONS "CJSON_NESTING_LIMIT=32" APPEND)
project(helmet_ear_voice)

# Every Lua allocation goes through the heap: -O2, like the Lua VM, though the firmware builds at -Og.
idf_component_get_property(heap_lib heap COMPONENT_LIB)
target_compile_options(${heap_lib} PRIVATE -O2)
