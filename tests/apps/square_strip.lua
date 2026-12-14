-- jarvis-app 0000000000000000000000000000c0a1 Sky
-- ux-expect: ux-corner
-- A rounded field with a square ground strip across its bottom: the strip squares the field's round
-- bottom corners (seen on a Jarvis game, 摇摇躲星).
local ui = use 'ui'
ui.app{
  init = {n = 0},
  view = function(s)
    return ui.page{
      ui.group{w = 240, h = 148,
        ui.rect{x = 0, y = 0, w = 240, h = 148, color = '#10182d', radius = 18},
        ui.rect{x = 0, y = 126, w = 240, h = 22, color = '#1b2940'},
        ui.circle{x = 120, y = 60, r = 8, color = '#ffd84d', fill = true}},
      ui.buttons{{'go', 'Go ' .. s.n, main = true}},
    }
  end,
  update = function(s, e) if e.tap == 'go' then s.n = s.n + 1 end end,
}
