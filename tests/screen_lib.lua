-- screen.lua's own logic in plain Lua (no graphics): expressions, texts, pages, and a data app's
-- state, taps and new days. Run by tests/test_data_apps.py: lua_host tests/screen_lib.lua <repo root>
local root = arg[1] or '.'
local function read(path)
  local f = assert(io.open(root .. '/' .. path, 'rb'))
  local s = f:read('a')
  f:close()
  return s
end

-- ui as nodes the tests can read; store as a table; ui.app keeps the app it is given.
local ui = {colors = {bg = 1, accent = 2}}
for _, k in ipairs{'title', 'text', 'note', 'big', 'ring', 'bar', 'dots', 'buttons', 'checks'} do
  ui[k] = function(a, b, c) return {k = k, a, b, c} end
end
function ui.stat(a, b) return {k = 'stat', a, b} end
function ui.choices(items, chosen) return {k = 'choices', items, chosen} end
function ui.chart(t) return {k = 'chart', t} end
function ui.page(rows) return {k = 'page', rows = rows} end
function ui.group(t) return {k = 'group', t = t} end
for _, k in ipairs{'circle', 'rect', 'line', 'arc', 'poly', 'path', 'label'} do ui[k] = function(t) return {k = k, t = t} end end
local app
function ui.app(t) app = t end
local kept = {}
store = {get = function(k) return kept[k] end, set = function(k, v) kept[k] = v end}
function use(name) assert(name == 'ui', name) return ui end

local S = assert(load(read('badge_scripts/lib/screen.lua'), 'screen.lua'))()

local count = 0
local function check(ok, ...)
  count = count + 1
  if not ok then error(table.concat({...}, ' '), 2) end
end
local function eq(got, want, what) check(got == want, what, tostring(got), '~=', tostring(want)) end

-- ---------------------------------------------------------------- expressions
local st = {a = 3, b = 4, on = true, off = false}
eq(S.eval('a + b * 2', st), 11, 'precedence')
eq(S.eval('(a + b) * 2', st), 14, 'parentheses')
eq(S.eval('a - b - 1', st), -2, 'left to right')
eq(S.eval('-a + 10', st), 7, 'unary minus')
eq(S.eval('b / a', st), 4 / 3, 'division')
eq(S.eval('a / 0', st), 0, 'division by zero is 0')
eq(S.eval('7 % 3', st), 1, 'remainder')
eq(S.eval('a < b and on', st), true, 'and')
eq(S.eval('a > b or off', st), false, 'or')
eq(S.eval('not off', st), true, 'not')
eq(S.eval('a == 3', st), true, '==')
eq(S.eval('a != 3', st), false, '!=')
eq(S.eval('a >= 3 and b <= 4', st), true, '>= <=')
eq(S.eval('min(a, b, 2) + max(a, b)', st), 6, 'min max')
eq(S.eval('floor(b / a) + round(2.5) + abs(0 - 2)', st), 6, 'floor round abs')
eq(S.eval('missing + 1', st), 1, 'a name not in state is 0')
eq(S.eval(5, st), 5, 'a number is itself')
check(not pcall(S.eval, 'a +', st), 'a broken expression is an error')
check(not pcall(S.eval, 'a b', st), 'two names are an error')

-- ---------------------------------------------------------------- texts
eq(S.text(3), '3', 'whole number')
eq(S.text(2.5), '2.5', 'a half')
eq(S.text(4 / 3), '1.33', 'two places')
eq(S.text(2.0), '2', 'a float that is whole')
eq(S.text(true), 'yes', 'true')
eq(S.fmt('{a} of {a + b}', st), '3 of 7', 'expressions in a text')
eq(S.fmt('{a} of {b}', nil), '{a} of {b}', 'a screen (no state) shows its text as it is')

