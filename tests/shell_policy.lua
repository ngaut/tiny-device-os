-- The shell's pure decisions against the screen contract. Run by tests/test_shell_policy.py with
-- plain Lua (no graphics, no simulator): lua_host tests/shell_policy.lua <repo root>
local root = arg[1] or '.'

local function read(path)
  local f = assert(io.open(root .. '/' .. path, 'rb'))
  local s = f:read('a')
  f:close()
  return s
end

-- display.zones is a flat literal so tools can read it without the badge's graphics.
local Z = assert(load('return ' .. assert(read('badge_scripts/lib/display.lua'):match('C%.zones=(%b{})'))))()
local G = assert(load(read('badge_scripts/lib/gestures.lua'), 'gestures.lua'))()

local count = 0
local function check(ok, ...)
  count = count + 1
  if not ok then error(table.concat({...}, ' '), 2) end
end
local function same(got, want, what)
  for k, v in pairs(want) do check(got[k] == v, what, k, tostring(got[k]), '~=', tostring(v)) end
  for k, v in pairs(got) do check(want[k] ~= nil or not v, what, 'unexpected', k, tostring(v)) end
end

-- ---------------------------------------------------------------- the contract holds together
local half = Z.size // 2
check(Z.pill_y >= 0 and Z.pill_y + Z.pill_h <= Z.status, 'the pill lies inside the status band')
for _, x in ipairs({Z.pill_x, Z.pill_x + Z.pill_w}) do
  local dx, dy = x - half, Z.pill_y - half
  check(dx * dx + dy * dy <= half * half, 'the pill fits the round display')
end
check(Z.status <= Z.strip and Z.strip <= Z.square, 'status band inside the strip; strip ends at the square')
local corner = math.sqrt(2) * (half - Z.square)
-- The reason lasting status never uses the ring over an app: it would cover the square's corners.
check(corner > half - Z.ring, 'a square app reaches under the ring')
check(Z.safe <= half and corner <= Z.safe + 1, 'the square sits inside the safe circle')

-- ---------------------------------------------------------------- whose a press is
local top, bottom = G.strips(Z)
check(top == 0 and bottom == 240, 'strips in square coordinates', top, bottom)
local function route(t)
  t.x = t.x or 120
  return G.route(Z, t)
end
same(route{view = 'app', canvas = 240, touch = true, y = -1}, {top = true, bottom = false, dir = 1, app = false}, 'square, top strip')
same(route{view = 'app', canvas = 240, touch = true, y = 0}, {top = false, bottom = false, app = true}, 'square, first row')
same(route{view = 'app', canvas = 240, touch = true, y = 239}, {top = false, bottom = false, app = true}, 'square, last row')
same(route{view = 'app', canvas = 240, touch = true, y = 240}, {top = false, bottom = true, dir = -1, app = false}, 'square, bottom strip')
same(route{view = 'app', canvas = 240, touch = true, x = -1, y = 100}, {top = false, bottom = false, app = false}, 'square, left rim')
-- A full-screen board's edge rows sit beside the strips: the app hears the press until it is a pull.
same(route{view = 'app', canvas = 360, touch = true, y = -50}, {top = true, bottom = false, dir = 1, app = true}, 'board, top strip')
same(route{view = 'app', canvas = 360, touch = true, y = 280}, {top = false, bottom = true, dir = -1, app = true}, 'board, bottom strip')
same(route{view = 'app', canvas = 360, touch = false, y = 100}, {top = false, bottom = false, app = false}, 'taps-only app')
same(route{view = 'face', canvas = 240, touch = true, y = 250}, {top = false, bottom = true, dir = -1, app = false}, 'home')
same(route{view = 'apps', panel = true, y = 250}, {top = false, bottom = true, panel = true, widget_edge = false}, 'panel')
same(route{view = 'widget', panel = true, y = -10}, {top = true, bottom = false, widget_edge = true, dir = 1, app = false}, 'widget rim')
check(G.app_tap({top = false, bottom = false}) and not G.app_tap({top = true}) and not G.app_tap({bottom = true}), 'taps away from strips')

