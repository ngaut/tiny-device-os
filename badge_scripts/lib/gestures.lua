-- gestures: the badge's motion gestures, seen from imu() (the system shell runs them; the kernel only
-- fuses the IMU). A port of the firmware's old C detectors, same thresholds.
--   gestures.new() -> d            a detector
--   d:update(pitch, roll, az, gx, gy, gz, still, dt_s, now_ms) -> name | nil
--     "shake": three alternating swings over 110 deg/s on one axis within 0.9 s (then 0.9 s quiet);
--     "tilt_left" / "tilt_right" / "tip_forward" / "tip_back": 22 deg away from the usual grip, held
--     0.4 s (once, then again after coming back within 10 deg); "face_down": the screen to the floor
--     for 0.5 s (once, until picked up). Lying flat (|pitch| > 65) is the table, not a gesture.
local abs = math.abs
local G = {}
G.__index = G

local SHAKE_DPS, WINDOW, COOLDOWN = 110, 900, 900
local DEG, BACK, HOLD, TAU, FLAT, DOWN = 22, 10, 400, 8, 65, 0.75

function G.new()
  return setmetatable({sign = {0, 0, 0}, swings = {0, 0, 0}, t0 = {0, 0, 0}, last = nil,
    based = false, bp = 0, br = 0, armed = true, down_armed = true, dir = nil, since = 0}, G)
end

function G:shake(rates, now)
  if self.last and now - self.last < COOLDOWN then
    self.sign, self.swings = {0, 0, 0}, {0, 0, 0}
    return nil
  end
  for i = 1, 3 do
    local r = rates[i]
    if self.swings[i] > 0 and now - self.t0[i] > WINDOW then self.swings[i], self.sign[i] = 0, 0 end
    if abs(r) >= SHAKE_DPS then
      local s = r > 0 and 1 or -1
      if s ~= self.sign[i] then
        if self.swings[i] == 0 then self.t0[i] = now end
        self.sign[i], self.swings[i] = s, self.swings[i] + 1
      end
    end
    if self.swings[i] >= 3 then
      self.last = now
      self.sign, self.swings = {0, 0, 0}, {0, 0, 0}
      return 'shake'
    end
  end
end

function G:hold(pitch, roll, az, still, dt, now)
  local face_down, flat = az < -DOWN, abs(pitch) > FLAT
  if not self.based and still and not face_down and not flat and abs(roll) < 45 and abs(pitch) < 45 then
    self.bp, self.br, self.based = pitch, roll, true          -- the usual grip: held near upright
  end
  local dp, dr = pitch - self.bp, roll - self.br
  if self.based and still and not face_down and not flat and abs(dp) < DEG and abs(dr) < DEG then
    local k = math.min(1, dt > 0 and dt / TAU or 0)           -- near it and still: follow slowly
    self.bp, self.br = self.bp + dp * k, self.br + dr * k
  end
  if self.based and not face_down and not flat and abs(dp) < BACK and abs(dr) < BACK then self.armed = true end
  if not face_down then self.down_armed = true end
  local dir
  if face_down then dir = 'face_down'
  elseif self.based and not flat then                         -- the axis that is further out
    if abs(dp) >= DEG and abs(dp) >= abs(dr) then dir = dp > 0 and 'tip_forward' or 'tip_back'
    elseif abs(dr) >= DEG then dir = dr > 0 and 'tilt_right' or 'tilt_left' end
  end
  if dir ~= self.dir then self.dir, self.since = dir, now end
  if dir == 'face_down' then
    if self.down_armed and now - self.since >= HOLD + 100 then
      self.down_armed = false                                 -- again after it was picked up
      return dir
    end
  elseif dir and self.armed and now - self.since >= HOLD then
    self.armed = false                                        -- the next one after coming back
    return dir
  end
end

function G:update(pitch, roll, az, gx, gy, gz, still, dt, now)
  local s = self:shake({gx, gy, gz}, now)
  local h = self:hold(pitch, roll, az, still, dt, now)       -- (both see every sample)
  return s or h
end

return G
