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

-- face.still: a key only while the face would draw exactly what it drew (the shell keeps its canvas
-- then and the kernel skips the drawing), nil while anything moves.
local calls
local real = gfx
local function record(st)
  calls = {}
  gfx = setmetatable({}, {__index = function(_, name) return function(...)
    local a = {name}
    for i, v in ipairs({...}) do a[#a + 1] = type(v) == 'table' and table.concat(v, ',') or tostring(v) end
    calls[#calls + 1] = table.concat(a, ' ')
    return 10
  end end})
  face.draw(st, 200)
  gfx = real
  return table.concat(calls, '\n')
end
face = use('facekit').new {}
local still, shown = 0, {}
for fr = 1, 400 do                    -- 80 s at 5 frames a second: outlines made, blinks every 4.2 s
  local st = {mood = 'neutral', phase = 'idle', level = 0, t = fr * 200}
  local key = face.still(st)
  local drawn = record(st)
  if key then
    still = still + 1
    if shown[key] and shown[key] ~= drawn then error('still, but drew something else at frame ' .. fr) end
    shown[key] = drawn
  end
end
assert(still > 300, 'a plain face is still between blinks: ' .. still .. ' of 400 frames')
assert(face.still({mood = 'neutral', phase = 'speaking', level = 50, t = 401 * 200 + 1000}) == nil, 'speaking moves')
assert(face.still({mood = 'neutral', phase = 'idle', t = 4200 * 20 + 50}) == nil, 'a blink moves')
face.draw({mood = 'happy', phase = 'idle', t = 90000}, 200)
assert(face.still({mood = 'happy', phase = 'idle', t = 90100}) == nil, 'changing shape moves')
for t = 90200, 91000, 200 do face.draw({mood = 'happy', phase = 'idle', t = t}, 200) end
assert(face.still({mood = 'happy', phase = 'idle', t = 91200}) == 'happy|round|line', 'then it is still again')
assert(face.still({mood = 'thinking', phase = 'idle', t = 91400}) == nil, 'thinking moves')
print(('new %d frame %d still %d'):format(made, worst, still))
