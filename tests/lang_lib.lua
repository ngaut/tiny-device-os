-- lang.lua's words in plain Lua (tests/test_lang.py): lua_host tests/lang_lib.lua <repo root>
local root = arg[1] or '.'
local f = assert(io.open(root .. '/badge_scripts/lib/lang.lua', 'rb'))
local src = f:read('a')
f:close()
local kept = {}
store = {get = function(k) return kept[k] end, set = function(k, v) kept[k] = v end}
local T = assert(load(src, 'lang.lua'))(nil, {})

local count = 0
local function eq(got, want, what)
  count = count + 1
  if got ~= want then error(what .. ': ' .. tostring(got) .. ' ~= ' .. tostring(want), 2) end
end

eq(T.code(), 'en', 'English until the wearer chooses')
eq(T'Settings', 'Settings', 'English is the source')
eq(T.set('xx'), false, 'an unknown language is refused')
eq(T.set('zh'), true, 'Chinese')
eq(kept.lang, 'zh', 'the choice is kept')
eq(T'Settings', '设置', 'a word')
eq(T'Something only an app says', 'Something only an app says', 'no words: as it is')
eq(T('Next try in 12s'), '12 秒后重试', '%s: a number kept')
eq(T('Connecting to Cloud via USB'), '正在连接云端（USB）', '%t: said in the language too')
eq(T('On Home'), '已连接 Home', "%s: a network's name stays itself")
eq(T('Remove 3 apps?'), '移除3 个应用？', '%t of a %s key')
eq(T('Battery 80%'), '电量 80%', 'a literal % in a key')
eq(T('Wi-Fi   2/3'), 'Wi-Fi   2/3', 'the most particular key wins')
eq(T(nil), nil, 'nil passes')
eq(T.set('en'), true, 'back to English')
eq(T('Next try in 12s'), 'Next try in 12s', 'English again')
print(count .. ' checks passed')
