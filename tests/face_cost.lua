-- Home's face (facekit) in Lua VM instructions, as the badge counts them: making the face (the shell's
-- start may spend 200 000 in one call) and its worst frame (a frame may spend 60 000, shared with the
-- rest of the shell). gfx is stubbed: the kernel's drawing is not counted. Prints "new N frame M".
local ROOT = arg[1]
local loaded = {}
function use(n)
  if not loaded[n] then loaded[n] = assert(loadfile(ROOT .. '/badge_scripts/lib/' .. n .. '.lua'))() end
  return loaded[n]
end
gfx = setmetatable({}, {__index = function() return function() return 10 end end})
local count = 0
local function cost(f)
  count = 0
  debug.sethook(function() count = count + 1 end, '', 1)
  f()
  debug.sethook()
  return count
end
local face
local made = cost(function() face = use('facekit').new {} end)
local MOODS = {'neutral', 'happy', 'sad', 'angry', 'surprised', 'sleepy', 'thinking', 'love'}
local worst, t = 0, 0
for fr = 1, 240 do                    -- the first seconds: moods change while their outlines are made,
  t = t + 33                          -- the busiest frames there are (a new mood every frame at worst)
  local m = MOODS[(fr < 80 and fr or fr // 10) % #MOODS + 1]
  local phase = ({'idle', 'speaking', 'listening', 'thinking'})[fr % 4 + 1]
  worst = math.max(worst, cost(function() face.draw({mood = m, phase = phase, level = 70, t = t}, 33) end))
end
print(('new %d frame %d'):format(made, worst))
