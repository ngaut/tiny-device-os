-- jarvis-app 00000000000000000000000000c4a27 Steps
-- ux-expect: none
-- A week of steps as a bar chart, a dial drawn from shapes, and a canvas sparkline.
local ui = use 'ui'
local DAYS = {'M', 'T', 'W', 'T', 'F', 'S', 'S'}
ui.app{
  init = {steps = {4200, 6100, 3900, 8000, 7200, 9100, 5000}, day = 7},
  view = function(s)
    local today = s.steps[s.day]
    return ui.page{
      ui.title 'Steps',
      ui.row{
        ui.group{w = 80, h = 80,
          ui.arc{x = 40, y = 40, r = 34, from = 0, to = 360, color = ui.colors.surface, width = 8},
          ui.arc{x = 40, y = 40, r = 34, from = 0, to = math.floor(360 * math.min(1, today / 10000)), width = 8},
          ui.label{x = 40, y = 30, text = tostring(today // 100 / 10) .. 'k', size = 20, align = 'center'},
        },
        ui.canvas{w = 90, h = 80, rev = s.day, draw = function(w, h)
          for i = 1, 6 do
            local a, b = s.steps[i], s.steps[i + 1]
            gfx.line((i - 1) * 14, h - a // 120, i * 14, h - b // 120, ui.colors.accent, 2)
          end
        end},
      },
      ui.chart{values = s.steps, labels = DAYS, max = 10000},
      ui.buttons{{'prev', '‹'}, {'next', '›'}},
    }
  end,
  update = function(s, e)
    if e.tap == 'prev' then s.day = (s.day - 2) % 7 + 1 elseif e.tap == 'next' then s.day = s.day % 7 + 1 end
  end,
}
