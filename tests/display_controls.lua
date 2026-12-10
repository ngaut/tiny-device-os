-- display.lua's finger-size rule for app controls, in plain Lua with a stub screen. Run by
-- tests/test_shell_policy.py: lua_host tests/display_controls.lua <repo root>
local root = arg[1] or '.'
local f = assert(io.open(root .. '/badge_scripts/lib/display.lua', 'rb'))
local source = f:read('a')
f:close()

-- An app VM: no sys(), so display.lua checks controls as it does for every generated app.
-- Text is half its size wide per byte, as a stand-in for measured glyphs.
local canvas = 240
gfx = setmetatable({
  text = function(x, y, t, color, size) last_color = color return #t * (size or 16) // 2 end,
  canvas = function(n) if n then canvas = n end return canvas end,
}, {__index = function() return function() return 0 end end})
now = function() return 0 end
local function app() return assert(load(source, 'display.lua'))() end
-- The libraries display.lua loads on demand (layout.lua while an app is tried on).
use = function(name) return assert(loadfile(root .. '/badge_scripts/lib/' .. name .. '.lua'))() end
local lib_use = use
-- As Jarvis's try-on: layout flaws are errors (display_strict; on the badge, the app's load name).
display_strict = true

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
d = app()   -- a tap makes the app live: start strict again
d.begin('quiz')
fails(function() d.choices({'a', 'b', 'c', 'd'}, 100, 240) end, 'show at most 3 rows at once', 'four choices in 140 px')
d.begin('quiz')
d.choices({{'yes', 'Yes'}, {nil, 'Maybe'}, {'no', 'No', color = d.danger}}, 40, 200)
check(d.hit(120, 45) == 'yes' and d.hit(120, 195) == 'no', 'choices keep their IDs')
d = app()   -- a tap makes the app live: start strict again
d.begin('quiz')
d.choices({{id = 'a', label = 'Apple'}, {id = 'b', label = 'Bee'}}, 40, 200)
check(d.hit(120, 45) == 'a', 'choices take named id and label')
d = app()   -- a tap makes the app live: start strict again
fails(function() d.choices({{id = 'a'}}, 40, 200) end, 'has no label', 'a choice without a label')

-- The system shell lays out its own screens and keeps its denser keyboard.
sys = function() end
local shell = app()
shell.begin('keyboard')
shell.pill('k1', 6, 70, 74, 38, 'abc')
shell.pill('k2', 83, 70, 74, 38, 'def')
sys = nil

print('ok ' .. count)

-- Text never lands on a control or on other text.
d.begin('text')
d.pill('next', 60, 150, 120, 44, 'Next')
fails(function() d.label(120, 160, 'Correct!', d.accent, 18) end, 'overlap', 'feedback over a button')
d.begin('text')
d.label(120, 150, 'Last five rolls', d.dim, 16)
fails(function() d.label(120, 156, 'No rolls yet', d.ink, 22) end, 'overlap', 'two labels on one line')
fails(function() d.pill('roll', 40, 140, 160, 44, 'Roll') end, 'covers the text', 'a button over a label')
d.begin('text')
for i, line in ipairs({'one', 'two', 'three'}) do d.label(120, 40 + (i - 1) * 16, line, d.ink, 16) end
d.label(120, 40, 'one', d.ink, 16)
d.pill('ok', 60, 120, 120, 44, 'It fits')
check(true, 'touching lines, a redrawn label and a control\'s own label pass')

-- A number pad: twelve keys in three columns.
d.begin('pad')
local below = d.choices({'1', '2', '3', '4', '5', '6', '7', '8', '9', 'C', '0', 'OK'}, 60, 240, 20, 3)
check(below <= 240 and d.hit(20, 70) == 1 and d.hit(200, 230) == 12, 'a keypad fills three columns', tostring(below))
d = app()   -- a tap makes the app live: start strict again
fails(function() d.choices({'a', 'b', 'c', 'd', 'e', 'f'}, 60, 240, 20, 6) end, 'use at most 4 columns', 'six columns')

