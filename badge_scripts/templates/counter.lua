-- Counter: one to four named counts, kept on the badge (a template: Jarvis fills P)
local ui = use 'ui'
local P = {} -- PARAMS: title, counters = {name, ...}, goal (optional), language
local L = P.language == 'zh' and {of = '目标 '} or {of = 'of '}

local function load()
  local counts, i = {}, 1
  for v in (store.get('counts') or ''):gmatch('[^,]+') do counts[i] = tonumber(v) or 0 i = i + 1 end
  for n = 1, #P.counters do counts[n] = counts[n] or 0 end
  return counts
end

ui.app{
  init = function() return {pick = 1, counts = load()} end,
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
    if e.tap == 'up' then
      s.counts[s.pick] = s.counts[s.pick] + 1
      fx.sound(P.goal and s.counts[s.pick] == P.goal and 'win' or 'tick')
    elseif e.tap == 'down' then
      s.counts[s.pick] = math.max(0, s.counts[s.pick] - 1)
    elseif type(e.tap) == 'number' and P.counters[e.tap] then
      s.pick = e.tap
      return
    else
      return
    end
    local out = {}
    for i = 1, #P.counters do out[i] = tostring(s.counts[i]) end
    store.set('counts', table.concat(out, ','))
  end,
}
