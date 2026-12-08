/* Plain Lua for host tests of the shell's pure Lua (tests/test_shell_policy.py): no graphics,
   no badge, milliseconds a run. The same Lua build as the badge, so the language matches. */
#include <stdio.h>
#include "lua.h"
#include "lauxlib.h"
#include "lualib.h"

void badge_script_match_step(lua_State *L) { (void)L; }

int main(int argc, char **argv)
{
    if (argc < 2) { fprintf(stderr, "usage: lua_host script.lua [args]\n"); return 2; }
    lua_State *L = luaL_newstate();
    luaL_openlibs(L);
    lua_newtable(L);
    for (int i = 0; i < argc; i++) { lua_pushstring(L, argv[i]); lua_rawseti(L, -2, i - 1); }
    lua_setglobal(L, "arg");
    int failed = luaL_dofile(L, argv[1]);
    if (failed) fprintf(stderr, "%s\n", lua_tostring(L, -1));
    lua_close(L);
    return failed;
}
