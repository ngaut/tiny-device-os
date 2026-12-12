-- Preview swatch
local ui = use 'ui'
ui.app{full = true, view = function()
  return ui.group{w = 360, h = 360, ui.rect{x = 0, y = 0, w = 360, h = 360, color = 0x00ff00},
                  ui.rect{x = 180, y = 0, w = 180, h = 360, color = 0x0000ff}}
end}
