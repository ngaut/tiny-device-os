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

-- ---------------------------------------------------------------- a timer and a deck of cards
eq(S.eval('clock(75)', {}), '1:15', 'clock: m:ss')
eq(S.eval('clock(3725)', {}), '1:02:05', 'clock: h:mm:ss')
eq(S.eval('clock(0.2)', {}), '0:01', 'clock: a part of a second shows as one')
kept = {}
local tdef = {state = {left = 3, total = 3, rang = false}, timers = {left = {['then'] = {{set = 'rang', to = 'true'}, {sound = 'alarm'}}}},
              rows = {{k = 'big', text = '{clock(left)}'}, {k = 'buttons', items = {
                {label = 'Go', ['do'] = {{start = 'left'}}}, {label = 'Hold', ['do'] = {{pause = 'left'}}}}},
                {k = 'cards', key = 'deck', items = {{'A', 'a'}, {'B', 'b'}}, show = 'Show', known = 'Got it', again = 'Again'}}}
S.app(tdef)
s = app.init()
check(app.tick(s) == nil, 'nothing runs: no ticks')
eq(s.left_running, false, 'a timer starts stopped')
sounds = {}
local function tapdef(d, label, st)
  app.view(st)                                -- (as the badge: the screen is built again after each change)
  local _, taps = S.page(d, st)
  for id, t in pairs(taps) do
    local r, i = t[1], t[2]
    local items = r.k == 'checks' and S.items(r, st) or r.items
    local name = type(i) == 'string' and r[i] or (items[i].label or items[i])
    if name == label then app.update(st, {tap = id}, fx) return end
  end
  error('no control ' .. label)
