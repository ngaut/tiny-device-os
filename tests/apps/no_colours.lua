-- jarvis-app 0000000000000000000000000c0105e5 Empty rainbow
-- ux-expect: ux-error
-- A label given an empty list of colours: an error that shows the form, never a label that vanishes.
local ui = use 'ui'

ui.app{
  full = true,
  init = function() return {colors = {}} end,
  view = function(s)
    return ui.group{w = 360, h = 360, ui.label{x = 180, y = 150, text = 'TiDB', size = 60, align = 'center', color = s.colors}}
  end,
  update = function() end,
}