-- ---------------------------------------------------------------- what status shows where
local function status(t) return G.status(t) end
same(status{view = 'app', link = 'reconnecting'}, {pill = 'Connecting', tone = 'warn'}, 'offline over an app')
same(status{view = 'app', link = 'error'}, {pill = 'Check link', tone = 'danger'}, 'link error over an app')
same(status{view = 'app', link = 'reconnecting', why = 'No Wi-Fi'}, {pill = 'No Wi-Fi', tone = 'warn'}, 'Wi-Fi off over an app')
same(status{view = 'apps', panel = true, link = 'reconnecting', why = 'No Wi-Fi'}, {pill = 'No Wi-Fi', tone = 'warn'}, 'Wi-Fi off over a panel')
same(status{view = 'apps', panel = true, voice = 'listening', why = 'No Wi-Fi'}, {pill = 'Mic on', tone = 'accent'}, 'the mic outranks the reason')
same(status{view = 'app', link = 'error', why = 'No Wi-Fi'}, {pill = 'Check link', tone = 'danger'}, 'an error outranks the reason')
same(status{view = 'app', link = 'error', alert = true}, {pill = 'Check link', tone = 'danger'}, 'link error outranks a timer')
same(status{view = 'app', alert = true, line = 'Tea 0:00'}, {pill = 'Timer done', tone = 'warn'}, 'finished timer')
same(status{view = 'app', line = 'Tea 3:59', link = 'reconnecting'}, {pill = 'Tea 3:59', tone = 'line'}, 'timer line outranks reconnecting')
same(status{view = 'app', voice = 'listening', link = 'error'}, {ring = 'listening'}, 'the wearer talking')
same(status{view = 'app', retry = 'Ask again'}, {ring = 'error', pill = 'Ask again', tone = 'danger'}, 'failed turn')
same(status{view = 'settings', panel = true, voice = 'listening'}, {pill = 'Mic on', tone = 'accent'}, 'panel while talking')
same(status{view = 'apps', panel = true, link = 'error'}, {pill = 'Check link', tone = 'danger'}, 'panel, link error')
same(status{view = 'wifi', panel = true, link = 'reconnecting'}, {pill = 'Connecting', tone = 'warn'}, 'panel, offline')
same(status{view = 'apps', panel = true, retry = 'Offline'}, {pill = 'Offline', tone = 'danger'}, 'panel, failed turn')
same(status{view = 'face', link = 'reconnecting'}, {ring = 'reconnecting'}, 'home shows the ring')
same(status{view = 'face', alert = true}, {pill = 'Timer done', tone = 'warn'}, 'home, finished timer')
same(status{view = 'face'}, {}, 'nothing to say')

-- ---------------------------------------------------------------- the Jarvis link, as the wearer is told it
local cloud = {jarvis = 'tiny-device-os.vercel.app'}
local L = G.unlinked(1000)
same(L, {link = 'finding', detail = '', endpoint = '', route = 'Jarvis', stage = 'Finding Jarvis',
  since = 1000, requests = 0}, 'before any link event')
local function link(state, why, net, at)
  L = G.link(L, state, why, net or cloud, at or 2000)
  return L
end
check(link('online', 'tiny-device-os.vercel.app').stage == 'Cloud online' and G.signal(L) == nil, 'online over Wi-Fi')
check(link('online', 'usb:tiny-device-os.vercel.app').route == 'Cloud via USB', 'Cloud relayed over USB')
check(link('online', 'usb').stage == 'USB online', 'USB')
check(link('finding', '', {}).stage == 'Searching LAN', 'no Cloud: the LAN')
check(link('offline', 'connection lost', cloud, 3000).since == 3000 and G.signal(L) == 'reconnecting', 'lost')
check(link('offline', 'connection lost', cloud, 4000).since == 3000, 'the same state keeps its start')
check(link('connecting', 'tiny-device-os.vercel.app').stage == 'Connecting to Cloud', 'connecting')
check(G.signal(link('offline', 'Jarvis does not know this badge.'))== 'error' and L.stage == 'Badge not registered', 'unregistered')
check(G.signal(link('finding', 'tiny-device-os.vercel.app')) == 'error', 'the error outlasts automatic retries')
check(L.failure == 'Badge not registered', 'the failure is kept while retrying')
check(G.signal(link('online', 'tiny-device-os.vercel.app')) == nil and L.failure == nil, 'online clears it')
check(link('offline', 'no Wi-Fi', {status = 'joining'}).stage == 'Joining Wi-Fi', 'joining Wi-Fi')
check(link('offline', 'no Wi-Fi', {waiting_ip = true}).stage == 'Getting IP address', 'DHCP')
check(link('offline', 'no Wi-Fi', {status = 'searching', problem = 'Wrong password'}).failure == 'Wrong password', 'Wi-Fi problem')
check(link('offline', 'some pretends key').stage == 'Server key mismatch', 'key mismatch')
local before = L.requests
check(link('pairing', 'approval').stage == 'Cloud wants approval' and G.signal(L) == 'error', 'approval')
check(link('pairing', 'key').requests == before + 1, 'one request per pairing, not per event')
check(link('pairing', '').stage == 'Cloud: waiting for key', 'waiting for the key')

-- Every combination: lasting status never puts the ring over an app or a panel.
local views = {face = false, app = false, apps = true, settings = true, wifi = true, question = true, widget = true}
for view, panel in pairs(views) do
  for _, voice in ipairs({false, 'listening', 'thinking', 'speaking'}) do
    for _, retry in ipairs({false, 'Ask again'}) do
      for _, link in ipairs({false, 'reconnecting', 'error'}) do
        for _, alert in ipairs({false, true}) do
          for _, line in ipairs({false, 'Tea 3:59'}) do
            local t = {view = view, panel = panel, voice = voice or nil, retry = retry or nil,
              link = link or nil, alert = alert, line = view == 'app' and line or nil}
            local s = G.status(t)
            local what = view .. ' ' .. tostring(voice) .. ' ' .. tostring(retry) .. ' ' .. tostring(link)
            if panel then check(not s.ring, 'ring over a panel', what) end
            if view == 'app' then
              check(not s.ring == not (t.voice or t.retry), 'ring over an app only while the wearer acts', what)
              check(s.pill or s.ring or not (t.link or t.alert or t.line), 'status over an app is never lost', what)
            end
            check(not s.pill == not s.tone, 'a pill has a tone', what)
          end
        end
      end
    end
  end
end

print('ok ' .. count)
