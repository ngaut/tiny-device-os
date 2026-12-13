-- appkit's drags against a stubbed runtime: every drag an app is given ends. Run by
-- tests/test_appkit_drag.py with plain Lua: lua_host tests/appkit_drag.lua <repo root>
local root = arg[1] or '.'
local function read(path)
  local f = assert(io.open(root .. '/' .. path, 'rb'))
  local s = f:read('a')
  f:close()
  return s
end

local clock, finger_down, handlers, every = 0, false, {}, nil
function now() return clock end
local field = {0, 0, 240, 132, 'field', drag = true, ox = 0, oy = 0}
local libs = {
  theme = {colors = {bg = 0}},
  layout = {
    place = function() return {targets = {field}, nodes = {}} end,
    hit = function(ts, x, y)
      for _, t in ipairs(ts) do if x >= t[1] and y >= t[2] and x < t[1] + t[3] and y < t[2] + t[4] then return t end end
    end,
  },
  sfx = {play = function() end},
}
function use(name) return assert(libs[name], name) end
gfx = {canvas = function() end, scene = function() end}
local rt = {
  trial = false,
  on = function(name, f) handlers[name] = f end,
  every = function(ms, f) every = f return 1 end,
  cancel = function() end, targets = function() end,
  touch = function() return finger_down, 0, 0 end,
}
local appkit = assert(load(read('badge_scripts/lib/appkit.lua'), 'appkit.lua'))('appkit', rt)

local phases = {}
appkit.app{
  init = {},
  view = function() return {} end,
  update = function(s, e) if e.type == 'drag' then phases[#phases + 1] = e.phase end end,
  tick = function() return 100 end,
}
local count = 0
local function check(ok, what)
  count = count + 1
  if not ok then error(what .. ': ' .. table.concat(phases, ' '), 2) end
end
local function seen(...) local want = table.concat({...}, ' ') return table.concat(phases, ' ') == want end

-- An ordinary drag: down, move, up.
finger_down = true handlers.finger('down', 50, 50) handlers.finger('move', 60, 50)
finger_down = false handlers.finger('up', 60, 50)
check(seen('down', 'move', 'up'), 'an ordinary drag')

-- The release lost on its way (the finger is up, no 'up' came): cancelled 300 ms after, by the ticks.
phases = {}
finger_down = true handlers.finger('down', 50, 50)
finger_down = false
for _ = 1, 3 do clock = clock + 100 every() end
check(seen('down'), 'not before 300 ms')
for _ = 1, 2 do clock = clock + 100 every() end
check(seen('down', 'cancel'), 'cancelled once the finger has been up 300 ms')
for _ = 1, 5 do clock = clock + 100 every() end
check(seen('down', 'cancel'), 'and only once')

-- A finger held still is no lost release.
phases = {}
finger_down = true handlers.finger('down', 50, 50)
for _ = 1, 10 do clock = clock + 100 every() end
check(seen('down'), 'a held finger keeps its drag')
finger_down = false handlers.finger('up', 50, 50)
check(seen('down', 'up'), 'and ends it with up')

-- A new press while a drag is still open: the old one is cancelled first.
phases = {}
finger_down = true handlers.finger('down', 50, 50)
handlers.finger('down', 70, 60)
check(seen('down', 'cancel', 'down'), 'a new press cancels the open drag first')
finger_down = false handlers.finger('up', 70, 60)
print('ok ' .. count)
