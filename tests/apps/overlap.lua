-- jarvis-app 0000000000000000000000000000ab0e Dial
-- ux-expect: ux-layout
-- A custom dial whose two tappable halves overlap: a tap could land on either.
local ui = use 'ui'
ui.app{
  init = {v = 5},
  view = function(s)
    return ui.page{
      ui.title 'Volume',
      ui.group{w = 200, h = 120,
        ui.arc{x = 100, y = 70, r = 50, from = 0, to = s.v * 36, width = 10},
        ui.label{x = 100, y = 58, text = tostring(s.v), size = 24, align = 'center'},
        ui.rect{x = 0, y = 0, w = 120, h = 120, color = 0x1d3047, id = 'down'},
        ui.rect{x = 80, y = 0, w = 120, h = 120, color = 0x1d3047, id = 'up'},
      },
    }
  end,
  update = function(s, e)
    if e.tap == 'down' then s.v = math.max(0, s.v - 1) elseif e.tap == 'up' then s.v = math.min(10, s.v + 1) end
  end,
}
