-- jarvis-app 000000000000000000000000000b5f4a Star swarm
-- ux-expect: none
-- An animation of 80 plain shapes, all moving every frame: its view and layout take about 21,000
-- instructions, which fits a frame. (The check once added its own judging to that, and the badge's
-- layout compared and remembered every shape: such an app was refused, or cut off on the badge.)
local ui = use 'ui'
ui.app{
  full = true,
  init = function() return {n = 0} end,
  view = function(s)
    local n, shapes = s.n, {}
    for i = 1, 35 do
      local a = i * 0.7 + n * 0.05
      local x, y = 180 + math.cos(a) * (40 + i * 3), 180 + math.sin(a) * (40 + i * 3)
      shapes[#shapes + 1] = ui.circle{x = x, y = y, r = 4, color = '#4b9cff', fill = true}
      shapes[#shapes + 1] = ui.line{x1 = x - 6, y1 = y, x2 = x + 6, y2 = y, color = '#35d9d0', width = 1}
    end
    for i = 1, 10 do
      local x, y = 60 + i * 24, 180 + math.sin(n * 0.1 + i) * 100
      shapes[#shapes + 1] = ui.poly{points = {x, y - 8, x + 7, y + 6, x - 7, y + 6}, color = '#ffd447'}
    end
    return ui.group{w = 360, h = 360, shapes}
  end,
  update = function(s, e) if e.type == 'frame' then s.n = s.n + 1 end end,
  tick = function() return 'frame' end,
}
