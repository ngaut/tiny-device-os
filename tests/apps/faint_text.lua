-- jarvis-app 000000000000000000000000000fa147 Greeting
-- ux-expect: ux-contrast
-- A word written in the theme's rose, a background tint, on the dark screen: nobody can read it.
local ui = use 'ui'

ui.app{
  full = true,
  init = function() return {} end,
  view = function()
    return ui.group{
      w = 360, h = 360,
      ui.label{x = 180, y = 104, text = 'Hello', size = 76, align = 'center', color = ui.colors.accent},
      ui.label{x = 180, y = 190, text = 'there', size = 76, align = 'center', color = ui.colors.rose},
      -- (bright on a panel of its own, and dark on a light one, are fine)
      ui.rect{x = 110, y = 280, w = 140, h = 36, color = '#f4fbff', radius = 12},
      ui.label{x = 180, y = 288, text = 'ok', size = 20, align = 'center', color = '#09111e'},
    }
  end,
  update = function() end,
}
