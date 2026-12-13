-- jarvis-app 0000000000000000000000000000ab14 Breathe
-- ux-expect: ux-layout
-- A circle that grows with the clock past its group after the first second: the check lets time pass
-- before judging, so it sees the circle at its full size over the title (seen on the badge, 2026-12-13).
local ui = use 'ui'
ui.app{
  init = function() return {t0 = now(), r = 20} end,
  view = function(s)
    return ui.page{
      ui.title 'Breathe',
      ui.group{w = 240, h = 100, ui.circle{x = 120, y = 50, r = s.r, fill = true}},
      ui.buttons{{'stop', 'Stop', main = true}},
    }
  end,
  update = function(s, e)
    if e.type == 'tick' then s.r = 20 + math.min(60, (e.now - s.t0) // 100) end
  end,
  tick = function() return 250 end,
}
