# Lua 5.4.7 (README.md: one marked change in lstrlib.c). The interpreter's own warnings are not ours
# to fix. Not built: the libraries the badge's sandbox never opens (io, os, package, debug, linit).
idf_component_register(
    SRCS "lapi.c" "lauxlib.c" "lbaselib.c" "lcode.c" "lcorolib.c" "lctype.c" "ldebug.c" "ldo.c"
         "ldump.c" "lfunc.c" "lgc.c" "llex.c" "lmathlib.c" "lmem.c" "lobject.c" "lopcodes.c" "lparser.c"
         "lstate.c" "lstring.c" "lstrlib.c" "ltable.c" "ltablib.c" "ltm.c" "lundump.c" "lutf8lib.c"
         "lvm.c" "lzio.c"
    INCLUDE_DIRS ".")
target_compile_options(${COMPONENT_LIB} PRIVATE -w -O2)
# C stack: each nested C call (pcall, a gsub callback, a metamethod) costs up to ~1.3 KB on the
# S3 (measured with -fstack-usage); 40 of them (Lua's default is 200) fit the script task's 96 KB
# stack (ear-voice main/lua_runtime.c). LUA_BADGE: pattern matching counts against the step limit.
target_compile_definitions(${COMPONENT_LIB} PUBLIC LUAI_MAXCCALLS=40 LUA_BADGE)
