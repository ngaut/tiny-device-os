-- The shell's pure decisions against the screen contract. Run by tests/test_shell_policy.py with
-- plain Lua (no graphics, no simulator): lua_host tests/shell_policy.lua <repo root>
local root = arg[1] or '.'

local function read(path)
  local f = assert(io.open(root .. '/' .. path, 'rb'))
  local s = f:read('a')
  f:close()
  return s
end

-- ui.zones is a flat literal so tools can read it without the badge's graphics.
local Z = assert(load('return ' .. assert(read('badge_scripts/lib/theme.lua'):match('theme%.zones=(%b{})'))))()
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
check(top == 0 and bottom == 240, 'strips in square coordinates: outside the square', top, bottom)
local rt, rb = G.strips(Z, true)
check(rt == -20 and rb == 260, 'over a touch app only the rim', rt, rb)
local function route(t)
  t.x = t.x or 120
  return G.route(Z, t)
end
-- An app that takes touch hears every press, in its own coordinates; only a rim press can turn into
-- a system pull (and then the app's press is cancelled).
same(route{view = 'app', canvas = 240, touch = true, y = -31}, {top = true, bottom = false, dir = 1, app = true, own = true}, 'square, top rim')
same(route{view = 'app', canvas = 240, touch = true, y = -1}, {top = false, bottom = false, app = true, own = true}, 'square: above it, still the app')
same(route{view = 'app', canvas = 240, touch = true, y = 0}, {top = false, bottom = false, app = true, own = true}, 'square, first row')
same(route{view = 'app', canvas = 240, touch = true, y = 239}, {top = false, bottom = false, app = true, own = true}, 'square, last row')
same(route{view = 'app', canvas = 240, touch = true, y = 250}, {top = false, bottom = false, app = true, own = true}, 'square: a finger low on it is the app\'s')
same(route{view = 'app', canvas = 240, touch = true, y = 283}, {top = false, bottom = true, dir = -1, app = true, own = true}, 'square, a tap at the very bottom (the eyes look down)')
same(route{view = 'app', canvas = 240, touch = false, y = 250}, {top = false, bottom = true, dir = -1, app = false}, 'taps-only app: the wide strip')
same(route{view = 'app', canvas = 240, touch = true, x = -1, y = 100}, {top = false, bottom = false, app = true, own = true}, 'square, left of it')
same(route{view = 'app', canvas = 360, touch = true, y = -50}, {top = true, bottom = false, dir = 1, app = true, own = true}, 'board, top rim')
same(route{view = 'app', canvas = 360, touch = true, y = 280}, {top = false, bottom = true, dir = -1, app = true, own = true}, 'board, bottom rim')
same(route{view = 'app', canvas = 360, touch = true, y = 250}, {top = false, bottom = false, app = true, own = true}, 'board, low but not the rim')
same(route{view = 'app', canvas = 360, touch = false, y = 100}, {top = false, bottom = false, app = false}, 'taps-only app')
same(route{view = 'face', canvas = 240, touch = true, y = 250}, {top = false, bottom = true, dir = -1, app = false}, 'home: the wide strip')
same(route{view = 'apps', panel = true, y = 250}, {top = false, bottom = true, panel = true, widget_edge = false}, 'panel: the wide strip')
same(route{view = 'widget', panel = true, y = -10}, {top = true, bottom = false, widget_edge = true, dir = 1, app = false}, 'widget rim')
check(G.app_tap({top = false, bottom = false}) and not G.app_tap({top = true}) and not G.app_tap({bottom = true}), 'taps away from strips')
check(G.app_tap({bottom = true, own = true}) and G.app_tap({top = true, own = true}), 'a touch app\'s unmoved press on the rim is its tap')

-- ---------------------------------------------------------------- when a press becomes a pull
local size = Z.size
local function pull(t) t.size = size return G.pull(t) end
check(G.travel(1, 500, size) == size and G.travel(1, -20, size) == 0 and G.travel(-1, -70, size) == 70, 'travel')
check(pull{dir = 1, dx = 18, dy = 17} == 'sideways', 'across first: the axis locks sideways')
check(pull{dir = 1, dx = 18, dy = 18} == nil, 'a diagonal is not yet sideways')
check(pull{dir = 1, dx = 0, dy = G.PULL - 1} == nil and pull{dir = 1, dx = 0, dy = G.PULL} == 'pull', 'PULL px down from the top rim')
check(pull{dir = -1, dx = 0, dy = G.PULL} == nil and pull{dir = -1, dx = 0, dy = -G.PULL} == 'pull', 'up from the bottom rim')
check(pull{dir = -1, dx = 0, dy = -12} == nil, 'a finger resting on the rim drifts: not yet a swipe')
check(pull{dir = 1, dx = 12, dy = 12} == nil, 'no further down than across: not yet')
-- On an open panel a pull closes it; a press on one of its buttons may roll a little first.
check(pull{dir = -1, closing = true, held = 'row', retained = true, dx = 0, dy = -39} == nil, 'a roll on a button')
check(pull{dir = -1, closing = true, held = 'row', retained = true, dx = 0, dy = -40} == 'pull', 'too far for a roll')
check(pull{dir = -1, closing = true, held = 'row', retained = false, dx = 0, dy = -21} == nil, 'held slop is 22')
check(pull{dir = -1, closing = true, held = 'row', retained = false, dx = 0, dy = -22} == 'pull', 'off its button: pull')
check(pull{dir = -1, closing = true, dx = 0, dy = -G.PULL} == 'pull', 'from empty panel space, PULL px')

-- ---------------------------------------------------------------- where the panel goes
check(G.hidden('apps', size) == size and G.hidden('settings', size) == -size, 'Kept below, controls above')
check(G.drag_offset(-1, false, size, 100) == size - 100, 'Kept follows an opening pull up')
check(G.drag_offset(1, false, -size, 100) == -size + 100, 'controls follow an opening pull down')
check(G.drag_offset(1, true, size, 100) == 100, 'a closing pull moves Kept away')
check(G.settles_open(false, G.SWIPE, G.SWIPE) and not G.settles_open(false, G.SWIPE - 1, G.SWIPE - 1), 'opens at SWIPE')
check(G.settles_open(false, 55, 55 + G.REVERSE - 1), 'a small turn back still opens')
check(not G.settles_open(false, 55, 55 + G.REVERSE), 'turning back REVERSE px retracts it')
check(not G.settles_open(true, 60, 60) and G.settles_open(true, 30, 30), 'a closing pull closes at SWIPE')
check(G.settles_open(true, 60, 60 + G.REVERSE), 'a closing pull turned back leaves it open')
check(G.settles_open(false, 20, 20, G.FLICK) and not G.settles_open(false, 20, 20, G.FLICK - 0.01), 'a flick opens early')
check(not G.settles_open(false, G.FLICK_MIN - 1, G.FLICK_MIN - 1, 2), 'not a twitch, however fast')
check(not G.settles_open(true, 20, 20, G.FLICK), 'a closing flick closes')
check(G.speed({{1000, 0}, {1040, -20}, {1080, -60}}, -1) == 0.75, 'speed along the way, over the last 80 ms')
check(G.speed({{0xfffffff0, 0}, {0x30, -40}}, -1) == 0.625, 'across the clock wrap')
check(G.speed({{1000, 0}}, -1) == 0, 'one sample: no speed')
local a = {start = 1000, from = 200, to = 0}
check(G.settle(a, 1000) == 200 and G.settle(a, 1000 + G.SETTLE_MS // 2) == 25 and G.settle(a, 1000 + G.SETTLE_MS) == nil,
  'eases out to rest')

-- ---------------------------------------------------------------- what a release does
local function release(t)
  t.dx, t.dy = t.dx or 0, t.dy or 0
  return G.release(t)
end
check(release{view = 'apps', panel = true, bottom = true, dy = -G.SWIPE} == 'close', 'up-swipe from the strip closes')
check(release{view = 'apps', panel = true, bottom = true, dy = -G.SWIPE, dx = G.SWIPE, id = 'x'} ~= 'close', 'not when it went across')
check(release{view = 'settings', panel = true, dy = -80, id = 'x', drag = true} == nil, 'an up-swipe away from the strip is a drag')
check(release{view = 'apps', panel = true, dx = -G.PAGE, dy = 10, drag = true} == 'page', "Kept's page turns")
check(release{view = 'settings', panel = true, dx = -G.PAGE, drag = true} == nil, 'other panels do not page')
check(release{view = 'apps', panel = true, id = 'tile', dx = 3} == 'activate', 'a press on a tile')
local none, why = release{view = 'apps', panel = true, id = 'tile', cancel = true}
check(none == nil and why == 'left target', 'left its target')
none, why = release{view = 'apps', panel = true}
check(none == nil and why == 'no target', 'no target')
none, why = release{view = 'apps', panel = true, id = 'tile', drag = true}
check(none == nil and why == 'drag', 'a drag that came back is no tap')
check(release{view = 'app', running = true} == 'app_tap', 'an app tap')
check(release{view = 'app', running = true, drag = true} == nil, 'an app drag is no tap')
check(release{view = 'app', running = true, drag = true, dx = -G.PAGE, dy = 8} == 'app_swipe', 'a sideways swipe across an app')
check(release{view = 'app', running = true, drag = true, dx = G.PAGE, dy = G.PAGE} == nil, 'a diagonal drag is no swipe')
check(release{view = 'app', running = true, drag = true, dx = G.PAGE - 1} == nil, 'nor a short one')
check(release{view = 'app', running = true, bottom = true} == nil, 'no app tap from a strip')
check(release{view = 'face'} == nil, 'Home without an app')
check(release{view = 'widget', panel = true, widget_edge = true, top = true, running = true} == nil, 'a widget rim is no tap')
check(G.dragged(24, 32) and not G.dragged(23, 32), 'DRAG px')

-- ---------------------------------------------------------------- tap or double tap
local kind, last = G.tap(nil, 1000, 100, 100)
check(kind == 'tap' and last.t == 1000, 'first tap')
check(G.tap(last, 1000 + G.DOUBLE_MS - 1, 100 + G.DOUBLE_PX, 100) == 'double_tap', 'soon and near: double')
check(G.tap(last, 1000 + G.DOUBLE_MS, 100, 100) == 'tap', 'too late')
check(G.tap(last, 1100, 100 + G.DOUBLE_PX + 1, 100) == 'tap', 'too far')
kind, last = G.tap(last, 1100, 101, 101)
check(kind == 'double_tap' and last == nil, 'a double tap starts afresh')
kind, last = G.tap(nil, 0xffffff00, 50, 50)
check(G.tap(last, 0x40, 50, 50) == 'double_tap', 'across the 32-bit clock wrap')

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
check(link('online', 'usb').stage == 'Mac via USB online', 'this Mac over USB')
check(link('finding', '', {}).stage == 'Looking for the Mac', 'no Cloud: this Mac on Wi-Fi')
check(link('offline', 'connection_lost', cloud, 3000).since == 3000 and G.signal(L) == 'reconnecting', 'lost')
check(link('offline', 'connection_lost', cloud, 4000).since == 3000, 'the same state keeps its start')
check(link('connecting', 'tiny-device-os.vercel.app').stage == 'Connecting to Cloud', 'connecting')
check(G.signal(link('offline', 'unregistered'))== 'error' and L.stage == 'Badge not registered', 'unregistered')
check(G.signal(link('finding', 'tiny-device-os.vercel.app')) == 'error', 'the error outlasts automatic retries')
check(L.failure == 'Badge not registered', 'the failure is kept while retrying')
check(G.signal(link('online', 'tiny-device-os.vercel.app')) == nil and L.failure == nil, 'online clears it')
check(link('offline', 'no_wifi', {status = 'joining'}).stage == 'Joining Wi-Fi', 'joining Wi-Fi')
check(link('offline', 'no_wifi', {waiting_ip = true}).stage == 'Getting IP address', 'DHCP')
check(link('offline', 'no_wifi', {status = 'searching', problem = 'sign_in'}).failure == 'Wi-Fi sign-in failed', 'Wi-Fi problem')
check(L.stage == 'Wi-Fi sign-in failed', 'the Wi-Fi problem, worded')
check(link('offline', 'impostor').stage == 'Server key mismatch', 'key mismatch')
check(link('offline', 'replaced').stage == 'Session replaced', 'replaced')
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

-- ---------------------------------------------------------------- the light: the wearer's, an app's (prefs.lua)
do
  local lit, kept = nil, {}
  local rt = {sys = function(op, v) if op == 'backlight' and v then lit = v end return lit end}
  store = {get = function(k) return kept[k] end, set = function(k, v) kept[k] = v end}
  local P = assert(load(read('badge_scripts/lib/prefs.lua'), 'prefs.lua'))(nil, rt)
  P.set_light(20)
  check(P.light() == 20 and kept.light == '20', 'the wearer\'s level, kept')
  P.app_light(45)
  check(P.light() == 45 and kept.light == '20', 'an app\'s wish shows, never kept')
  P.app_light(1)
  check(P.light() == 5, 'an app never takes the screen quite dark')
  P.app_light(nil)
  check(P.light() == 20, 'given back: the wearer\'s again')
  P.app_light(70) P.set_light(100)
  check(P.light() == 100, 'the wearer\'s choice wins over the app\'s')
  store = nil
end

-- ---------------------------------------------------------------- when the screen rests
local function rests(view, extra)
  local t = {view = view, widget = nil, captions_idle = true, idle_ms = 31000, rest_ms = 30000}
  for k, v in pairs(extra or {}) do t[k] = v end
  return G.rests(t)
end
for _, view in ipairs{'face', 'app', 'apps', 'settings', 'wifi'} do
  check(rests(view), 'unused for 30 s, it rests', view)                 -- a panel left open too
  check(not rests(view, {idle_ms = 29000}), 'used within 30 s, it stays lit', view)
end
check(not rests('question') and not rests('widget'), 'Jarvis\'s question or widget holds the screen')
check(not rests('face', {widget = true}), 'a widget shown holds the screen')
check(not rests('apps', {captions_idle = false}), 'a caption still showing holds the screen')
check(G.lively{phase = 'listening'} and G.lively{talking = true, phase = 'idle'}, 'talking and a voice turn are use')
check(G.lively{phase = 'idle', wifi_busy = true}, 'Wi-Fi work the wearer waits on is use')
check(not G.lively{phase = 'idle'}, 'an open panel by itself is not use')

-- ---------------------------------------------------------------- offering Wi-Fi when offline
local function offer(extra)
  local t = {link = 'offline', resting = false, offered = false, busy = false, wifi = 'searching', at = 100000}
  for k, v in pairs(extra or {}) do t[k] = v end
  return G.wifi_offer(t)
end
local o = offer()
check(o.since == 100000 and not o.offer, 'offline: the spell starts, nothing offered yet')
check(offer{since = 100000 - G.OFFER_MS}.offer, 'a minute offline, screen on: Wi-Fi is offered')
check(not offer{since = 100000 - G.OFFER_MS + 1}.offer, 'not before a minute')
o = offer{resting = true, since = 0}
check(not o.offer and o.since == nil, 'a resting screen is never woken, and resting time never counts')
check(not offer{since = 0, offered = true}.offer, 'once per offline spell')
check(offer{resting = true, offered = true}.offered, 'resting keeps the spell offered')
check(not offer{since = 0, busy = true}.offer, 'not over a panel or a library job')
check(not offer{since = 0, wifi = 'connected'}.offer and not offer{since = 0, wifi = 'joining'}.offer
  and not offer{since = 0, wifi = false}.offer, 'not while Wi-Fi is connected, joining or unknown')
o = offer{link = 'online', since = 0, offered = true}
check(o.since == nil and o.offered == false and not o.offer, 'online ends the spell')
check(not offer{link = 'pairing', since = 0}.offer, 'pairing is not offline')
-- The USB relay sleeps when the screen rests: woken a minute later, the badge is offline for a moment
-- only, while it reconnects.
o = offer{resting = true, since = 0}
o = offer{since = o.since, at = 100000 + 2000}
check(not o.offer and o.since == 100000 + 2000, 'woken after a rest, the minute starts again')


-- ---------------------------------------------------------------- Home's lines (badge_home)
local lines = G.home({{text = 'Water 3/8', rgb = 0x00ffff}, {text = 'Pills at 9 pm'}, {text = 'a third'}})
check(#lines == 2, 'two lines at most')
check(lines[1].rgb == 0x00ffff and lines[2].rgb == 0xffffff, 'a colour, or white')
check(#G.home({{text = 'two\nlines'}, {text = ''}, {text = ('x'):rep(G.HOME_BYTES + 1)}, 'junk'}) == 0, 'bad lines are left out')
check(G.home('junk') == nil, 'not a list: not lines')
check(#G.home({}) == 0, 'an empty list clears Home')
local saved = G.home_saved(lines)
check(saved == '00ffff Water 3/8\nffffff Pills at 9 pm', 'kept in the store as text')
local back = G.home_of(saved)
check(#back == 2 and back[1].text == 'Water 3/8' and back[2].rgb == 0xffffff, 'and read back after a restart')
check(#G.home_of(nil) == 0, 'nothing kept: no lines')
print('ok ' .. count)
