-- motion: the badge in the hand (its IMU), so apps need not read imu()'s ten numbers themselves.
-- Held upright with the screen toward you is the middle. Gestures (shake, tilts, tips, face down)
-- reach an app's update as events; these read the pose itself, for games.
--   motion.pose()               {tilt=, tip=, turn=, still=, face_down=}: degrees from where the badge
--                               was when the app started (or motion.center()): tilt + = the right
--                               side down, tip + = the top edge away from you, turn + = turned right;
--                               face_down: the screen faces the floor. nil without an IMU
--   motion.center()             the pose now becomes the middle (turn drifts: center again)
--   motion.steer(axis, range)   -1..1 for games: axis 'tilt' (the default), 'tip' or 'turn'; range
--                               degrees for full (30); a small dead zone
--   motion.available()          true on a badge with an IMU
local motion = {}
local mid                                  -- {pitch, roll, yaw}: the middle (set on first use)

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

motion.center()
return motion
