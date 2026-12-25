-- jarvis-app 0000000000000000000000000005a4ed Three dots
-- ux-expect: ux-layout
-- One table moved and given to ui.circle three times: a shape is the table it is given, so this is
-- one dot drawn three times in the last place. The check says each shape needs its own table.
local ui = use 'ui'
ui.app{
  init = {},
  view = function()
    local dot, shapes = {x = 0, y = 40, r = 10, color = ui.colors.accent, fill = true}, {}
    for i = 1, 3 do
      dot.x = 40 + i * 40
      shapes[#shapes + 1] = ui.circle(dot)
    end
    return ui.page{ui.title 'Three dots', ui.group{w = 240, h = 80, shapes}}
  end,
}
