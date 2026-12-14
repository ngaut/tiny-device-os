-- jarvis-app 0000000000000000000000000000c0e6 Radar
-- ux-expect: ux-error
-- A canvas whose draw reads a field that is not there once the sweep starts: the check never ran
-- draw functions, so this passed and failed on the badge as it started.
local ui = use 'ui'
ui.app{
  init = {angle = 0, blips = {}},
  view = function(s)
    return ui.page{
      ui.title('Radar'),
      ui.canvas{h = 140, rev = s.angle, draw = function(w, h)
        gfx.rect(0, 0, w, h, ui.colors.surface, 12)
        for _, b in ipairs(s.blips) do gfx.circle(b.x, b.y, 4, ui.colors.accent, true) end
        if s.angle > 0 then gfx.line(w // 2, h // 2, w // 2 + s.sweep.dx, h // 2, ui.colors.accent, 2) end
      end},
      ui.buttons{{'scan', 'Scan', main = true}},
    }
  end,
  update = function(s, e) if e.tap == 'scan' then s.angle = s.angle + 30 end end,
}
