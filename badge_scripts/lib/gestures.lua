-- gestures: the shell's pure decisions. No drawing, no state of its own: host tests run this file
-- with plain Lua (tests/test_shell_policy.py) in milliseconds.
--   Motion gestures seen from imu() (the kernel only fuses the IMU), a port of the firmware's old C
--   detectors with the same thresholds; G.route, whose a finger's press is; G.status, what status
--   shows over each surface; G.link, the Jarvis link as the wearer is told it. Zones come from
--   display.zones (the screen contract).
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

-- ------------------------------------------------------------------ touches and status
-- Square coordinates: the 240 px app square's; a full-screen pixel is square + Z.square.
function G.strips(Z)                    -- presses with y < top or y >= bottom start in a strip
  return Z.strip - Z.square, Z.size - Z.strip - Z.square
end

-- t: view (surface name), panel (a system panel is showing), canvas (240 or 360), touch (the app
-- takes finger contacts), x, y. Returns top/bottom (the press began in a strip), widget_edge, panel
-- (the panel's own controls take it), dir (1: a pull down from the top, -1: up from the bottom)
-- and app (the app hears the press too, until it turns into a pull).
function G.route(Z, t)
  local top, bottom = G.strips(Z)
  local side = Z.size - 2 * Z.square
  local r = {top = t.y < top, bottom = t.y >= bottom}
  r.widget_edge = t.view == 'widget' and (r.top or r.bottom)
  if t.panel and not r.widget_edge then r.panel = true return r end
  r.dir = r.top and 1 or r.bottom and -1 or nil
  local inside = t.canvas == 360 or (t.x >= 0 and t.x < side and t.y >= 0 and t.y < side)
  -- A full-screen touch app also hears presses that start in a strip: a board's edge row sits
  -- beside it and a finger lands low. Once the press becomes a pull, the app's is cancelled.
  r.app = t.view == 'app' and t.touch and inside and (t.canvas == 360 or not r.top and not r.bottom) or false
  return r
end

-- A released, unmoved press taps the app only away from the strips.
function G.app_tap(r) return not r.top and not r.bottom end

-- ------------------------------------------------------------------ the Jarvis link
-- A status: link and detail (the kernel's 'link' event), endpoint (where Jarvis is), route (Cloud,
-- Cloud via USB, USB, LAN), stage (one line for the wearer), failure (the last error worth keeping
-- through automatic retries), since (ms, when link last changed) and requests (pairing requests).
-- The shell keeps one; the settings panel only shows it. net is sys('wifi').
function G.unlinked(at)
  return {link = 'finding', detail = '', endpoint = '', route = 'Jarvis', stage = 'Finding Jarvis',
    since = at, requests = 0}
end

function G.wifi_stage(net)
  if net.waiting_ip then return 'Getting IP address' end
  if net.status == 'joining' then return 'Joining Wi-Fi' end
  return net.problem or (net.status == 'searching' and 'Finding Wi-Fi') or 'no Wi-Fi'
end

function G.link(old, state, why, net, at)
  local s = {link = state, detail = why or '', endpoint = old.endpoint, failure = old.failure,
    since = old.link ~= state and at or old.since, requests = old.requests}
  local detail = s.detail
  if state == 'connecting' or state == 'online' or state == 'finding' then s.endpoint = detail end
  if s.endpoint == '' then s.endpoint = net.jarvis or '' end
  local e = s.endpoint
  s.route = e:sub(1, 4) == 'usb:' and 'Cloud via USB' or e == 'usb' and 'USB' or
    (net.jarvis and net.jarvis ~= '' and e == net.jarvis and 'Cloud' or 'LAN')
  if state == 'pairing' then
    if old.link ~= state then s.requests = s.requests + 1 end
    s.stage = detail == 'approval' and (s.route .. ' wants approval') or (s.route .. ': waiting for key')
  elseif state == 'offline' then
    s.stage = detail == 'no Wi-Fi' and G.wifi_stage(net)
      or detail:find('does not know', 1, true) and 'Badge not registered'
      or detail:find('pretends', 1, true) and 'Server key mismatch'
      or detail:find('took over', 1, true) and 'Session replaced'
      or detail == 'Jarvis not found on this network' and 'No LAN server found'
      or detail ~= '' and detail or 'Offline'
    if detail ~= 'no Wi-Fi' then s.failure = s.stage else s.failure = net.problem end
  elseif state == 'online' then s.stage, s.failure = s.route .. ' online', nil
  elseif state == 'finding' and s.route == 'LAN' then s.stage = 'Searching LAN'
  else s.stage = 'Connecting to ' .. s.route end
  return s
end

-- The ring's link state: nil online, 'error' when the wearer must act (identity or approval),
-- else 'reconnecting'. The same severity holds through automatic retries.
function G.signal(s)
  if s.link == 'online' then return nil end
  local f = s.failure
  if f == 'Badge not registered' or f == 'Server key mismatch' or f == 'Badge proof rejected' or
    (s.link == 'pairing' and s.detail == 'approval') then return 'error' end
  return 'reconnecting'
end

-- t: view, panel, voice (listening/thinking/speaking, started by the wearer), retry (text after a
-- failed turn), link (G.signal: reconnecting/error/nil), why (a short reason it is offline,
-- e.g. 'No Wi-Fi', instead of 'Connecting'), alert (a timer finished), line (a full-screen app's
-- widget line). Returns ring (a state for the breathing ring) and pill/tone
-- (text and colour name for the status pill). Status that lasts never covers a running app: the
-- ring reaches Z.ring px in from the rim, over a square app's corners and a board's edge rows.
local PANEL_TEXT = {listening = 'Mic on', thinking = 'Thinking', speaking = 'Speaking', error = 'Check link'}
function G.status(t)
  local ring = t.voice or t.retry and 'error' or t.link
  if t.retry then
    return {ring = not t.panel and 'error' or nil, pill = t.retry, tone = 'danger'}
  elseif t.voice and not t.panel then
    return {ring = t.voice}
  elseif ring and t.panel then           -- panels keep their headings and tabs: the pill, never the ring
    return {pill = PANEL_TEXT[ring] or t.why or 'Connecting',
      tone = ring == 'error' and 'danger' or t.voice and 'accent' or 'warn'}
  elseif t.view == 'app' then            -- one pill, most urgent first
    if ring == 'error' then return {pill = 'Check link', tone = 'danger'}
    elseif t.alert then return {pill = 'Timer done', tone = 'warn'}
    elseif t.line then return {pill = t.line, tone = 'line'}
    elseif ring then return {pill = t.why or 'Connecting', tone = 'warn'} end
  elseif ring then return {ring = ring}
  elseif t.alert then return {pill = 'Timer done', tone = 'warn'} end
  return {}
end

return G
