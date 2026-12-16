-- lang.lua's words in plain Lua (tests/test_lang.py): lua_host tests/lang_lib.lua <repo root>
local root = arg[1] or '.'
local f = assert(io.open(root .. '/badge_scripts/lib/lang.lua', 'rb'))
local src = f:read('a')
f:close()
local kept, room = {}, math.huge                -- the shell's store; room: bytes it may still take
store = {get = function(k) return kept[k] end, set = function(k, v)
  if v and #v > 4096 then return false, 'full' end
  local size = 0
  for key, val in pairs(kept) do if key ~= k then size = size + #key + #val + 3 end end
  if v and size + #k + #v + 3 > room then return false, 'full' end
  kept[k] = v
  return true
end}
local function fresh() return assert(load(src, 'lang.lua'))(nil, {}) end
local T = fresh()

local count = 0
local function eq(got, want, what)
  count = count + 1
  if got ~= want then error(what .. ': ' .. tostring(got) .. ' ~= ' .. tostring(want), 2) end
end

local ZH = table.concat({
  'Settings\t设置', 'Next try in %ss\t%s 秒后重试', 'Connecting to %t\t正在连接%t', 'Cloud via USB\t云端（USB）',
  'Cloud\t云端', 'On %s\t已连接 %s', 'Remove %t?\t移除%t？', '%s apps\t%s 个应用', 'Battery %s%\t电量 %s%',
  'Wi-Fi   %s/%s\tWi-Fi   %s/%s', ''}, '\n')

eq(T.code(), 'en', 'English until the wearer chooses')
eq(T'Settings', 'Settings', 'English is the source')
eq(T.ready(), true, 'English is always here')
eq(T.set('xx'), false, 'an unknown language is refused')
eq(T.set('zh'), true, 'Chinese')
eq(kept.lang, 'zh', 'the choice is kept')
eq(T.ready(), false, 'no words yet')
eq(T'Settings', 'Settings', 'English until Jarvis sends the words')
eq(T.have(), '', 'it has none')
eq(T.take({lang = 'ja', id = 'j1', text = 'Settings\t設定\n'}), false, "another language's words are refused")
eq(T.take({lang = 'zh', id = 'z1', text = ZH}), true, 'the words Jarvis sent')
eq(T.have(), 'z1', 'which it has')
eq(T'Settings', '设置', 'a word')
eq(T'Something only an app says', 'Something only an app says', 'no words: as it is')
eq(T('Next try in 12s'), '12 秒后重试', '%s: a number kept')
eq(T('Connecting to Cloud via USB'), '正在连接云端（USB）', '%t: said in the language too')
eq(T('On Home'), '已连接 Home', "%s: a network's name stays itself")
eq(T('Remove 3 apps?'), '移除3 个应用？', '%t of a %s key')
eq(T('Battery 80%'), '电量 80%', 'a literal % in a key')
eq(T('Wi-Fi   2/3'), 'Wi-Fi   2/3', 'the most particular key wins')
eq(T(nil), nil, 'nil passes')

T = fresh()                                     -- the badge restarts: the words were kept
eq(T.code(), 'zh', 'the language kept')
eq(T.have(), 'z1', 'and its words')
eq(T'Settings', '设置', 'drawn from the store')

local long = {}                                 -- a table larger than one store value: kept in parts
for i = 1, 400 do long[#long + 1] = 'Word number ' .. i .. '\t第' .. i .. '个词' end
local text = table.concat(long, '\n') .. '\n'
eq(T.take({lang = 'zh', id = 'z2', text = text}), true, 'a long table')
T = fresh()
eq(T('Word number 400'), '第400个词', 'its last part too')
eq(T('Settings'), 'Settings', 'the old table is gone')
eq(T.take({lang = 'zh', id = 'z1', text = ZH}), true, 'a short one again')
eq(kept.words2, nil, 'its old parts removed')

eq(T.take({lang = 'zh', id = 'z4', part = 2, parts = 2, text = 'Cloud\t云\n'}), 'part', 'a part: more to come')
eq(T'Settings', '设置', 'the old words until all parts are here')
eq(T.take({lang = 'zh', id = 'z5', part = 1, parts = 2, text = 'Settings\t设定\n'}), 'part', 'another table: begun again')
eq(T.take({lang = 'zh', id = 'z5', part = 1, parts = 2, text = 'Settings\t设定\n'}), 'part', 'a part twice: once')
eq(T.take({lang = 'zh', id = 'z5', part = 2, parts = 2, text = 'Cloud\t云\n'}), true, 'all parts')
eq(T'Settings' .. T'Cloud', '设定云', 'put together')
eq(T.have(), 'z5', 'kept as one')
eq(T.take({lang = 'zh', id = 'z1', text = ZH}), true, 'back to the first')

T.set('ja')
eq(T.have(), '', 'Japanese: none of its words yet')
eq(T'Settings', 'Settings', 'English meanwhile')
eq(T.set('zh'), true, 'Chinese again')
eq(T'Settings', '设置', 'its words are still kept')

room = 30                                       -- a full store: the words still show, until a restart
eq(T.take({lang = 'zh', id = 'z3', text = 'Settings\t设定\n'}), true, 'taken')
eq(T'Settings', '设定', 'drawn from memory')
eq(kept.words, nil, 'nothing half-kept')
room = math.huge

eq(T.set('en'), true, 'back to English')
eq(T('Next try in 12s'), 'Next try in 12s', 'English again')
print(count .. ' checks passed')
