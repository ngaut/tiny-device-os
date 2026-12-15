-- gestures: the shell's pure decisions. No drawing, no state of its own: host tests run this file
-- with plain Lua (tests/test_shell_policy.py) in milliseconds.
--   Motion gestures seen from imu() (the kernel only fuses the IMU), a port of the firmware's old C
--   detectors with the same thresholds; G.route, whose a finger's press is; G.status, what status
--   shows over each surface; G.link, the Jarvis link as the wearer is told it; G.pull, G.release,
--   G.tap and G.settle, what a press becomes. Zones come from ui.zones (the screen contract).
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
  local rates = self.rates or {}                             -- (one table for every sample)
  self.rates, rates[1], rates[2], rates[3] = rates, gx, gy, gz
  local s = self:shake(rates, now)
  local h = self:hold(pitch, roll, az, still, dt, now)       -- (both see every sample)
  return s or h
end

-- ------------------------------------------------------------------ touches and status
-- Square coordinates: the 240 px app square's; a full-screen pixel is square + Z.square.
-- Presses with y < top or y >= bottom (square y) start in a strip: everything outside the square,
-- except while an app that takes touch is on screen (rim): then only the outer zones.strip px is the
-- system's, as a phone's edge. A square app paints the whole screen too, and a finger low on it is
-- meant for it, not for Kept.
function G.strips(Z, rim)
  local edge = rim and Z.strip or Z.square
  return edge - Z.square, Z.size - edge - Z.square
end

