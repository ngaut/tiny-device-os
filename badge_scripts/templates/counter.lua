-- Counter: one to four named counts, kept on the badge (a template: Jarvis fills P)
local ui = use 'ui'
local P = {} -- PARAMS: title, counters = {name, ...}, goal (optional), daily (optional), language
local L = P.language == 'zh' and {of = '目标 '} or {of = 'of '}

local function load()
  local counts, i = {}, 1
  for v in (store.get('counts') or ''):gmatch('[^,]+') do counts[i] = tonumber(v) or 0 i = i + 1 end
  for n = 1, #P.counters do counts[n] = counts[n] or 0 end
  return counts
end

local function save(s)
  local out = {}
  for i = 1, #P.counters do out[i] = tostring(s.counts[i]) end
  store.set('counts', table.concat(out, ','))
end

-- daily: the counts are for today. Each change asks the clock; a new day zeroes the counts first and
-- keeps only the changes made since the question (an app left open overnight starts the day at 0).
local function ask_day(fx) if P.daily then fx.clock('day') end end

ui.app{
  init = function() return {pick = 1, counts = load(), since = {}} end,
  view = function(s)
    local segs = {}
    for i, name in ipairs(P.counters) do segs[i] = {i, name} end
    local n = s.counts[s.pick]
    return ui.page{
      ui.title(#P.counters > 1 and P.title or P.counters[1]),
      #P.counters > 1 and ui.segments(segs, s.pick) or false,
      P.goal and ui.ring(math.min(1, n / P.goal), tostring(n), {note = L.of .. P.goal}) or ui.big(tostring(n)),
      ui.buttons{{'down', '−1', disabled = n == 0}, {'up', '+1', main = true}},
    }
  end,
  update = function(s, e, fx)
    if e.type == 'start' then
      ask_day(fx)
      return
    elseif e.type == 'day' then
      if not e.ok then return end
      local today = ('%04d-%02d-%02d'):format(e.value.year, e.value.month, e.value.day)
      if store.get('day') ~= today then
        for i = 1, #P.counters do s.counts[i] = math.max(0, s.since[i] or 0) end
        store.set('day', today)
        save(s)
      end
      s.since = {}
      return
    end
    local delta = e.tap == 'up' and 1 or e.tap == 'down' and (s.counts[s.pick] > 0 and -1 or 0) or nil
    if delta then
      s.counts[s.pick] = s.counts[s.pick] + delta
      s.since[s.pick] = (s.since[s.pick] or 0) + delta
      if delta > 0 then fx.sound(P.goal and s.counts[s.pick] == P.goal and 'win' or 'tick') end
      save(s)
      ask_day(fx)
    elseif type(e.tap) == 'number' and P.counters[e.tap] then
      s.pick = e.tap
    end
  end,
}
