-- jarvis-app 00000000000000000000000000b161ab Logo
-- ux-expect: ux-cut
-- A four-letter logo at a size wider than its label: the refusal names the size that fits, not
-- "shorten it" (told to shorten "TiDB", the writer tried twice more before it shrank the letters).
local ui = use 'ui'

ui.app{
  full = true,
  init = function() return {} end,
  view = function()
    return ui.group{
      w = 360, h = 360,
      ui.label{x = 180, y = 105, w = 320, text = 'TiDB', size = 150, align = 'center', color = '#00e5ff'},
    }
  end,
  update = function() end,
}
