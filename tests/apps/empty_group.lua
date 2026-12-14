-- jarvis-app 0000000000000000000000000000c0e8 Paint
-- ux-expect: ux-empty
-- A drawing area that never draws: a blank square on the screen until something is added to it.
local ui = use 'ui'
ui.app{
  init = {dots = {}},
  view = function(s)
    return ui.page{ui.title('Paint'), ui.group{w = 200, h = 120, id = 'pad'}, ui.buttons{{'clear', 'Clear', main = true}}}
  end,
  update = function(s, e) if e.tap == 'pad' then s.dots[#s.dots + 1] = {e.lx, e.ly} elseif e.tap == 'clear' then s.dots = {} end end,
}
