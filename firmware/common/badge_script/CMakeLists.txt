# Lua scripts on the badge (include/badge_script.h).
idf_component_register(
    SRCS "badge_script.c" "raster.c"
    INCLUDE_DIRS "include"
    REQUIRES lua json kernel_abi)

# -O2, though the firmware builds at -Og: the rasterizers and the Lua glue run every frame.
target_compile_options(${COMPONENT_LIB} PRIVATE -O2)