-- After its first tap (or 10 s) a running app is never broken for layout: the flaw is logged.
d = app()
d.begin('live')
d.hit(0, 0)
local said = {}
print = function(m) said[#said + 1] = m end
d.pill(1, 20, 112, 200, 24, 'teacher')
d.label(120, 120, 'over it', d.ink, 16)
check(#said == 2 and said[1]:find('216') == nil and said[1]:find('200x24', 1, true), 'flaws are logged once a tap made it live', said[1])
d.label(120, 120, 'over it', d.ink, 16)
check(#said == 2, 'each flaw is told once')
now = function() return 20000 end
local e = app()
now = function() return 30001 end
e.begin('late')
e.pill(1, 20, 112, 200, 24, 'teacher')
check(#said == 3, 'and so is one 10 s after it started')

-- A long list pages: six chores under a title, with a 'more' control.
print = function() end
d = app()
d.begin('chores')
local chores = {'Bed', 'Dishes', 'Laundry', 'Trash', 'Plants', 'Mail'}
local below2, pages = d.choices(chores, 60, 240, 18, 1, 1)
check(pages == 2 and below2 <= 240 and d.hit(120, 70) == 1, 'six chores make two pages', tostring(pages), tostring(below2))
d = app()
d.begin('chores')
d.choices(chores, 60, 240, 18, 1, 2)
check(d.hit(120, 70) == 4, 'page 2 starts at the fourth chore')
d = app()
d.begin('chores')
d.choices(chores, 60, 240, 18, 1, 3)
check(d.hit(120, 70) == 1, 'pages wrap')

-- A tick inside a row belongs to it; one over the row's own label does not.
d = app()
d.begin('ticks')
d.pill(1, 12, 60, 216, 44, 'Dishes')
d.label(30, 72, 'v', d.accent, 16)
fails(function() d.label(120, 72, 'done', d.accent, 16) end, 'overlap', 'a mark on the row label')
fails(function() d.label(120, 96, 'feedback', d.accent, 16) end, 'drawn over control', 'text across the row edge')

-- Light text on a light pill turns dark; on the dark surface it stays light.
d = app()
d.begin('contrast')
d.pill('pause', 20, 20, 90, 44, 'Pause', d.ink, d.dim)
check(last_color == d.bg, 'ink on a dim pill becomes dark', tostring(last_color))
d.pill('go', 130, 20, 90, 44, 'Go', d.ink)
check(last_color == d.ink, 'ink on the surface stays light')

-- A maxWidth narrower than one glyph would leave nothing (or dots) where the app meant text.
d = app()
d.begin('letters')
fails(function() d.label(60, 20, 'T', d.accent, 88, 30) end, 'at most size 60 fits', 'tried on, the writer hears the size that fits')
display_strict, display_lenient = nil, true                    -- a relaxed install (or an app from Kept)
d = app()
d.begin('letters')
local drawn, real = {}, gfx.text
gfx.text = function(x, y, t, c, size, ...) if y > -400 then drawn[#drawn + 1] = {t, size, y} end return real(x, y, t, c, size, ...) end
local w = d.label(60, 20, 'T', d.accent, 88, 30)
gfx.text = real
check(drawn[1][1] == 'T' and w <= 30 and drawn[1][2] == 60 and drawn[1][3] == 48,
  'running, a letter too big for its column is drawn smaller on the same baseline, not cut to dots',
  tostring(drawn[1][1]), tostring(drawn[1][2]), tostring(drawn[1][3]), w)
display_strict, display_lenient = true, nil
d = app()
d.begin('letters')
d.label(60, 120, 'T', d.accent, 88, 60)
d.label(120, 160, 'a long line of words', d.ink, 16, 60)
check(true, 'a measured letter, and a long line cut short with its dots, are fine')

-- The same text redrawn a few px off is its shadow, not a second line over it.
d = app()
d.begin('shadow')
d.label(122, 63, 'TiDB', 0x17324d, 48)
d.label(120, 60, 'TiDB', d.accent, 48)
check(true, 'a drop shadow is not an overlap')
fails(function() d.label(120, 80, 'TiDB', d.accent, 48) end, 'overlap', 'the same text a line lower')

-- Text sits wholly inside a ring or outside it, never across its stroke; lines may not overprint.
d = app()
d.begin('ring')
d.circle(120, 120, 60, d.accent, false, 6)
d.label(120, 105, '25', d.ink, 32)
fails(function() d.label(120, 58, 'Focus', d.dim, 16) end, 'crosses the edge of the circle', 'a caption on the stroke')
d.label(120, 190, 'Ready', d.dim, 16)
d.begin('laps')
d.label(120, 200, '1. 00:01', d.ink, 12)
fails(function() d.label(120, 209, '2. 00:02', d.ink, 12) end, 'overlap', 'size-12 lines 9 px apart')
d.begin('piece')
d.circle(12, 20, 11, d.surface, true)
d.label(12, 13, 'X', d.ink, 16)
check(true, 'a letter on a filled piece is inside it')

-- Launched from Kept (no try-on), an app is never refused and never pays for the rules: layout.lua
-- is not even loaded.
display_strict = nil
local said2, wanted = {}, {}
print = function(m) said2[#said2 + 1] = m end
local before = use
use = function(name) wanted[#wanted + 1] = name return before(name) end
d = app()
d.begin('kept')
d.pill(1, 20, 112, 200, 24, 'teacher')
d.label(120, 120, 'over it', d.ink, 16)
check(#said2 == 0 and #wanted == 0, 'a launched app skips the layout rules', tostring(said2[1]), tostring(wanted[1]))
use = before
display_strict = true


-- A question drawn on the first answer's top edge is not a tick inside it (the capitals quiz).
d = app()
d.begin('capitals')
d.choices({'Paris', 'Rome', 'Madrid', 'Lisbon'}, 48, 234, 16)
fails(function() d.label(120, 44, 'Capital of France?', d.ink, 18, 230) end, 'drawn over control', 'a question on an answer')
-- Text in the square's corners runs off the round glass.
d.begin('corner')
fails(function() d.label(2, 2, 'Score', d.ink, 16, 80, 'left') end, 'runs past the round screen', 'a corner label')

-- d.stack: the app names its rows, the library places them (stack.lua, loaded through use).
local stack_source = assert(io.open(root .. '/badge_scripts/lib/stack.lua', 'rb')):read('a')
local loaded
use = function(name)
  if name == 'display' then return d end
  if name ~= 'stack' then return lib_use(name) end
  if not loaded or loaded[1] ~= d then loaded = {d, assert(load(stack_source, 'lib:stack'))()} end
  return loaded[2]
end
local function stack(key, rows)
  d = app()
  d.begin(key)
  return d.stack(rows)
end
-- The capitals quiz, laid out by rows: nothing overlaps, every answer is a finger-sized target.
local pages = stack('quiz', {{'title', 'World Capitals'}, {'note', 'Q 1/10   Score 0'},
  {'text', 'What is the capital of France?'}, {'choices', {'Paris', 'Rome', 'Madrid', 'Lisbon'}}})
check(pages == 1 and d.hit(60, 225) == 3 and d.hit(180, 225) == 4, 'four short answers in a 2x2 grid under a question', tostring(d.hit(60, 225)))
-- A counter: title, a big value, two actions; the first is the main one.
stack('counter', {{'title', 'Counter'}, {'big', 42}, {'actions', {{'minus', '-'}, {'plus', '+'}}}})
check(d.hit(80, 175) == 'minus' and d.hit(160, 175) == 'plus', 'actions sit side by side at the bottom')
-- A tip calculator's first screen: a value over a twelve-key pad.
stack('tip', {{'title', 'Bill amount'}, {'big', '0.00'},
  {'choices', {'1', '2', '3', '4', '5', '6', '7', '8', '9', 'C', '0', 'OK'}, cols = 3}})
check(d.hit(40, 230) == 10 and d.hit(200, 230) == 12, 'a keypad fits under a title and a value')
-- Six chores page instead of failing; a skipped row (nil) leaves no hole.
local chores = {'Make the bed', 'Brush teeth', 'Get dressed', 'Eat breakfast', 'Tidy my room', 'Pack my bag'}
pages = stack('todo', {{'title', "Today's checklist"}, nil, {'note', 'Tap to tick'},
  {'choices', chores, page = 1}})
check(pages >= 2, 'six chores page', tostring(pages))
d = app()
d.begin('todo')
fails(function() d.stack({{'title', 'Chores'}, {'text', 'Long text here'}, {'choices', chores}}) end,
  'give the choices page=1', 'six chores without page')
-- Too much for one screen says what took the room.
d = app()
d.begin('full')
fails(function() d.stack({{'title', 'A'}, {'big', 1}, {'actions', {'a'}}, {'actions', {'b'}}, {'actions', {'c'}},
  {'actions', {'d'}}, {'actions', {'e'}}}) end, 'd.stack rows need', 'seven rows')
fails(function() d.stack({{'button', 'A'}}) end, 'start it with its kind', 'an unknown row')
-- The water reminder: a ring with its value inside, two actions below; a stat row and a box.
stack('water', {{'title', 'Water'}, {'ring', 3 / 8, '3/8', note = 'cups'},
  {'actions', {{'add', 'Drink'}, {'undo', 'Undo'}}}})
check(d.hit(90, 215) == 'add', 'the ring leaves the actions their row')
local box
stack('stats', {{'title', 'Spending'}, {'stat', 'Today', '12.50'}, {'stat', 'Month', '340.00'}, {'bar', 0.4},
  {'box', h = 60, id = 'chart', draw = function(x, y, w, h) box = {x, y, w, h} end}})
check(box and box[3] >= 180 and d.hit(120, box[2] + 30) == 'chart', 'a box is drawn by the app and tappable')
-- A label too long for its control shrinks to 16 px, and fails rather than lose its words.
d = app()
d.begin('labels')
d.pill('a', 12, 20, 216, 44, 'Make the bed')
check(last_color ~= nil, 'a label that fits is drawn')
fails(function() d.choices({'Make the bed', 'Brush teeth', 'Get dressed'}, 80, 200, 20, 3) end,
  'needs', 'three chores side by side')
-- A keypad never pages, even when asked to; a stack too tall for one says so.
d = app()
d.begin('pad')
fails(function() d.stack({{'title', 'Bill'}, {'big', '0'}, {'note', 'Enter the amount'},
  {'choices', {'1', '2', '3', '4', '5', '6', '7', '8', '9', 'C', '0', 'OK'}, cols = 3, page = 1},
  {'actions', {{'next', 'Next'}}}}) end, 'a key pad shows all its keys', 'a keypad with a title, value and action')
-- A long question is set smaller, never cut.
local said3 = {}
pages = stack('q', {{'title', 'Capitals'}, {'note', 'Question 1 of 10'},
  {'text', 'What is the capital city of Australia?'}, {'choices', {'Sydney', 'Canberra', 'Perth', 'Melbourne'}},
  {'actions', {{'next', 'Skip'}}}})
check(pages == 1, 'a quiz with a long question fits')
print('ok ' .. count)
-- Words too wide for the columns asked for take fewer columns; the overflow lists every row.
stack('modes', {{'title', 'Convert'}, {'choices', {'Length', 'Weight', 'Temperature'}, cols = 3}})
check(d.hit(120, 120) ~= nil, 'three long modes stack instead of losing letters')
d = app()
d.begin('two')
local ok, err = pcall(d.stack, {{'title', 'Unit'}, {'choices', {'a', 'b', 'c'}, cols = 3}, {'stat', 'From', 'km'},
  {'big', 1}, {'stat', 'To', 'mi'}, {'big', 2}, {'actions', {'edit'}}, {'big', 3}, {'big', 4}})
check(not ok and tostring(err):find('stat 22, big', 1, true), 'every row is listed', tostring(err))
print('ok ' .. count)
-- Relaxed, a stack that does not fit still runs: lists squeeze, rows past the bottom are left out.
display_strict, display_lenient = nil, true
print = function() end
stack('relaxed', {{'title', 'A'}, {'big', 1}, {'note', 'x'}, {'choices', {'a', 'b', 'c', 'd', 'e', 'f'}},
  {'actions', {'p'}}, {'actions', {'q'}}, {'actions', {'r'}}, {'actions', {'s'}}})
check(true, 'a relaxed overfull stack draws without leaving the touch area')
display_strict, display_lenient = true, nil
-- A checklist ticks rows, a segmented switch picks one mode, dots mark days, a disabled action
-- shows without a target.
stack('chores', {{'title', 'Today'}, {'checks', {{id = 'bed', label = 'Make the bed', done = true},
  {id = 'teeth', label = 'Brush teeth'}}}, {'segments', {{'km', 'km'}, {'mi', 'mi'}}, 1},
  {'dots', {true, false, true, true, false, false, true}},
  {'actions', {{'pause', 'Pause', disabled = true}, {'start', 'Start'}}}})
local hits = {}
for y = 0, 239, 4 do
  for _, x in ipairs({40, 120, 200}) do local id = d.hit(x, y) if id then hits[id] = true end end
end
check(hits.bed and hits.teeth and hits.km and hits.mi and hits.start and not hits.pause,
  'checks, segments and an enabled action respond; a disabled one does not')
print('ok ' .. count)
-- A switch whose words do not fit becomes a list; a stack outside a render never shows: it says so.
stack('modes', {{'title', 'Convert'}, {'segments', {{'len', 'Length'}, {'mass', 'Weight'}, {'temp', 'Temperature'}}, 3}})
local stepped
for y = 0, 239, 4 do stepped = stepped or d.hit(120, y) end
check(stepped == 'len', 'three long modes become one button that steps to the next', tostring(stepped))
d = app()
fails(function() d.stack({{'title', 'Not shown'}}) end, 'd.render(view,paint,true)', 'a stack outside a render')
print('ok ' .. count)