-- t: view (surface name), panel (a system panel is showing), canvas (240 or 360), touch (the app
-- takes finger contacts), x, y. Returns top/bottom (the press began in a strip), widget_edge, panel
-- (the panel's own controls take it), dir (1: a pull down from the top, -1: up from the bottom),
-- app (the app hears the press too, until it turns into a pull) and own (the press is the app's
-- unless it becomes a pull: an unmoved one is its tap, even on the rim).
function G.route(Z, t)
  local own = t.view == 'app' and t.touch and not t.panel or false
  local top, bottom = G.strips(Z, own)
  local r = {top = t.y < top, bottom = t.y >= bottom}
  r.widget_edge = t.view == 'widget' and (r.top or r.bottom)
  if t.panel and not r.widget_edge then r.panel = true return r end
  r.dir = r.top and 1 or r.bottom and -1 or nil
  -- An app that takes touch hears every press on the screen, in its own coordinates (outside 0..239
  -- for a square app: it paints the whole screen, and eyes that follow a finger follow it there
  -- too). A press on the rim stays the app's until it becomes a pull; then the app's is cancelled.
  r.app = own
  r.own = own or nil
  return r
end

-- A released, unmoved press taps the app: anywhere if it takes touch, else away from the strips.
function G.app_tap(r) return r.own == true or not r.top and not r.bottom end

-- ------------------------------------------------------------------ pulls, releases and taps
-- A press that began in a strip (dir 1: a pull down from the top, -1: up from the bottom), or on a
-- panel that a pull would close (closing), may become a pull. Pixels and milliseconds.
-- As on a phone: only a press that starts at the very rim (ui.zones.strip) can become a system
-- swipe, and only once it travels PULL px toward the middle; until then the app has the finger. A
-- quick flick commits as surely as a long drag.
G.PULL = 24           -- a rim press this far toward the middle (and more along than across) is a swipe
G.SWIPE = 50          -- a pull this long opens or closes its panel; an up-swipe this long closes one
G.FLICK = 0.35        -- ...or one released this fast (px/ms toward its way) after FLICK_MIN px
G.FLICK_MIN = 16
G.REVERSE = 30        -- ...unless the finger turned back this far from its furthest point
G.DRAG = 40           -- a press that travelled this far is a drag: never a tap or a button
G.PAGE = 48           -- a sideways swipe this long turns Kept's page
G.DOUBLE_MS = 400     -- a second tap this soon after the first...
G.DOUBLE_PX = 16      -- ...and this close to it is a double tap
G.SETTLE_MS = 170     -- a released panel eases to rest in this time (fast at first, gentle at the end)

function G.dragged(dx, dy) return dx * dx + dy * dy >= G.DRAG * G.DRAG end

-- How far a pull has gone along its direction (0..size).
function G.travel(dir, dy, size) return math.max(0, math.min(size, dir * dy)) end

-- Where a panel rests while hidden: Kept below the screen, the controls above it.
function G.hidden(view, size) return view == 'apps' and size or -size end

-- Before a press is a pull. t: dir, closing, held (it began on one of the panel's controls),
-- retained (that control still holds the finger: chrome's retains), dx, dy, size. Returns
-- 'sideways' (it moved across first: the axis is locked and it never becomes a pull), 'pull' (it is
-- one from now on, even if the finger comes back) or nil (not yet).
function G.pull(t)
  local ax, distance = abs(t.dx), G.travel(t.dir, t.dy, t.size)
  if ax >= 18 and ax > abs(t.dy) then return 'sideways' end
  local held = t.closing and t.held
  if held and distance < G.DRAG and t.retained then return nil end    -- a small roll on a button
  if distance < (held and 22 or G.PULL) or distance <= ax then return nil end
  return 'pull'
end

-- Where the dragged panel sits (screen px from open; 0 is fully open): a closing pull moves it
-- away, an opening one brings it in from hidden.
function G.drag_offset(dir, closing, hidden, distance)
  return closing and dir * distance or hidden + dir * distance
end

-- A released pull: does its panel end open? It commits at SWIPE px, or as a flick (speed: px/ms
-- along its way at release, FLICK or more, after FLICK_MIN px), unless the finger turned back REVERSE
-- px from its furthest point (peak); a committed closing pull closes.
function G.settles_open(closing, distance, peak, speed)
  local flick = (speed or 0) >= G.FLICK and distance >= G.FLICK_MIN
  local commit = (distance >= G.SWIPE or flick) and peak - distance < G.REVERSE
  return commit ~= (closing == true)
end

-- How fast the finger moved along dir at the end (px/ms): samples {at, dy} (oldest first, the
-- kernel's wrapping ms clock), over the last WINDOW ms.
G.WINDOW = 80
function G.speed(samples, dir)
  local n = #samples
  if n < 2 then return 0 end
  local last, first = samples[n], nil
  for i = n - 1, 1, -1 do
    first = samples[i]
    if (last[1] - first[1]) & 0xffffffff >= G.WINDOW then break end
  end
  local ms = (last[1] - first[1]) & 0xffffffff
  return ms > 0 and dir * (last[2] - first[2]) / ms or 0
end

-- The settling panel's offset at time at (a: start, from, to), or nil once it is at rest.
function G.settle(a, at)
  local t = math.min(1, (at - a.start) / G.SETTLE_MS)
  if t >= 1 then return nil end
  return math.floor(a.to + (a.from - a.to) * (1 - t) ^ 3 + 0.5)     -- ease-out cubic
end

-- A released press that did not become a pull. t: view, panel (a system panel shows), widget_edge,
-- bottom/top (G.route), dx, dy, drag (it travelled DRAG px at some point), id (the control it holds),
-- cancel (it left that control), running (an app runs). Returns 'close' (an up-swipe from the
-- bottom strip closes the panel), 'page' (Kept turns a page), 'activate' (the held control),
-- 'app_tap', 'app_swipe' (sideways across an app, as far as Kept's page turn: its pages turn), or nil
-- and why.
function G.release(t)
  local dx, dy = t.dx, t.dy
  if t.panel and not t.widget_edge then
    if t.bottom and -dy >= G.SWIPE and -dy > abs(dx) then return 'close' end
    if t.view == 'apps' and abs(dx) >= G.PAGE and abs(dx) > abs(dy) then return 'page' end
    if t.id and not t.cancel and not t.drag then return 'activate' end
    return nil, not t.id and 'no target' or t.cancel and 'left target' or 'drag'
  end
  if t.drag and t.running and abs(dx) >= G.PAGE and abs(dx) > 1.5 * abs(dy) then return 'app_swipe' end
  if t.drag then return nil, 'drag' end
  if t.running and G.app_tap(t) then return 'app_tap' end
  return nil, t.running and 'strip' or 'no app'
end

-- An app tap: 'double_tap' when it follows the last single tap (last: t, x, y) within DOUBLE_MS
-- (on the wrapping 32-bit ms clock) and DOUBLE_PX, else 'tap'. Returns the kind and the tap to
-- remember for the next one (none after a double tap).
function G.tap(last, at, x, y)
  if last and ((at - last.t) & 0xffffffff) < G.DOUBLE_MS
     and (x - last.x) ^ 2 + (y - last.y) ^ 2 <= G.DOUBLE_PX ^ 2 then
    return 'double_tap', nil
  end
  return 'tap', {t = at, x = x, y = y}
end

-- ------------------------------------------------------------------ the Jarvis link
-- A status: link and detail (the kernel's 'link' event), endpoint (where Jarvis is), route (Cloud,
-- Cloud via USB, Mac via USB, Mac on Wi-Fi), stage (one line for the wearer), failure (the last error worth keeping
-- through automatic retries), since (ms, when link last changed) and requests (pairing requests).
-- The shell keeps one; the settings panel only shows it. net is sys('wifi').
function G.unlinked(at)
  return {link = 'finding', detail = '', endpoint = '', route = 'Jarvis', stage = 'Finding Jarvis',
    since = at, requests = 0}
end

-- The kernel reports why it is offline (the link's detail) and why Wi-Fi failed (sys('wifi').problem) as
-- codes (abi/kernel.toml offline_reasons, wifi_problems); what the wearer reads is here.
G.OFFLINE = {no_wifi = 'No Wi-Fi', cloud_timeout = 'Cloud timed out', tls_failed = 'TLS connection failed',
  ws_refused = 'WebSocket refused', unreachable = 'Cannot reach Jarvis', pair_send_failed = 'Pair request failed',
  pair_timeout = 'Pairing timed out', pair_disconnected = 'Pairing disconnected', pair_bad_reply = 'Invalid key reply',
  key_storage = 'Key storage failed', pair_queue_full = 'Pairing queue full', pair_declined = 'Pairing declined',
  pair_refused = 'Pairing refused', unregistered = 'Badge not registered', proof_rejected = 'Badge proof rejected',
  impostor = 'Server key mismatch', no_answer = 'No answer from Jarvis', replaced = 'Session replaced',
  connection_lost = 'Connection lost', not_found = 'No Mac Jarvis on Wi-Fi'}
G.WIFI_PROBLEMS = {out_of_range = 'Network out of range', security = 'Wi-Fi security mismatch',
  sign_in = 'Wi-Fi sign-in failed', join_failed = 'Wi-Fi join failed', signal_lost = 'Wi-Fi signal lost',
  dropped = 'Wi-Fi dropped', start_failed = 'Wi-Fi start failed', scan_failed = 'Wi-Fi scan failed',
  address_lost = 'Wi-Fi address lost', no_ip = 'No IP address', join_timeout = 'Wi-Fi join timed out',
  none_nearby = 'No saved network nearby'}
function G.wifi_problem(code) return code and (G.WIFI_PROBLEMS[code] or code) end

-- When the screen rests: unused for rest_ms. A panel left open rests like Home (it is there again on
-- waking); only Jarvis's question or widget holds the screen, as the wearer waits on it, and so does a
-- caption still showing. t: view, widget (one is shown), captions_idle, idle_ms, rest_ms.
function G.rests(t)
  return t.view ~= 'question' and t.view ~= 'widget' and not t.widget and t.captions_idle and t.idle_ms > t.rest_ms
end

-- What counts as use every frame: talking, a voice turn, or Wi-Fi work the wearer waits on (a join, a
-- password check, a forget, the phone hotspot: wifi.busy), never an open panel by itself.
function G.lively(t) return t.talking or t.phase ~= 'idle' or t.wifi_busy end

-- Offering Wi-Fi when the badge stays offline (the shell asks every few seconds). Only time the wearer
-- sees counts: a resting screen resets it, since the link rests with the badge (the Mac's USB relay
-- sleeps), and the offer never wakes the screen. Once per offline spell, not over a panel or a library
-- job, and not while Wi-Fi is connected or joining. t: link, resting, since (when this offline spell
-- began, or nil), offered, busy, wifi (sys('wifi').status, or nil), at (now). Returns {since, offered,
-- offer}: offer is true when the panel opens now.
G.OFFER_MS = 60000
function G.wifi_offer(t)
  if t.link == 'online' or t.link == 'pairing' then return {offered = false} end
  if t.resting then return {offered = t.offered} end
  local since = t.since or t.at
  local offer = not t.offered and not t.busy and t.at - since >= G.OFFER_MS
    and type(t.wifi) == 'string' and t.wifi ~= 'connected' and t.wifi ~= 'joining'
  return {since = since, offered = t.offered or offer, offer = offer}
end

function G.wifi_stage(net)
  if net.waiting_ip then return 'Getting IP address' end
  if net.status == 'joining' then return 'Joining Wi-Fi' end
  return G.wifi_problem(net.problem) or (net.status == 'searching' and 'Finding Wi-Fi') or 'No Wi-Fi'
end

function G.link(old, state, why, net, at)
  local s = {link = state, detail = why or '', endpoint = old.endpoint, failure = old.failure,
    since = old.link ~= state and at or old.since, requests = old.requests}
  local detail = s.detail
  if state == 'connecting' or state == 'online' or state == 'finding' then s.endpoint = detail end
  if s.endpoint == '' then s.endpoint = net.jarvis or '' end
  local e = s.endpoint
  s.route = e:sub(1, 4) == 'usb:' and 'Cloud via USB' or e == 'usb' and 'Mac via USB' or
    (net.jarvis and net.jarvis ~= '' and e == net.jarvis and 'Cloud' or 'Mac on Wi-Fi')
  if state == 'pairing' then
    if old.link ~= state then s.requests = s.requests + 1 end
    s.stage = detail == 'approval' and (s.route .. ' wants approval') or (s.route .. ': waiting for key')
  elseif state == 'offline' then
    s.stage = detail == 'no_wifi' and G.wifi_stage(net) or G.OFFLINE[detail] or detail ~= '' and detail or 'Offline'
    if detail ~= 'no_wifi' then s.failure = s.stage else s.failure = G.wifi_problem(net.problem) end
  elseif state == 'online' then s.stage, s.failure = s.route .. ' online', nil
  elseif state == 'finding' and s.route == 'Mac on Wi-Fi' then s.stage = 'Looking for the Mac'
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


-- Home's lines: what Jarvis put there (badge_home), filled on the Mac. G.home(d) keeps the good ones of
-- a message's {home = {{text, rgb}}}: at most 2, each a short text and a colour; nil when d is not a
-- list. G.home_saved / G.home_of: the shell's store form ("rrggbb text" a line), so they show offline.
G.HOME_LINES, G.HOME_BYTES = 2, 96
function G.home(d)
  if type(d) ~= 'table' then return nil end
  local out = {}
  for _, l in ipairs(d) do
    if #out < G.HOME_LINES and type(l) == 'table' and type(l.text) == 'string' and l.text ~= ''
       and #l.text <= G.HOME_BYTES and not l.text:find('[\r\n]') then
      local rgb = math.tointeger(l.rgb)
      out[#out + 1] = {text = l.text, rgb = rgb and rgb >= 0 and rgb <= 0xffffff and rgb or 0xffffff}
    end
  end
  return out
end
function G.home_saved(lines)
  local out = {}
  for _, l in ipairs(lines) do out[#out + 1] = ('%06x %s'):format(l.rgb, l.text) end
  return table.concat(out, '\n')
end
function G.home_of(text)
  local out = {}
  for line in (text or ''):gmatch('[^\n]+') do
    local rgb, t = line:match('^(%x%x%x%x%x%x) (.+)$')
    if rgb then out[#out + 1] = {text = t, rgb = tonumber(rgb, 16)} end
  end
  return G.home(out)
end

return G
