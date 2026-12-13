-- jarvis-app 0000000000000000000000000000ab16 Level
-- ux-expect: none
-- A bubble level: its Center button changes what it shows only when the badge has moved. The check
-- sways the badge, so Center is alive on the Mac (no sensor) as on the badge (sensor noise).
local ui = use 'ui'
local motion = use 'motion'
ui.app{
  init = {tilt = 0, tip = 0},
  view = function(s)
    return ui.page{
      ui.title 'Level',
      ui.stat('Tilt', ('%d°'):format(s.tilt)),
      ui.stat('Tip', ('%d°'):format(s.tip)),
      ui.buttons{{'center', 'Center', main = true}},
    }
  end,
  update = function(s, e)
    if e.type == 'frame' or e.tap == 'center' then
      if e.tap == 'center' then motion.center() end
      local p = motion.pose()
      if p then s.tilt, s.tip = math.floor(p.tilt + 0.5), math.floor(p.tip + 0.5) end
    end
  end,
  tick = function() return 'frame' end,
}
