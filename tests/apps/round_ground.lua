-- jarvis-app 0000000000000000000000000000c0a2 Sky
-- ux-expect: none
-- The same field with its ground kept round: a rounded ground rect, its top hidden by a strip of the
-- field's own colour (which shows no corner: the check looks at what lies under it).
local ui = use 'ui'
ui.app{
  init = {n = 0},
  view = function(s)
    return ui.page{
      ui.group{w = 240, h = 148,
        ui.rect{x = 0, y = 0, w = 240, h = 148, color = '#10182d', radius = 18},
        ui.rect{x = 0, y = 104, w = 240, h = 44, color = '#1b2940', radius = 18},
        ui.rect{x = 0, y = 104, w = 240, h = 22, color = '#10182d'},
        ui.circle{x = 120, y = 60, r = 8, color = '#ffd84d', fill = true}},
      ui.buttons{{'go', 'Go ' .. s.n, main = true}},
    }
  end,
  update = function(s, e) if e.tap == 'go' then s.n = s.n + 1 end end,
}
