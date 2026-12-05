-- motion: the badge in the hand (its IMU), so scripts need not read imu()'s ten numbers themselves.
-- Held upright with the screen toward you is the middle.
--   motion.pose()               {tilt=, tip=, turn=, still=, face_down=}: degrees from where the badge
--                               was when the script started (or motion.center()): tilt + = the right
--                               side down, tip + = the top edge away from you, turn + = turned right;
--                               face_down: the screen faces the floor. nil without an IMU
--   motion.center()             the pose now becomes the middle (turn drifts: center again)
--   motion.steer(axis, range)   -1..1 for games: axis 'tilt' (the default), 'tip' or 'turn'; range
--                               degrees for full (30); a small dead zone
--   motion.on(name, fn [, s])   'shake'; 'tilt' fn('left'|'right'); 'tip' fn('forward'|'back');
--                               'face_down': the badge's own detectors (a pose held a moment);
--                               'still' fn(seconds): once it has not moved for s seconds (10),
--                               again after it moved
--   motion.off(name)
--   motion.available()          true on a badge with an IMU
local core = use 'core'
local motion = {}
local mid                                  -- {pitch, roll, yaw}: the middle (set on first use)
local handlers = {}
local still_timer, still_since, still_told

local function wrap(a)                     -- -180..180
  a = a % 360
  if a > 180 then a = a - 360 end
  return a
end

function motion.available() return imu() ~= nil end

function motion.center()
  local p, r, y = imu()
  if p then mid = {p, r, y} end
end

function motion.pose()
  local p, r, y, _, _, _, _, _, az, still = imu()
  if not p then return nil end
  if not mid then mid = {p, r, y} end
  return {tilt = wrap(r - mid[2]), tip = wrap(p - mid[1]), turn = wrap(y - mid[3]), still = still, face_down = az < -0.75}
end

local AXES = {tilt = true, tip = true, turn = true}
function motion.steer(axis, range)
  axis = axis or 'tilt'
  if not AXES[axis] then error("motion.steer: axis 'tilt', 'tip' or 'turn'", 2) end
  local pose = motion.pose()
  if not pose then return 0 end
  range = range or 30
  local v, dead = pose[axis], range * 0.08
  if math.abs(v) <= dead then return 0 end
  v = (math.abs(v) - dead) / (range - dead) * (v > 0 and 1 or -1)
  return math.max(-1, math.min(1, v))
end

-- the badge's gestures as motion events
local GESTURES = {shake = {'shake'}, tilt_left = {'tilt', 'left'}, tilt_right = {'tilt', 'right'},
                  tip_forward = {'tip', 'forward'}, tip_back = {'tip', 'back'}, face_down = {'face_down'}}
core.listen('gesture', function(g)
  local e = GESTURES[g]
  local h = e and handlers[e[1]]
  if h then h.fn(e[2]) end
end)

local function watch_still()               -- 4 times a second, only while someone listens
  if still_timer then cancel(still_timer) still_timer = nil end
  local h = handlers.still
  if not h then return end
  still_since, still_told = now(), false
  still_timer = every(250, function()
    local p, _, _, _, _, _, _, _, _, still = imu()
    if not p or not still then
      still_since, still_told = now(), false
    elseif not still_told and now() - still_since >= h.secs * 1000 then
      still_told = true
      h.fn(h.secs)
    end
  end)
end

local NAMES = {shake = true, tilt = true, tip = true, face_down = true, still = true}
function motion.on(name, fn, secs)
  if not NAMES[name] then error("motion.on: 'shake', 'tilt', 'tip', 'face_down' or 'still'", 2) end
  if fn ~= nil and type(fn) ~= 'function' then error('motion.on(name, function)', 2) end
  handlers[name] = fn and {fn = fn, secs = tonumber(secs) or 10} or nil
  if name == 'still' then watch_still() end
end

function motion.off(name) motion.on(name, nil) end

motion.center()
return motion
