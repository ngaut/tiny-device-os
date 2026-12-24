-- reminders: the wearer's reminders and alarms, kept and rung by the badge itself. Jarvis (standing.py)
-- decides what is due and when, and sends the next ones whenever they change; the badge keeps them, so
-- one comes on time while Jarvis is out of reach (the Mac asleep, no network, the link at rest).
--   A reminder: LEAD before it is due the badge wakes its link, so Jarvis can say it (and it then leaves
--   the list Jarvis sends); one Jarvis has not taken WAIT after it was due, or at once offline, the badge
--   rings with its words. An alarm is the badge's alone: it rings when due, whatever Jarvis does.
-- What it rang it tells Jarvis (send 'rang') until Jarvis says it took that, so nothing comes twice.
-- The badge has no clock of its own: a time is milliseconds from now, on now()'s wrapping 32 bits.
--   R.start{online = fn, idle = fn, ring = fn(e)}   the shell: is Jarvis there, is no turn going on, ring e
--   R.take(d)       Jarvis's message: {reminders = {{id, at, ms, words, time, alarm}}, took = {'id@at'}}
--   R.online()      the link came up: tell what rang (nothing, too: Jarvis waits to hear it), look again
local _, rt = ...
local R = {LEAD = 15000, WAIT = 20000, BUSY = 600000, ALARM_BUSY = 30000, OLD = 1800000,
  MOST = 16, RANG = 32, WORDS = 120}           -- (all of it fits one store value: 4096 bytes)
local LONGEST = 0x3fffffff                       -- (a timer's most; the next look then goes on)
local list, rang, timer, host = {}, {}, nil, nil

local function left(e)
  local d = (e.due - now()) & 0xffffffff
  return d >= 0x80000000 and d - 0x100000000 or d
end
local function key(e) return e.id .. '@' .. e.at end
-- One line of at most `most` bytes, never cut inside a character.
local function plain(s, most)
  if type(s) ~= 'string' then return '' end
  s = s:gsub('%c', ' ')
  if #s <= most then return s end
  while most > 0 and (s:byte(most + 1) & 0xC0) == 0x80 do most = most - 1 end
  return s:sub(1, most)
end

-- Kept in the shell's store, a line each, so a UI update loses none. The times count from this boot:
-- after a reboot (now() is behind the time it was saved) only what rang is still good, and Jarvis sends
-- the rest again when the link is up.
local function save()
  local out = {('t %d'):format(now())}
  for _, e in ipairs(rang) do out[#out + 1] = ('r %d %d'):format(e.id, e.at) end
  for _, e in ipairs(list) do
    out[#out + 1] = ('e %d %d %d %d %s|%s'):format(e.id, e.at, e.due, e.alarm and 1 or 0, e.time, e.words)
  end
  store.set('reminders', #out > 1 and table.concat(out, '\n') or nil)
end
local function load_kept()
  local since, lost
  for line in (store.get('reminders') or ''):gmatch('[^\n]+') do
    local t = line:match('^t (%d+)$')
    local rid, rat = line:match('^r (%d+) (%d+)$')
    local id, at, due, alarm, time, words = line:match('^e (%d+) (%d+) (%d+) ([01]) ([^|]*)|(.*)$')
    if t then since = math.tointeger(tonumber(t))
    elseif rid then rang[#rang + 1] = {id = math.tointeger(tonumber(rid)), at = math.tointeger(tonumber(rat))}
    elseif id and since and now() >= since then
      local e = {id = math.tointeger(tonumber(id)), at = math.tointeger(tonumber(at)),
                 due = math.tointeger(tonumber(due)), alarm = alarm == '1', time = time, words = words}
      if left(e) > -R.OLD then list[#list + 1] = e else lost = true end
    elseif id then lost = true end
  end
  if lost then save() end                        -- (times of an earlier boot must not count again)
end

local function tell(all)
  if (all or #rang > 0) and host.online() then
    local out = {}
    for i, e in ipairs(rang) do out[i] = {id = e.id, at = e.at} end
    rt.send('rang', out)
  end
end

-- How long Jarvis has had to say a due one: from when no turn was in its way.
local function since_free(e)
  e.free = e.free or now()
  return (now() - e.free) & 0xffffffff
end

local step
function step()
  if timer then rt.cancel(timer) timer = nil end
  local due, wait = {}, nil
  for i = #list, 1, -1 do
    local e = list[i]
    local ms, again = left(e), nil
    if ms > R.LEAD then again = e.alarm and ms or ms - R.LEAD
    elseif ms > 0 then
      if not e.alarm and not e.asked then        -- (the Mac's USB relay reads this line: usb_bridge.RestGate)
        e.asked = true
        print('standby: link wanted')
        if host.online() then rt.send('due', {id = e.id}) end
      end
      again = ms
    elseif not host.idle() and ms > -(e.alarm and R.ALARM_BUSY or R.BUSY) then e.free, again = nil, 1000
    elseif not e.alarm and host.online() and since_free(e) < R.WAIT then again = 1000
    else
      table.remove(list, i)
      table.insert(due, 1, e)
    end
    if again and (not wait or again < wait) then wait = again end
  end
  if wait then timer = rt.after(math.max(1, math.min(wait, LONGEST)), function() timer = nil step() end) end
  if #due == 0 then return end
  for _, e in ipairs(due) do
    rang[#rang + 1] = {id = e.id, at = e.at}
    if #rang > R.RANG then table.remove(rang, 1) end
  end
  save()
  for _, e in ipairs(due) do
    print(('reminder: #%d rings on the badge (%s)'):format(e.id, e.alarm and 'an alarm' or 'Jarvis did not say it'))
    host.ring(e)
  end
  tell()
end

function R.take(d)
  if type(d.took) == 'table' then
    local took = {}
    for _, k in ipairs(d.took) do took[k] = true end
    for i = #rang, 1, -1 do if took[key(rang[i])] then table.remove(rang, i) end end
  end
  if type(d.reminders) == 'table' then
    local known, asked = {}, {}
    for _, e in ipairs(rang) do known[key(e)] = true end
    for _, e in ipairs(list) do asked[key(e)] = e.asked end
    list = {}
    for _, e in ipairs(d.reminders) do
      local id, at = math.tointeger(e.id), math.tointeger(e.at)
      local ms = math.tointeger(e.ms)
      if id and at and ms and ms < 0x7fffffff and ms > -R.OLD and #list < R.MOST and not known[id .. '@' .. at] then
        list[#list + 1] = {id = id, at = at, due = (now() + ms) & 0xffffffff, alarm = e.alarm == true,
          words = plain(e.words, R.WORDS), time = plain(e.time, 8):gsub('|', ''), asked = asked[id .. '@' .. at]}
      end
    end
  end
  save()
  step()
end
function R.online() tell(true) step() end
function R.start(h) host = h load_kept() step() end
return R
