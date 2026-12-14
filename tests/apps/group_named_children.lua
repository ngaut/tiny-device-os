-- jarvis-app 0000000000000000000000000000c0e7 Dodge stars
-- ux-expect: ux-error
-- A game whose field passes its shapes as shapes = list: ignored, the field drew nothing (the writer
-- made this, 2026-12-14) and passed the check. Now the builder says where they go.
local ui = use 'ui'
ui.app{
  init = {x = 120},
  view = function(s)
    local shapes = {ui.rect{x = 0, y = 0, w = 240, h = 120, color = 0x10182d, radius = 18},
      ui.circle{x = s.x, y = 90, r = 10, color = ui.colors.accent, fill = true}}
    return ui.page{ui.group{w = 240, h = 120, id = 'field', shapes = shapes}, ui.buttons{{'go', 'Start', main = true}}}
  end,
  update = function(s, e) if e.tap == 'go' or e.tap == 'field' then s.x = (s.x + 40) % 200 + 20 end end,
}
