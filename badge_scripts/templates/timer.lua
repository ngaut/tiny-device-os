-- Timer: presets of minutes, start, pause and reset (a template: Jarvis fills P)
local ui = use 'ui'
local P = {} -- PARAMS: title, presets = {minutes, ...}, language
local L = P.language == 'zh' and {min = ' 分钟', start = '开始', pause = '暂停', reset = '重置', done = '时间到',
  running = '计时中', paused = '已暂停'}
  or {min = ' min', start = 'Start', pause = 'Pause', reset = 'Reset', done = 'Done', running = 'Running', paused = 'Paused'}

local function ms(i) return P.presets[i] * 60000 end

ui.app{
  init = function() return {pick = 1, total = ms(1), left = ms(1), running = false, last = 0} end,
  view = function(s)
    local segs = {}
    for i, m in ipairs(P.presets) do segs[i] = {i, m .. L.min} end
    local left = math.ceil(s.left / 1000)
    return ui.page{
      ui.title(P.title),
      #P.presets > 1 and ui.segments(segs, s.pick) or false,
      ui.ring(s.total > 0 and s.left / s.total or 0, ('%d:%02d'):format(left // 60, left % 60),
              {note = s.left == 0 and L.done or (s.running and L.running or L.paused)}),
      ui.buttons{{'go', s.running and L.pause or L.start, main = true, disabled = s.left == 0},
                 {'reset', L.reset, disabled = s.left == s.total and not s.running}},
    }
  end,
  update = function(s, e, fx)
    if e.type == 'tick' then
      s.left = math.max(0, s.left - (e.now - s.last))
      s.last = e.now
      if s.left == 0 then s.running = false fx.sound('alarm') end
    elseif e.tap == 'go' then
      s.running, s.last = not s.running, e.now
    elseif e.tap == 'reset' then
      s.left, s.running = s.total, false
    elseif type(e.tap) == 'number' and P.presets[e.tap] then
      s.pick, s.total, s.left, s.running = e.tap, ms(e.tap), ms(e.tap), false
    end
  end,
  tick = function(s) return s.running and 250 or nil end,
}
