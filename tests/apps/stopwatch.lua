-- jarvis-app e9a3ae25beabe8f600355c367794e191 Stopwatch
-- ux-expect: none
-- A stopwatch: ticks ten times a second while it runs; only the digits change on screen.
local ui = use 'ui'

local function clock_text(ms)
  local t = ms // 100
  return ('%02d:%02d.%d'):format(t // 600, t // 10 % 60, t % 10)
end

ui.app{
  init = function() return {elapsed = 0, running = false, since = 0, now = 0} end,

  view = function(s)
    local shown = s.elapsed + (s.running and s.now - s.since or 0)
    return ui.page{
      ui.title 'Stopwatch',
      ui.big(clock_text(shown)),
      ui.note(s.running and 'Running' or (s.elapsed > 0 and 'Paused' or 'Ready')),
      ui.buttons{
        {'toggle', s.running and 'Pause' or 'Start', main = true},
        {'reset', 'Reset'},
      },
    }
  end,

  update = function(s, e, fx)
    if e.type == 'tick' then
      s.now = e.now
    elseif e.tap == 'toggle' then
      if s.running then s.elapsed = s.elapsed + e.now - s.since end
      s.running, s.since, s.now = not s.running, e.now, e.now
      fx.sound(s.running and 'ok' or 'tick')
    elseif e.tap == 'reset' then
      s.elapsed, s.running, s.now, s.since = 0, false, e.now, e.now
      fx.sound('chime')
    end
  end,

  tick = function(s) return s.running and 100 or nil end,
}