end
app.view(s)
tapdef(tdef, 'Go', s)
eq(s.left_running, true, 'start runs it')
eq(app.tick(s), 250, 'running: ticks every 250 ms')
app.update(s, {type = 'tick', now = 1000}, fx)
app.update(s, {type = 'tick', now = 2500}, fx)
eq(s.left, 1.5, 'it counts down by the time that passed')
tapdef(tdef, 'Hold', s)
eq(s.left_running, false, 'pause stops it')
eq(kept.left, '1.5', 'and keeps where it is')
app.update(s, {type = 'tick', now = 9000}, fx)
eq(s.left, 1.5, 'paused: time passing changes nothing')
tapdef(tdef, 'Go', s)
app.update(s, {type = 'tick', now = 10000}, fx)
app.update(s, {type = 'tick', now = 12000}, fx)
eq(s.left, 0, 'it stops at 0')
eq(s.rang, true, 'and does its then')
eq(sounds[#sounds], 'alarm', 'with its sound')
eq(s.left_running, false, 'stopped at 0')
-- the deck: show, again (to the end), known, all known
eq(s.deck_at .. '/' .. s.deck_total, '1/2', 'a deck starts at its first card')
local page = app.view(s)
local face = page.rows[3]
eq(face[1], 'A', 'the front first')
tapdef(tdef, 'Show', s)
eq(app.view(s).rows[3][1], 'a', 'then its back')
tapdef(tdef, 'Again', s)
eq(app.view(s).rows[3][1], 'B', 'again: that card goes to the end')
tapdef(tdef, 'Show', s) tapdef(tdef, 'Got it', s)
eq(s.deck_known, 1, 'known counts')
tapdef(tdef, 'Show', s) tapdef(tdef, 'Got it', s)
eq(s.deck_done, true, 'all known: the deck is done')
eq(#app.view(s).rows, 2, 'and shows no card')
local again = S.load(tdef)
eq(again.deck_done, true, 'a deck comes back from the store')
eq(again.left_running, false, 'a timer waits while its app is closed')
local one = S.load({state = {}, rows = {{k = 'cards', key = 'deck', items = {{'A', 'a'}}, show = 'S', known = 'K', again = 'A'}}})
eq(one.deck_at .. '/' .. one.deck_total .. ' ' .. tostring(one.deck_done), '1/1 false', 'the cards changed: dealt afresh')

-- ---------------------------------------------------------------- Jarvis does what the wearer said
kept = {}
local cdef = {state = {glasses = 0, goal = 8}, daily = {'glasses'},
              rows = {{k = 'checks', items = {'Bed', 'Cat'}, key = 'chores'},
                      {k = 'buttons', items = {{label = '+', ['do'] = {{add = 'glasses'}}}}}}}
S.app(cdef)
eq(app.commands.change ~= nil, true, 'a data app offers Jarvis its change command')
s = app.init()
local said = app.update(s, {type = 'command', name = 'change', args = {{add = 'glasses', by = 2}, {check = 'chores', item = 'Cat'}}}, fx)
eq(s.glasses, 2, 'an add, as a tap would')
eq(kept.glasses, '2', 'kept in the store')
eq(kept.chores, 'Cat', 'a checklist item done')
eq(said.glasses, 2, 'what the app shows now comes back')
eq(said.chores_done, 1, 'with what its names make')
app.update(s, {type = 'command', name = 'change', args = {{check = 'chores', item = 'Cat', to = false}}}, fx)
eq(kept.chores, '', 'to = false undoes an item')
eq(app.update(s, {type = 'command', name = 'change', args = 'test'}, fx).error, 'no actions', 'junk changes nothing')
eq(S.app({state = {}, picture = {}, bg = 'black'}) == nil and app.commands, nil, 'a drawing offers none')

-- ---------------------------------------------------------------- an open list: the wearer's own items
kept = {}
local ldef = {state = {}, daily = {},
              rows = {{k = 'checks', items = {'Milk'}, key = 'shop', open = true},
                      {k = 'buttons', items = {{label = 'Clear', ['do'] = {{clear_done = 'shop'}}}}}}}
S.app(ldef)
s = app.init()
eq(table.concat(S.items(ldef.rows[1], s), ','), 'Milk', 'nothing saved: its first items')
local function change(...) return app.update(s, {type = 'command', name = 'change', args = {...}}, fx) end
said = change({add_item = 'shop', item = 'Eggs'}, {add_item = 'shop', item = 'Milk'}, {check = 'shop', item = 'Milk'})
eq(table.concat(S.items(ldef.rows[1], s), ','), 'Milk,Eggs', 'added once each')
eq(kept.shop, '+Milk\n-Eggs', 'kept with what is done')
eq(said.shop, '+Milk\n-Eggs', 'and told back to Jarvis')
eq(s.shop_done .. '/' .. s.shop_total, '1/2', 'counted')
tapdef(ldef, 'Clear', s)
eq(kept.shop, '-Eggs', 'clear_done takes what is done off')
change({remove_item = 'shop', item = 'Eggs'})
eq(kept.shop, '', 'remove_item takes one off')
for i = 1, S.LIST_MOST do change({add_item = 'shop', item = 'i' .. i}) end
change({check = 'shop', item = 'i3'})
change({add_item = 'shop', item = 'more'})
local now_items = S.items(ldef.rows[1], s)
eq(#now_items .. ' ' .. now_items[#now_items], S.LIST_MOST .. ' more', 'full: a done item makes room')
eq(change({add_item = 'shop', item = 'too many'}).error, 'the list is full (30 items)', 'full of things to do: refused')
s = S.load(ldef)
eq(#S.items(ldef.rows[1], s), S.LIST_MOST, 'the items come back from the store')

-- ---------------------------------------------------------------- days kept (history)
kept = {}
local hdef = {state = {glasses = 0, goal = 2}, daily = {'glasses'}, history = {glasses = 3},
              rows = {{k = 'chart', history = 'glasses'}, {k = 'dots', when = 'glasses >= goal'},
                      {k = 'buttons', items = {{label = '+', ['do'] = {{add = 'glasses'}}}}}}}
S.app(hdef)
s = app.init()
local today
local function day(d) today = d app.update(s, {type = 'day', ok = true, value = {year = 2026, month = 12, day = d}}, fx) end
-- (on the badge each tap asks the day and the answer comes at once: the same day, after each tap)
local function plus(n) for _ = 1, n do tapdef(hdef, '+', s) day(today) end end
day(10) plus(2)              -- the 10th: 2
day(11) plus(1)              -- the 11th: 1
day(12) plus(3)              -- the 12th: 3
day(13)                      -- the 13th: nothing yet
eq(kept['.h'], '2026-12-10 2\n2026-12-11 1\n2026-12-12 3', 'each day that ended is kept, before the reset')
eq(s.glasses, 0, 'and the new day starts afresh')
eq(s.glasses_yesterday, 3, 'name_yesterday: the last day kept')
plus(1)
day(14)                      -- three days kept at most: the 10th goes
eq(kept['.h'], '2026-12-11 1\n2026-12-12 3\n2026-12-13 1', 'only as many days as history keeps')
plus(2)
local p = app.view(s)
local chart = p.rows[1][1]
eq(table.concat(chart.values, ','), '1,3,1,2', 'the chart: the days kept, and today last')
eq(table.concat(chart.labels, ','), '11,12,13,14', 'labelled by the day of the month')
local marks = {}
for i, m in ipairs(p.rows[2][1]) do marks[i] = tostring(m) end
eq(table.concat(marks, ','), 'false,true,false,true', 'dots: on each day kept, and today, did it hold?')
eq(#S.load(hdef)['.h'], 3, 'the days kept come back from the store')

-- ---------------------------------------------------------------- a log: entries with their time
kept = {}
local ms = 1000
function now() return ms end
local gdef = {state = {}, rows = {{k = 'log', key = 'cups', show = 3},
                                   {k = 'log', key = 'cups', show = 8, today = true},
                                   {k = 'buttons', items = {{label = 'Coffee', ['do'] = {{log = 'cups', text = 'coffee'}}},
                                                            {label = 'Undo', ['do'] = {{unlog = 'cups'}}}}}}}
S.app(gdef)
s = app.init()
local function clock(d, h, m, at)
  app.update(s, {type = 'day', ok = true, now = at or ms, value = {year = 2026, month = 12, day = d, hour = h, min = m, sec = 0}}, fx)
end
tapdef(gdef, 'Coffee', s)                                   -- before the clock ever answered
eq(kept.cups, '?' .. ' coffee', 'kept at once, its time not yet known')
eq(s.cups_today .. '/' .. s.cups_total, '1/1', 'counted as today while it waits')
ms = 4000
clock(14, 9, 30)                                            -- the answer, 3 s after the tap
eq(kept.cups, '2026-12-14 09:29 coffee', 'stamped by the clock: when it was tapped')
ms = 4000 + 61 * 60 * 1000
tapdef(gdef, 'Coffee', s)                                   -- 61 minutes later: stamped at once
eq(kept.cups, '2026-12-14 09:29 coffee\n2026-12-14 10:31 coffee', 'stamped from the last answer')
change({log = 'cups', text = 'tea', at = '08:00'})          -- Jarvis: "I had tea at eight"
eq(kept.cups, '2026-12-14 08:00 tea\n2026-12-14 09:29 coffee\n2026-12-14 10:31 coffee', 'in time order')
said = change({unlog = 'cups', text = 'tea'})
eq(kept.cups, '2026-12-14 09:29 coffee\n2026-12-14 10:31 coffee', 'unlog: the newest of that text')
eq(said.cups, '2026-12-14 09:29 coffee\n2026-12-14 10:31 coffee', 'told back to Jarvis')
clock(15, 7, 0)                                             -- the next day
tapdef(gdef, 'Coffee', s)
eq(s.cups_today .. '/' .. s.cups_total, '1/3', 'today: only the new day\'s')
p = app.view(s)
eq(p.rows[1][1], '07:00  coffee', 'the newest first, today\'s by its time')
eq(p.rows[2][1], '12-14 10:31  coffee', 'an earlier day by its date')
eq(p.rows[3][1], '12-14 09:29  coffee', 'as many as it shows')
eq(p.rows[4][1], '07:00  coffee', 'today: only today\'s')
eq(p.rows[5].k, 'buttons', 'and nothing more')
tapdef(gdef, 'Undo', s)
eq(s.cups_total, 2, 'unlog: the newest')
for _ = 1, 60 do tapdef(gdef, 'Coffee', s) end
eq(#S.load(gdef)['.logs'].cups, S.LOG_MOST, 'only the newest LOG_MOST kept')
check(#kept.cups <= S.LOG_BYTES, 'within LOG_BYTES')
app.update(s, {type = 'command', name = 'change', args = {{reset = {'cups'}}}}, fx)
eq(kept.cups, '', 'reset empties it')

-- ---------------------------------------------------------------- a stopwatch: a timer that counts up
kept = {}
local wdef = {state = {elapsed = 0}, timers = {elapsed = {up = true}},
              rows = {{k = 'big', text = '{clock(elapsed)}'},
                      {k = 'buttons', items = {{label = 'Start', ['do'] = {{start = 'elapsed'}}},
                                               {label = 'Stop', ['do'] = {{pause = 'elapsed'}}}}}}}
S.app(wdef)
s = app.init()
tapdef(wdef, 'Start', s)
eq(s.elapsed_running, true, 'a stopwatch starts at 0')
app.update(s, {type = 'tick', now = 1000}, fx)
app.update(s, {type = 'tick', now = 3500}, fx)
eq(S.fmt('{clock(elapsed)}', s), '0:03', 'it counts up while it runs')
tapdef(wdef, 'Stop', s)
eq(s.elapsed_running, false, 'stopped')
eq(kept.elapsed, '2.5', 'kept where it stopped')

-- ---------------------------------------------------------------- how long ago: key_last, ago()
eq(S.eval('ago(5)', {}), '5 min', 'ago: minutes')
eq(S.eval('ago(150)', {}), '2 h', 'ago: hours')
eq(S.eval('ago(3000)', {}), '2 d', 'ago: days')
eq(S.eval('ago(0 - 1)', {}), '-', 'ago: none')
kept = {}
ms = 1000
S.app(gdef)
s = app.init()
eq(s.cups_last, -1, 'key_last: nothing logged')
tapdef(gdef, 'Coffee', s)
eq(s.cups_last, 0, 'key_last: waiting for the clock, from the tap')
clock(14, 23, 50)
ms = ms + 20 * 60 * 1000                                    -- across midnight: 00:10 the next day
app.update(s, {type = 'tick', now = ms}, fx)
eq(s.cups_last, 20, 'key_last: minutes since the newest, across a day')
eq(S.fmt('{ago(cups_last)}', s), '20 min', 'shown as how long ago')
check(app.tick(s) == nil, 'a log that shows no time since: no tick')
kept = {cups_last = '7'}
eq(S.load({state = {cups_last = 0}, rows = {{k = 'log', key = 'cups', show = 3}}}).cups_last, 7,
   "an older app's own cups_last wins over key_last")
kept = {}
local sdef = {state = {}, rows = {{k = 'big', text = '{ago(cups_last)}'}, {k = 'log', key = 'cups', show = 3}}}
S.app(sdef)
check(app.tick(app.init()) == 60000, 'an app that shows how long ago ticks each minute while open')
S.app(gdef)

-- ---------------------------------------------------------------- pages: a detail page and back
kept = {}
local pdef = {state = {n = 0}, rows = {{k = 'big', text = '{n}'},
                                       {k = 'buttons', items = {{label = 'More', ['do'] = {{go = 'more'}}},
                                                                {label = '+1', ['do'] = {{add = 'n'}}}}}},
              pages = {more = {title = 'More', rows = {{k = 'log', key = 'lg', show = 8},
                                                        {k = 'buttons', items = {{label = 'Back', ['do'] = {{go = 'back'}}},
                                                                                 {label = 'Note', ['do'] = {{log = 'lg', text = 'x'}}}}}}}}}
S.app(pdef)
s = app.init()
eq(s.lg_total, 0, 'a page\'s log is the app\'s too')
tapdef(pdef, 'More', s)
eq(s['.page'], 'more', 'go: the page opens')
p = app.view(s)
eq(p.rows[1][1], 'More', 'its own title')
tapdef(pdef.pages.more, 'Note', s)
eq(s.lg_total, 1, 'its controls work')
tapdef(pdef.pages.more, 'Back', s)
eq(s['.page'], nil, 'go back: the first page')
eq(app.view(s).rows[1][1], '0', 'the first page again')
eq(S.load(pdef)['.page'], nil, 'an app opens on its first page')
eq(#S.all_rows(pdef), 4, 'every page\'s rows')

-- ---------------------------------------------------------------- a screen and a picture
local tree, taps = S.page({title = 'Hi', rows = {{k = 'text', text = 'Hello {x}'}, {k = 'ring', fraction = 0.5, text = '50%'}}})
eq(tree.rows[2][1], 'Hello {x}', 'a screen has no state')
eq(tree.rows[3][1], 0.5, 'a screen ring')
check(next(taps) == nil, 'a screen has nothing to tap')
local pic = S.picture({picture = {{type = 'circle', x = 1, y = 2, r = 3, color = 5}}, bg = 9})
eq(pic.t[1].t.color, 9, 'a picture over its background')
eq(pic.t[2].t.r, 3, 'its shapes')

print('ok ' .. count)
