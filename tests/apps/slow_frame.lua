-- jarvis-app 000000000000000000000000000510f4 Snowfall
-- ux-expect: ux-slow
-- 500 shapes moving every frame: more than a frame's instructions. The refusal says how many shapes
-- the frame drew, which is what the writer can change.
local ui = use 'ui'
ui.app{
  full = true,
  init = function() return {n = 0} end,
  view = function(s)
    local n, shapes = s.n, {}
    for i = 1, 500 do
      local x, y = 40 + (i * 37) % 280, 40 + (i * 53 + n * 3) % 280
      shapes[#shapes + 1] = ui.circle{x = x, y = y, r = 2, color = '#ffffff', fill = true}
    end
    return ui.group{w = 360, h = 360, shapes}
  end,
  update = function(s, e) if e.type == 'frame' then s.n = s.n + 1 end end,
  tick = function() return 'frame' end,
}
