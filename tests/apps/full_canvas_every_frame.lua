-- jarvis-app 0000000000000000000000000000c0e1 Bouncing ball
-- ux-expect: ux-slow
-- A 360 px canvas redrawn every frame: few instructions, but the badge repaints 130,000 pixels a frame
-- and ran such a game at 12 frames a second.
local ui = use 'ui'
ui.app{
  full = true,
  init = {x = 180, y = 180, dx = 3, dy = 2, frame = 0},
  view = function(s)
    return ui.canvas{w = 360, h = 360, rev = s.frame, draw = function(w, h)
      gfx.clear(ui.colors.bg)
      gfx.circle(s.x, s.y, 12, ui.colors.accent, true)
    end}
  end,
  update = function(s, e)
    if e.type == 'frame' then
      s.x, s.y, s.frame = s.x + s.dx, s.y + s.dy, s.frame + 1
      if s.x < 80 or s.x > 280 then s.dx = -s.dx end
      if s.y < 80 or s.y > 280 then s.dy = -s.dy end
    end
  end,
  tick = function() return 'frame' end,
}
