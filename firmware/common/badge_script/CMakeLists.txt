# Lua scripts on the badge (include/badge_script.h).
idf_component_register(
    SRCS "badge_script.c"
    INCLUDE_DIRS "include"
    REQUIRES lua json kernel_abi)
