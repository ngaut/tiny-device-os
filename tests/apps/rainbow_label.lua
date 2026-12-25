-- jarvis-app 0000000000000000000000000a1b0e17 Rainbow
-- ux-expect: none
-- One label as large as its width allows, centred on the screen (y is its top), a colour a letter.
local ui = use 'ui'

local SIZE = 130

ui.app{
  full = true,
  init = function() return {} end,
  view = function()
    return ui.group{
      w = 360, h = 360,
      ui.label{
        x = 180, y = 180 - SIZE // 2, w = 320, text = 'TiDB', size = SIZE, align = 'center',
        color = {'#00e5ff', '#ff3d71', '#ffe600', '#7c4dff'},
      },
    }
  end,
  update = function() end,
}