-- ---------------------------------------------------------------- a data app
local def = {
  title = 'Water',
  state = {glasses = 0, goal = 8, shown = false},
  daily = {'glasses', 'chores'},
  rows = {
    {k = 'big', text = '{glasses} / {goal}'},
    {k = 'ring', fraction = 'glasses / goal', text = '{round(glasses / goal * 100)}%'},
    {k = 'note', text = 'Goal reached', ['if'] = 'glasses >= goal'},
    {k = 'buttons', items = {{label = '-1', ['do'] = {{add = 'glasses', by = -1, min = 0}}},
                             {label = '+1', main = true, ['do'] = {{add = 'glasses', by = 1, max = 20}, {sound = 'tick'}}}}},
    {k = 'checks', key = 'chores', items = {'Dishes', 'Plants'}},
    {k = 'choices', set = 'goal', items = {'6', '8', '10'}, values = {6, 8, 10}},
    {k = 'text', text = '{chores_done} of {chores_total} chores'},
  },
}
S.app(def)
check(app and app.full == false, 'a page app is not full screen')
local s = app.init()
eq(s.glasses, 0, 'starts at its first value')
local page = app.view(s)
eq(#page.rows, 7, 'title and six rows (the goal note hidden)')
eq(page.rows[2][1], '0 / 8', 'the big value shows its expression')
eq(page.rows[3][1], 0, 'the ring is empty')

local sounds, asked = {}, 0
local fx = {sound = function(n) sounds[#sounds + 1] = n end, clock = function(what) eq(what, 'day', 'asks the day') asked = asked + 1 end}
local function tap(label)
  for id, t in pairs((function() local _, taps = S.page(def, s) return taps end)()) do
    local r, i = t[1], t[2]
    if (r.items[i].label or r.items[i]) == label then app.update(s, {tap = id}, fx) return end
  end
  error('no control ' .. label)
end
app.view(s)
tap('+1')
eq(s.glasses, 1, '+1 adds')
eq(kept.glasses, '1', 'and keeps it in the store')
eq(sounds[1], 'tick', 'with its sound')
eq(asked, 1, 'a change asks the day (daily names)')
tap('-1') tap('-1')
eq(s.glasses, 0, 'min holds')
for _ = 1, 25 do tap('+1') end
eq(s.glasses, 20, 'max holds')
tap('Dishes')
eq(s.chores_done, 1, 'a check counts')
eq(kept.chores, 'Dishes', 'the store keeps what is done, by its words')
tap('10')
eq(s.goal, 10, 'a choice sets its name')
page = app.view(s)
eq(page.rows[2][1], '20 / 10', 'texts follow the state')
eq(page.rows[4][1], 'Goal reached', 'a row shown when its expression holds')
eq(#page.rows, 8, 'now with the goal note')

-- a new day: daily names start again, keeping what changed since the day was last asked
app.update(s, {type = 'day', ok = true, value = {year = 2026, month = 12, day = 15}}, fx)
eq(kept['.day'], '2026-12-15', 'the first day is only noted')
eq(s.glasses, 20, 'nothing starts again on the first answer')
tap('+1')                     -- (20 is the max: no change) then one taken off, after the day was asked
tap('-1')
app.update(s, {type = 'day', ok = true, value = {year = 2026, month = 12, day = 16}}, fx)
eq(s.glasses, 0, 'a new day: glasses from 0, plus the -1 since, never below where they start')
check(s.chores_done == 0, 'a new day: the checklist starts again')
eq(s.goal, 10, 'a name not daily stays')

-- a new version of the app keeps what was saved
local s2 = S.load(def)
eq(s2.goal, 10, 'state comes back from the store')
-- a version whose goal starts at 12: the goal starts afresh once, the rest stays
def.state.goal = 12
local s3 = S.load(def, {version = 'v2', fresh = {'goal'}})
eq(s3.goal, 12, 'a new first value starts afresh')
eq(s3.glasses, s2.glasses, 'what else was saved stays')
kept.goal = '6'
eq(S.load(def, {version = 'v2', fresh = {'goal'}}).goal, 6, 'once: later changes stay')

-- ---------------------------------------------------------------- a screen and a picture
local tree, taps = S.page({title = 'Hi', rows = {{k = 'text', text = 'Hello {x}'}, {k = 'ring', fraction = 0.5, text = '50%'}}})
eq(tree.rows[2][1], 'Hello {x}', 'a screen has no state')
eq(tree.rows[3][1], 0.5, 'a screen ring')
check(next(taps) == nil, 'a screen has nothing to tap')
local pic = S.picture({picture = {{type = 'circle', x = 1, y = 2, r = 3, color = 5}}, bg = 9})
eq(pic.t[1].t.color, 9, 'a picture over its background')
eq(pic.t[2].t.r, 3, 'its shapes')

print('ok ' .. count)
