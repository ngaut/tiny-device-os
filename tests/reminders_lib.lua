-- reminders.lua's schedule in plain Lua, on a clock the test turns (tests/test_reminders.py):
-- lua_host tests/reminders_lib.lua <repo root>
local root = arg[1] or '.'
local f = assert(io.open(root .. '/badge_scripts/lib/reminders.lua', 'rb'))
local src = f:read('a')
f:close()

local clock, kept, timers, sent, lines, rung, online, idle
function now() return clock & 0xffffffff end
function print(s) lines[#lines + 1] = s end
store = {get = function(k) return kept[k] end, set = function(k, v)
  if v and #v > 4096 then error('store.set: over one value\'s size: ' .. #v) end
  kept[k] = v
  return true
end}
local rt = {
  after = function(ms, fn)
    assert(ms >= 1 and ms <= 0x3fffffff, 'a timer of ' .. ms)
    timers[#timers + 1] = {at = clock + ms, fn = fn}
    return timers[#timers]
  end,
  cancel = function(t) for i = #timers, 1, -1 do if timers[i] == t then table.remove(timers, i) end end end,
  send = function(name, d) sent[#sent + 1] = {name = name, d = d} return true end,
}
local function start()                           -- the shell's start (its store and the clock stay)
  timers = {}
  local R = assert(load(src, 'reminders.lua'))(nil, rt)
  R.start{online = function() return online end, idle = function() return idle end,
    ring = function(e) rung[#rung + 1] = {e = e, at = clock} end}
  return R
end
local function fresh(at)
  clock, kept, sent, lines, rung, online, idle = at or 100000, {}, {}, {}, {}, false, true
  return start()
end
local function pass(ms)                          -- time passes: the timers fire in order
  local till = clock + ms
  while true do
    local n
    for _, t in ipairs(timers) do if t.at <= till and (not n or t.at < n.at) then n = t end end
    if not n then break end
    clock = math.max(clock, n.at)
    rt.cancel(n)
    n.fn()
  end
  clock = till
end
local function e(id, ms, words, alarm) return {id = id, at = 5000 + id, ms = ms, words = words or 'Call Mum', time = '17:00', alarm = alarm} end
local count = 0
local function eq(got, want, what)
  count = count + 1
  if got ~= want then error(what .. ': ' .. tostring(got) .. ' ~= ' .. tostring(want), 2) end
end
local function told(name) local n, last = 0, nil for _, s in ipairs(sent) do if s.name == name then n, last = n + 1, s.d end end return n, last end

-- Jarvis out of reach: it rings on time, once, with its words
local R = fresh()
R.take{reminders = {e(1, 60000)}}
pass(59999)
eq(#rung, 0, 'not before it is due')
eq(lines[1], 'standby: link wanted', 'the relay is asked for ahead of it')
pass(1)
eq(#rung, 1, 'rings when due') eq(rung[1].e.words, 'Call Mum', 'with its words') eq(rung[1].e.time, '17:00', 'and its time')
pass(3600000)
eq(#rung, 1, 'once')
eq((told('rang')), 0, 'nothing is sent offline')
online = true
R.online()
local n, d = told('rang')
eq(n, 1, 'told once the link is up') eq(d[1].id, 1, 'which') eq(d[1].at, 5001, 'and which time')
R.take{reminders = {e(1, -3600000 + 1700000)}}
pass(60000)
eq(#rung, 1, 'the same time sent again (Jarvis had not heard yet) does not ring again')
R.take{reminders = {}, took = {'1@5001'}}
eq(kept.reminders, nil, 'what Jarvis took is forgotten')
R.online()
local _, none = told('rang')
eq(#none, 0, 'a connection with nothing rung says so')

-- Jarvis there: the badge leaves it to Jarvis, and rings only what it does not take
R = fresh()
online = true
R.take{reminders = {e(1, 60000), e(2, 90000)}}
pass(45000)
eq((told('due')), 1, 'the link is woken ahead')
pass(15500)
eq(#rung, 0, 'Jarvis has its time to say it')
R.take{reminders = {e(2, 29500)}}
pass(29500 + R.WAIT - 1)
eq(#rung, 0, 'the one Jarvis took never rings')
pass(1001)
eq(#rung, 1, 'one it did not take rings') eq(rung[1].e.id, 2, 'that one')
eq((told('rang')), 1, 'and Jarvis hears at once')

-- a turn in the way: it waits, and then Jarvis gets its time again
R = fresh()
online, idle = true, false
R.take{reminders = {e(1, 1000)}}
pass(120000)
eq(#rung, 0, 'not into a conversation')
idle = true
pass(10000)
eq(#rung, 0, 'Jarvis says it first when the turn ends')
pass(12000)
eq(#rung, 1, 'then the badge')
R = fresh()
idle = false
R.take{reminders = {e(1, 1000)}}
pass(1000 + R.BUSY + 1000)
eq(#rung, 1, 'and never waits for ever')

-- an alarm is the badge's: on time whether or not Jarvis is there, and a turn holds it only shortly
R = fresh()
online = true
R.take{reminders = {e(1, 60000, 'Wake up', true)}}
pass(60000)
eq(#rung, 1, 'an alarm rings with Jarvis there') eq(rung[1].e.alarm, true, 'as an alarm')
eq((told('due')), 0, 'it needs no link')
R = fresh()
idle = false
R.take{reminders = {e(1, 60000, 'Wake up', true)}}
pass(60000 + R.ALARM_BUSY + 1000)
eq(#rung, 1, 'an alarm during a turn')

-- a UI update keeps them; a reboot keeps only what rang (the badge has no clock)
R = fresh()
R.take{reminders = {e(1, 60000, '给妈妈打电话 | 晚上'), e(2, 1000)}}
pass(2000)
R = start()
eq(#rung, 1, 'the one that rang before the update does not ring again')
pass(58000)
eq(#rung, 2, 'the other rings after it') eq(rung[2].e.words, '给妈妈打电话 | 晚上', 'its words whole')
R = fresh()
R.take{reminders = {e(1, 60000), e(2, 1000)}}
pass(5000)
clock = 3000
R = start()
clock = 200000
R = start()
pass(100000)
eq(#rung, 1, 'times of an earlier boot never count again')
online = true
R.online()
eq(#select(2, told('rang')), 1, 'what rang is still told')

-- the clock wraps at 32 bits; far times; an overdue one rings at once, a stale one never
R = fresh(0xffffffff - 30000)
R.take{reminders = {e(1, 60000), e(2, 6 * 86400000)}}
pass(60000)
eq(#rung, 1, 'across the wrap')
pass(6 * 86400000)
eq(#rung, 2, 'days ahead')
R = fresh()
R.take{reminders = {e(1, -60000), e(2, -R.OLD - 1)}}
pass(10)
eq(#rung, 1, 'a minute late, it rings; half an hour, not')

-- the fullest list fits one store value, and words are cut between characters
R = fresh()
local many = {}
for i = 1, 40 do many[i] = {id = 1000 + i, at = 1797000000 + i, ms = 1000 * i, words = ('妈'):rep(60), time = '17:00'} end
R.take{reminders = many}
pass(R.MOST * 1000)
eq(#rung, R.MOST, 'at most MOST are kept')
eq(#rung[1].e.words % 3, 0, 'whole characters') eq(utf8.len(rung[1].e.words) ~= nil, true, 'valid text')
for r = 1, 3 do for i = 1, 40 do many[i].at = many[i].at + 100 end R.take{reminders = many} pass(60000) end
R.take{reminders = many}
eq(#kept.reminders <= 4096, true, 'the store holds it all')
-- what Jarvis (or anyone) sends wrong is left out, never an error
R = fresh()
R.take{reminders = {{id = 1}, {id = 'x', at = 1, ms = 1}, {id = 1, at = 1.5, ms = 1}, {id = 3, at = 3, ms = 1 << 40}}, took = {1, 'x'}}
pass(1000)
eq(#rung, 0, 'nothing rings of it')
io.write('ok ', count, '\n')
