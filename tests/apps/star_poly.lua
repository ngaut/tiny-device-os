-- jarvis-app 0000000000000000000000000000c0e5 Star
-- ux-expect: none
-- A tappable star drawn with ui.poly: a filled shape with smooth edges, in a group.
local ui = use 'ui'
local function star(cx, cy, r)
  local p = {}
  for i = 0, 9 do
    local a, rr = math.pi * i / 5 - math.pi / 2, i % 2 == 0 and r or r * 0.45
    p[#p + 1], p[#p + 2] = cx + rr * math.cos(a), cy + rr * math.sin(a)
  end
  return p
end
ui.app{
  init = {n = 0},
  view = function(s)
    return ui.page{ui.title('Stars ' .. s.n), ui.group{w = 200, h = 110, ui.poly{points = star(100, 55, 50), color = ui.colors.warn, id = 'star'}},
      ui.buttons{{'reset', 'Reset', main = true}}}
  end,
  update = function(s, e) if e.tap == 'star' then s.n = s.n + 1 elseif e.tap == 'reset' then s.n = 0 end end,
}
