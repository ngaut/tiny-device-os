Lua 5.4.7: github.com/lua/lua tag v5.4.7 (commit 1ab3208a1fceb12fca8f24ba57d6e13c5bff15e3, 2024-06-13).
One change, only with LUA_BADGE defined: lstrlib.c's match() calls badge_script_match_step(), so
pattern matching counts against the script's instruction limit (marked "badge" there).
lua.c, onelua.c, ltests.c/h, the manual and the test suite are left out. MIT licence: LICENSE.
Built into the badge by firmware/common/badge_script (sandboxed: no io, os, package, debug).
