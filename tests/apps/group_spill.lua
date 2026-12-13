-- jarvis-app 0000000000000000000000000000ab10 Roll
-- ux-expect: ux-layout
-- A game field squeezed into a 34 px row group while its ball is drawn for a 240 square: the ball
-- lands on the rows around the group (seen on the badge, 2026-12-13).
local ui = use 'ui'
ui.app{
  init = {x = 120, y = 120},
  view = function(s)
    return ui.page{
      ui.title 'Roll',
      ui.group{w = 240, h = 34, ui.circle{x = s.x, y = s.y, r = 12, fill = true}},
      ui.buttons{{id = 'go', label = 'Start', main = true}},
    }
  end,
  update = function(s, e) end,
}
