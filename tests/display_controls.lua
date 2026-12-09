-- display.lua's finger-size rule for app controls, in plain Lua with a stub screen. Run by
-- tests/test_shell_policy.py: lua_host tests/display_controls.lua <repo root>
local root = arg[1] or '.'
local f = assert(io.open(root .. '/badge_scripts/lib/display.lua', 'rb'))
local source = f:read('a')
f:close()

-- An app VM: no sys(), so display.lua checks controls as it does for every generated app.
gfx = setmetatable({}, {__index = function() return function() return 0 end end})
now = function() return 0 end
local function app() return assert(load(source, 'display.lua'))() end

local count = 0
local function check(ok, ...)
  count = count + 1
  if not ok then error(table.concat({...}, ' '), 2) end
end
local function fails(fn, words, what)
  local ok, err = pcall(fn)
  check(not ok, what, 'did not fail')
  check(tostring(err):find(words, 1, true), what, 'failed with', tostring(err))
end

local d = app()
local Z = d.zones
check(Z.tap == 40 and Z.gap == 6, 'the contract names the finger size')

-- The word-practice app that was hard to tap: 24 px answers 2 px apart.
d.begin('quiz')
fails(function() d.pill(1, 20, 112, 200, 24, 'teacher') end, 'is 200x24 px', 'a 24 px answer')
d.begin('quiz')
d.pill(1, 20, 112, 200, 40, 'teacher')
d.pill(2, 20, 152, 200, 40, 'friend')                      -- touching is allowed, as keys do
d.begin('quiz')
d.pill(1, 20, 112, 200, 40, 'teacher')
fails(function() d.pill(2, 20, 150, 200, 40, 'friend') end, 'overlap', 'answers 2 px over each other')
fails(function() d.pill('next', 60, 140, 120, 44, 'Next') end, 'overlap', 'a button over an answer')
fails(function() d.text_action('more', 10, 200, 90, 20, 'More') end, 'is 90x20 px', 'a small text action')
fails(function() d.control('x', 0, 0, 8, 44, 'x') end, 'is 8x44 px', 'a narrow control')

-- What is fine: finger-sized, apart, a fresh view, a segmented track, an unlabelled board.
d.begin('quiz')
d.pill(1, 20, 100, 200, 40, 'teacher')
d.pill(2, 20, 146, 200, 40, 'friend')
d.control('add', 30, 192, 180, 40, 'Add')
d.begin('menu')
d.segments(20, 20, 200, 44, {{'low', 'Low'}, {'mid', 'Mid'}, {'high', 'High'}}, 2)
d.pill('go', 60, 80, 120, 44, 'Go')
for row = 0, 7 do
  for col = 0, 7 do d.target(col * 30, row * 30, 30, 30, row * 8 + col) end   -- board cells
end
fails(function() d.segments(20, 150, 200, 44, {{'a', 'A'}, {'b', 'B'}, {'c', 'C'}, {'d', 'D'}, {'e', 'E'}, {'f', 'F'}}) end,
  'is 33x44 px', 'six segments in 200 px')

-- d.choices stacks finger-sized answers and says how many fit.
d.begin('quiz')
local below = d.choices({'老師', '朋友', '家人'}, 100, 240)
check(below <= 240 and below >= 100 + 3 * Z.tap + 2 * Z.gap, 'three choices fit below y=100', tostring(below))
check(d.hit(120, 100 + 5) == 1 and d.hit(120, below - 5) == 3, 'each choice is its own target')
d.begin('quiz')
fails(function() d.choices({'a', 'b', 'c', 'd'}, 100, 240) end, 'show at most 3 at once', 'four choices in 140 px')
d.begin('quiz')
d.choices({{'yes', 'Yes'}, {nil, 'Maybe'}, {'no', 'No', color = d.danger}}, 40, 200)
check(d.hit(120, 45) == 'yes' and d.hit(120, 195) == 'no', 'choices keep their IDs')

-- The system shell lays out its own screens and keeps its denser keyboard.
sys = function() end
local shell = app()
shell.begin('keyboard')
shell.pill('k1', 6, 70, 74, 38, 'abc')
shell.pill('k2', 83, 70, 74, 38, 'def')
sys = nil

print('ok ' .. count)
