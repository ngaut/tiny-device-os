-- A frame of an animated app's group in Lua VM instructions, laid out the way the badge does it
-- (appkit: layout.place with the surface's memory) and the way the check does it (facts, no memory).
-- gfx is stubbed: the kernel's drawing is not counted. Run by tests/test_ui_cost.py with plain Lua:
-- lua_host tests/layout_cost.lua <repo root>. Prints "<case> badge N check M" for each case.
local ROOT = arg[1]
local loaded = {}
function use(n)
  if not loaded[n] then loaded[n] = assert(loadfile(ROOT .. '/badge_scripts/lib/' .. n .. '.lua'))(n, {}) end
  return loaded[n]
end
function now() return 0 end
gfx = setmetatable({}, {__index = function() return function() return 10 end end})
local ui, layout = use 'ui', use 'layout'

-- A shape builder marks the table it is given and returns it: nothing is copied.
local given = {x = 1, y = 2, r = 3}
assert(ui.circle(given) == given and given.k == 'circle', 'ui.circle returns the table it was given, marked')

local count = 0
local function cost(f)
  count = 0
  debug.sethook(function() count = count + 1 end, '', 1)
  f()
  debug.sethook()
  return count
end

-- 70 plain shapes (30 circles, 30 lines, 10 three-point polys) in a whole-screen group: all of them
-- moving with n, or all of them still but one more circle.
local function tree(n, moving)
  local shapes, m = {}, moving and n or 0
  for i = 1, 30 do
    local a = i * 0.7 + m * 0.05
    local x, y = 180 + math.cos(a) * (40 + i * 3), 180 + math.sin(a) * (40 + i * 3)
    shapes[#shapes + 1] = ui.circle{x = x, y = y, r = 4, color = '#4b9cff', fill = true}
    shapes[#shapes + 1] = ui.line{x1 = x - 6, y1 = y, x2 = x + 6, y2 = y, color = '#35d9d0', width = 1}
  end
  for i = 1, 10 do
    local x, y = 60 + i * 24, 180 + math.sin(m * 0.1 + i) * 100
    shapes[#shapes + 1] = ui.poly{points = {x, y - 8, x + 7, y + 6, x - 7, y + 6}, color = '#ffd447'}
  end
  if not moving then shapes[#shapes + 1] = ui.circle{x = 180 + math.cos(n * 0.05) * 20, y = 180, r = 5, color = '#ff4f6d', fill = true} end
  return ui.group{w = 360, h = 360, shapes}
end

-- Labels are what reuse is for: 12 of them, the same every frame, beside one moving circle.
local function labels(n)
  local shapes = {}
  for i = 1, 12 do shapes[#shapes + 1] = ui.label{x = 40, y = 20 + i * 24, text = 'Line number ' .. i, size = 16, w = 280} end
  shapes[#shapes + 1] = ui.circle{x = 180 + math.cos(n * 0.05) * 20, y = 340, r = 5, color = '#ff4f6d', fill = true}
  return ui.group{w = 360, h = 360, shapes}
end

local function nodes_of(out)
  local rows = {}
  for i, n in ipairs(out.nodes) do
    local p = {}
    for j = 1, #n do p[j] = type(n[j]) == 'table' and table.concat(n[j], ',') or tostring(n[j]) end
    rows[i] = table.concat(p, '|')
  end
  return table.concat(rows, '\n')
end

for _, case in ipairs{{'moving', function(n) return tree(n, true) end}, {'still', function(n) return tree(n, false) end},
                      {'labels', labels}} do
  local name, make = case[1], case[2]
  local mem, badge, check = {}, 0, 0
  for n = 1, 6 do
    local t1, t2, a, b = make(n), make(n), nil, nil
    local with = cost(function() a = layout.place(t1, 360, {}, nil, mem) end)
    local without = cost(function() b = layout.place(t2, 360, {}, {}) end)
    -- The same frame either way: reuse never changes what is drawn or what takes a press.
    assert(nodes_of(a) == nodes_of(b), name .. ': the badge and the check laid frame ' .. n .. ' out differently')
    assert(#a.targets == #b.targets, name .. ': targets differ')
    if n > 1 then badge, check = math.max(badge, with), math.max(check, without) end   -- (frame 1 has nothing to reuse)
  end
  print(('%s badge %d check %d'):format(name, badge, check))
end
