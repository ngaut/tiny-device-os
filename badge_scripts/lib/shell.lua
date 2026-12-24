-- Trusted system shell. App drawing and touch stay on their own layer.
-- Bottom opens Kept. Top opens quick controls. Only the key can stop the app.
-- Every frame builds one tree: the surface (Home's face, a panel, or the app's layer over it), then
-- its lines, the voice glow and the status pill; the scene repaints only what changed.
local rt = ...
local G = use 'gestures'
local C = use 'chrome'
local T=use 'lang'                       -- the words drawn here, in the wearer's language
local ui = use 'ui'
local library = use 'library'                    -- the wearer's apps (apps.lua draws them)
local prefs = use 'prefs'                        -- the wearer's settings: back in the kernel now
prefs.restore()
gfx.canvas(360)

-- Panels load on first use: the shell carries only what was opened since it started. Until then a
-- panel answers the shell's every-frame questions (is it showing? asking?) from idle, unloaded.
local function no() end
local function lazy(name, idle, ready)
  local panel = {}
  setmetatable(panel, {__index = function(_, k)
    if idle[k] ~= nil then return idle[k] end
    local m = use(name)
    setmetatable(panel, {__index = m})
    if ready then ready(m) end
    return m[k]
  end})
  return panel
end
local connection = G.unlinked(now())             -- the Jarvis link as the wearer is told it (G.link)
local apps = lazy('apps', {active = no, close = no})
local settings = lazy('settings', {active = no, close = no, link = no}, function(m) m.link(connection) end)
local widgets = lazy('widgets', {current = no, asking = no, alert = no, cancel = no, idle = no, covers = no, under = no,
  ringing = no, sounding = no, hush = no, unring = no})
local reminders = use 'reminders'                -- what the badge rings by itself, Jarvis out of reach
local captions = use 'captions'                  -- the lines of text over Home and over an app
local wifi = lazy('wifi', {active = no, busy = no, close = no})
C.prepare_voice() -- Warm the glow before listening. Standalone screens don't need it.
local DIM, RED, AMBER, CYAN = C.dim, C.danger, C.warn, C.accent
local TALK_MS = 250
local Z = C.zones                                -- the screen contract (ui.zones)
local TOP, BOTTOM = G.strips(Z)                  -- square y: the system strips begin above/below these

local link, detail, phase, heard = 'finding', '', 'idle', ''
local app = {running = false, screen = false, touch = false, frames = false}
local talking, layers = false, nil
local retry_until, interrupted
local owner, press, redraw

-- The kernel's frame rate (rt.sys('frame_rate')): 5 a second while nothing happens (the face library takes
-- about 60 ms a frame, so 30 a second would keep both CPUs busy and the badge warm).
-- Voice uses 8 Hz; moving panels use 30. Static Wi-Fi pages use the idle
-- cadence; their status poll is only 2 Hz.
-- The app's rate while it shows (the kernel stops its frames while the shell's layer hides it): 60 a second,
-- 15 behind a fully open panel (alive, little of it seen), none at rest (the screen is off). Its events,
-- timers and elapsed time go on regardless.
local FPS_IDLE, FPS_LIVE, FPS_VOICE, fps_now = 5, 30, 8, nil
local APP_FPS, APP_FPS_BEHIND, app_fps_now = 60, 15, nil
local app_behind, app_resting = false, false
local function frame_rate(fps)
  fps = fps or fps_now
  if not fps then return end
  local a = app_resting and 0 or app_behind and APP_FPS_BEHIND or APP_FPS
  if fps ~= fps_now or a ~= app_fps_now then fps_now, app_fps_now = fps, a rt.sys('frame_rate', fps, a) end
end

-- Idle standby turns the screen and unused motion sensor off. Native wake-word
-- detection keeps the microphone running. Touch, the key or Jarvis restores the screen.
local REST_MS, last_use, resting = 30000, now(), rt.sys('backlight')==0
if not resting then rt.sys('backlight', prefs.light()) end
-- Native state replay finishes with the initial app snapshot. It restores
-- content after a UI reload; it must not count as an interaction and wake us.
local restoring_sleep=resting
local manual_standby
-- gestures.lua's detector on the kernel's motion events (sys('sensors') asks for them while awake).
local detector, motion_at = G.new(), nil
rt.on('motion', function(p, r, az, gx, gy, gz, still)
  local t = now()
  local dt = motion_at and math.min(0.25, (t - motion_at) / 1000) or 0.04
  motion_at = t
  local name = detector:update(p, r, az, gx, gy, gz, still, dt, t)
  if name then last_use = t rt.sys('gesture', name) end
end)
-- The motion sensor and microphone while awake. Motion events (gestures.lua): 25 a second while the badge
-- moves (a shake swings 3-5 times a second), 5 while it is still (a held tilt needs only its time).
local MOTION_MOVING_MS, MOTION_STILL_MS = 40, 200
local function sensors(on) rt.sys('sensors', on, on, MOTION_MOVING_MS, MOTION_STILL_MS) end
local function rest(on)
  if on == resting then return end
  resting = on
  -- (the Mac's USB relay sleeps and wakes on these two lines: usb_bridge.RestGate)
  if on then rt.sys('backlight',0) print('standby: screen off')
  else rt.sys('backlight', prefs.light()) print('standby: screen on') end
  sensors(not on)
  app_resting = on
  frame_rate(on and 0 or FPS_IDLE)
end
-- Woken by the wearer's hand (a touch, the key) after this long unused, the badge tells Jarvis
-- (initiative.py): the model may have something worth saying as they pick it up.
local BACK_MS = 2 * 3600 * 1000
local function used(interaction, by_hand)
  if restoring_sleep and not interaction then return end
  if interaction then restoring_sleep=false end
  manual_standby=false
  local away = now() - last_use
  last_use = now()
  if resting then
    rest(false)
    if by_hand and away >= BACK_MS then rt.send('back', {away_min = away // 60000}) end
  end
end

local function talk(on)
  if on == talking then return end
  if on then
    heard,retry_until='',nil
    if link~='online' then
      interrupted,retry_until=false,now()+7000
      return
    end
  end
  talking = on
  if on then frame_rate(FPS_LIVE) end
  rt.sys('talk', on)
end

-- ------------------------------------------------------------------ the face
-- Home's face: the built-in one, or as Jarvis restyled it (badge_face: a facekit spec, kept in the
-- shell's store). A face of the wearer's own is an app like any other (facekit is there for apps too).
local facekit = use 'facekit'
local made_ok, made_face = pcall(facekit.new, facekit.unpack(store.get('face')) or {})
local face = made_ok and made_face or facekit.new {}        -- (a kept face that fails: the built-in one)
-- The face's canvas keeps its rev while the face would draw the same (face.still): the kernel then
-- skips its drawing, most of a frame's cost on Home. A new face draws afresh (face_key nil).
local face_rev, face_key = 0, nil

-- The mood Jarvis gave its reply (shell_msg {mood}): shown while it speaks and SAID_MS after.
local said, said_until, SAID_MS = nil, nil, 5000

local function mood()
  if link == 'pairing' then return 'neutral' end
  if link ~= 'online' then return link == 'offline' and 'sad' or 'sleepy' end
  if talking or phase == 'listening' then return 'surprised' end
  if phase == 'thinking' then return 'thinking' end
  if said and (phase == 'speaking' or now() < (said_until or 0)) then return said end
  return 'neutral'
end

-- ------------------------------------------------------------------ what this layer draws
local stage,route='Finding Jarvis','Cloud'

-- A timer or counter line over a full-screen app: it has no free rim, so the
-- line takes the status pill. A square app shows it in the rim above the square.
local function full_line(v)
  return v=='app' and app.canvas==360 and widgets.current() or nil
end
local KEY = 0xff00ff                             -- the shell layer's transparent colour over an app

-- Offset is in physical display pixels. Lua arbitrates gestures and the
-- kernel translates the shell layer without redrawing or reloading the app.
local offset,settle
local function shift(y)
  if y~=offset then
    if y==nil then rt.sys('panel',false) layers=nil
    else rt.sys('panel',y) end
    offset=y
    app_behind = y==0                            -- the panel fully open over the app
    frame_rate()
  end
end
local function end_slide(view,opened)
  settle=nil
  if opened then shift(0)
  else
    if view=='apps' then apps.close() else settings.close() end
    shift(nil)
  end
end
local function animate()
  local a=settle
  if not a then return end
  local y=G.settle(a,now())
  if y then shift(y) else end_slide(a.view,a.opened) end
end
local function cancel_press()
  C.release()
  if settle then end_slide(settle.view,settle.opened) end
  if press and press.sliding then end_slide(press.owner,press.closing) end
  if press and press.app then rt.sys('app_touch',false,press.x0,press.y0,true) end
  press=nil
end

local function surface()
  if widgets.ringing() then return 'bell' end
  if widgets.asking() then return 'question' end
  if wifi.active() then return 'wifi' end
  if settings.active() then return 'settings' end
  if apps.active() then return 'apps' end
  if app.screen and not widgets.covers() then return 'app' end
  if widgets.current() then return 'widget' end
  return 'face'
end

-- Home's lines (badge_home): kept in the shell's store, drawn above the face. A new one never wakes
-- the screen: it shows the next time Home does.
local home_lines = G.home_of(store.get('home')) or {}
local function ring(e)
  used(true)
  cancel_press()
  widgets.ring(e)
  redraw()
end
rt.on('message',function(d)
  -- The next reminders (they never wake the screen: reminders.lua rings them when due), and one whose
  -- turn failed before Jarvis said anything: the badge rings it.
  if type(d)=='table' and type(d.reminders)=='table' then reminders.take(d) return end
  if type(d)=='table' and type(d.ring)=='table' and type(d.ring.words)=='string' then ring(d.ring) return end
  if type(d)=='table' and d.home~=nil and next(d)=='home' and next(d,'home')==nil then
    local lines = G.home(d.home)
    if lines then
      home_lines = lines
      store.set('home', lines[1] and G.home_saved(lines) or nil)
      redraw()
    end
    return
  end
  if type(d)=='table' and type(d.mood)=='string' then said, said_until = d.mood, nil return end
  if type(d)=='table' and d.face~=nil and next(d)=='face' and next(d,'face')==nil then   -- badge_face
    local spec = type(d.face)=='table' and d.face or nil
    local ok, made = pcall(facekit.new, spec or {})
    if ok then
      face, face_key = made, nil
      store.set('face', spec and facekit.pack(spec) or nil)
      print('face: ' .. (spec and 'restyled by Jarvis' or 'the built-in one'))
      redraw()
    else print('face: refused: ' .. tostring(made)) end
    return
  end
  if type(d)=='table' and type(d.words)=='table' then   -- the system's words in the wearer's language
    local took = T.take(d.words)
    print(('words: %s %s'):format(tostring(d.words.lang), took and 'kept' or 'refused (not the language in use)'))
    if took then redraw() end
    return
  end
  used(true)
  if type(d)=='table' and type(d.caption)=='string' then   -- Jarvis at work (writing an app): "" ends it
    if d.caption=='' then captions.drop() else captions.say(d.caption,CYAN,60000) end
    redraw()
  end
  if type(d)=='table' and type(d.widget)=='table' then
    if d.widget.kind=='ask' or widgets.asking() then cancel_press() end
    widgets.open(d.widget,phase=='idle')
    redraw()
  end
end)
rt.on('navigation',function()
  used(true)
  cancel_press()
  widgets.unring()
  widgets.cancel()
  apps.close()
  settings.close()
  wifi.close()
  captions.say(T'Home',DIM,1500)
  redraw()
end)

-- ------------------------------------------------------------------ the kernel's events
rt.on('link', function(state, why)
  -- Repeated status is not interaction.
  if state=='offline' and link==state and detail==(why or '') then return end
  if state~='online' and (talking or phase~='idle' or widgets.asking()) then
    interrupted,retry_until=true,now()+7000
    print('voice: connection interrupted')
  elseif state=='online' and retry_until and interrupted~=nil then
    -- Hide the error after 7s, but remember the interrupted request for
    -- up to a minute. A background reconnect never wakes the display.
    retry_until=now()<retry_until+53000 and now()+5000 or nil
    interrupted=nil
  end
  link, detail = state, why or ''
  connection = G.link(connection, link, detail, rt.sys('wifi') or {}, now())
  stage, route = connection.stage, connection.route
  settings.link(connection)
  if state~='online' and widgets.asking() then widgets.cancel('offline') end
  if (library.active() or 0)>0 then captions.drop()
  elseif state == 'online' then
    captions.say(T(rt.sys('wake_word') and 'Say "Jarvis"' or route..' connected'), CYAN, 4000)
  else
    captions.say(T(stage),state=='offline' and RED or AMBER,nil,true)
  end
  if state == 'online' then
    rt.send('language', {lang = T.code(), words = T.have()})   -- (a Jarvis started since learns it)
    reminders.online()
  end
  if state ~= 'online' then phase='idle' talk(false) end
end)

rt.on('standby',function()
  if phase=='idle' and not talking then manual_standby=true rest(true) end
end)

rt.on('voice_wake',function(online)
  local received=now()
  used(true)
  widgets.unring()
  heard,retry_until='',nil
  if online then
    phase='listening' frame_rate(FPS_VOICE)
    captions.say(T'Listening',DIM,3000)
  else
    interrupted,retry_until=false,now()+7000
  end
  redraw()
  if online then print('voice: local Listening frame submitted; render_ms='..(now()-received)) end
end)

-- After a reply that waits for an answer the badge listens a few seconds without the name (wake_follow.h): say so.
rt.on('voice_follow',function(open)
  if open and phase=='idle' and link=='online' then used() captions.say(T'Go on', DIM, 5000)
  elseif not open and phase=='idle' then captions.fade(600) end
  redraw()
end)

rt.on('phase', function(p)
  -- An idle notification during reconnect is not a voice interaction.
  if p~='idle' or phase~='idle' then used() end
  if p~='idle' then widgets.hush() end
  if p ~= 'idle' then frame_rate(FPS_LIVE) end
  phase = p
  if link ~= 'online' then return end
  if p ~= 'idle' and p ~= 'speaking' then said = nil end              -- (a new turn: its own face)
  if p == 'idle' and said then said_until = now() + SAID_MS end
  if p == 'listening' then heard,retry_until='',nil captions.say(T'Listening', DIM)
  elseif p == 'thinking' then captions.say(heard ~= '' and heard or T'Thinking', DIM, 6000)
  elseif p == 'idle' then
    captions.fade(1500)
    widgets.idle()
  end
end)

rt.on('text', function(kind, text)
  if kind == 'transcript' then
    heard = text or ''
    -- It can land after 'thinking' began: show what was heard, not "Thinking".
    if phase == 'thinking' and heard ~= '' then captions.say(heard, DIM, 6000) end
  elseif kind == 'reply' and phase ~= 'idle' and text and text ~= '' then
    captions.say(text, C.ink, 8000)           -- what Jarvis says, readable with the sound off
  end
end)
rt.on('app_show', function(text, ms, rgb)
  used()
  captions.show(text, ms, rgb)
end)
-- The app's brightness(): lit at once unless the screen rests (then it lights at it on waking).
rt.on('app_light', function(pct)
  prefs.app_light(pct)
  if not resting then rt.sys('backlight', prefs.light()) end
end)
rt.on('app', function(st)
  if restoring_sleep then restoring_sleep=false else used() end
  -- An app taking the screen takes it from an answer shown before it (that answer becomes a line).
  if st.screen and not app.screen then widgets.under() end
  app = st
end)

-- ------------------------------------------------------------------ a finger on the screen
local last_tap
local function system_view(v)
  return v=='apps' or v=='settings' or v=='wifi' or v=='question' or v=='widget' or v=='bell'
end

-- Home and an app give their top and bottom rims to the same system panels.
local function shared_rim(a,b)
  return (a=='face' or a=='app') and (b=='face' or b=='app')
end

local function activate(v,id,held)
  if v=='apps' then apps.tap(id,held)
  elseif v=='settings' then
    local action=settings.tap(id)
    if action=='wifi' or action=='saved' then wifi.open(action)
    elseif action=='apps' then apps.open(true) end
  elseif v=='wifi' then wifi.activate(id)
  else widgets.tap(id) end
end

local function capture(x,y,at)
  if settle then
    -- Accept the next tap as soon as the visible and resting targets
    -- agree. Never retarget a press onto another row or the app below.
    local a=settle
    if a.opened then
      local visible=C.hit(x,y-offset)
      animate()
      if settle then
        if not visible or C.hit(x,y)~=visible then print("Touch: panel moving") return end
        end_slide(a.view,true)
      end
    else                                         -- a panel on its way out: finish it now and let the
      animate()                                  -- finger through (a phone never drops a touch for an
      if settle then end_slide(a.view,false) end -- animation)
    end
    redraw()
  end
  cancel_press()
  local v=surface()
  if not owner then redraw() end
  if owner~=v then
    local rim=(y<TOP or y>=BOTTOM) and shared_rim(owner,v)
    redraw()
    if not rim or owner~=v then print("Touch: screen changed") return end
  end
  local r=G.route(Z,{view=v,panel=system_view(v),canvas=app.canvas,touch=app.touch,x=x,y=y})
  local p={owner=v,x0=x,y0=y,t0=at,top=r.top,bottom=r.bottom,own=r.own,widget_edge=r.widget_edge,dir=r.dir,app=r.app}
  press=p
  if r.panel then
    p.id,p.epoch=C.capture(x,y)
    if v=='apps' and apps.is_grid() then p.dir=1
    elseif v=='settings' and settings.is_quick() then p.dir=-1 end
    p.closing=p.dir~=nil
    return
  end
  if p.app then rt.sys('app_touch',true,x,y) end

end

-- Whether a press becomes a pull, how far the panel follows and whether it
-- settles open are gestures.lua's (G.pull, G.drag_offset, G.settles_open).
local function slide(p,dx,dy,release,at)
  if not p.dir then return false end
  local distance=G.travel(p.dir,dy,Z.size)
  p.samples=p.samples or {}                      -- for the release's speed (a flick commits)
  p.samples[#p.samples+1]={at or now(),dy}
  if #p.samples>8 then table.remove(p.samples,1) end
  if not p.sliding then
    local held=p.closing and p.id
    local what=G.pull{dir=p.dir,closing=p.closing,held=held,dx=dx,dy=dy,size=Z.size,
      retained=held and C.retains(p.id,p.epoch,p.x0+dx,p.y0+dy)}
    if what=='sideways' then p.dir=nil end
    if what~='pull' then return false end
    local current=surface()
    if p.owner~=current and not shared_rim(p.owner,current) then cancel_press() return true end
    p.sliding,p.peak=true,0
    if p.app then rt.sys('app_touch',false,p.x0,p.y0,true) p.app=false end
    C.release()
    frame_rate(FPS_LIVE)
    if not p.closing then
      p.owner=p.dir<0 and 'apps' or 'settings'
      shift(-Z.size*p.dir)
      if p.owner=='apps' then apps.open(true) else settings.quick() end
      redraw()
    end
  end
  p.peak=math.max(p.peak,distance)
  local hidden=G.hidden(p.owner,Z.size)
  shift(G.drag_offset(p.dir,p.closing,hidden,distance))
  if release then
    local opened=G.settles_open(p.closing,distance,p.peak,G.speed(p.samples,p.dir))
    press=nil
    settle={view=p.owner,opened=opened,start=now(),from=offset,to=opened and 0 or hidden}
    if settle.to==offset then end_slide(p.owner,opened) end
    redraw()
  end
  return true
end

rt.on('finger',function(state,x,y,at)
  local dark=resting or manual_standby
  used(true, true)
  widgets.hush()
  -- The touch that wakes a dark screen only wakes it, as on a phone: nobody saw what it would press.
  -- Whatever the finger does while dark ends any press (one the screen went dark under never got its
  -- release, and a finger still down reaches here as its move).
  if dark then cancel_press() return end
  if state=='down' then capture(x,y,at) return end
  local p=press
  if not p then return end
  if state~='move' and state~='up' then cancel_press() redraw() return end
  local dx,dy=x-p.x0,y-p.y0
  if slide(p,dx,dy,state=='up',at) then return end
  if G.dragged(dx,dy) then p.drag=true end
  if p.epoch then
    local id,epoch=C.hit(x,y)
    -- Leaving into empty space only disarms the press until it returns.
    -- Crossing another control or changing screens cancels it permanently.
    if epoch~=p.epoch or (id and id~=p.id) then p.cancel=true end
    if state=='up' and not C.retains(p.id,p.epoch,x,y) then p.cancel=true end
  end
  if state=='move' then
    if p.app then rt.sys('app_touch',true,x,y) end
    return
  end
  press=nil
  C.release()
  if p.app then
    if p.owner==surface() then rt.sys('app_touch',false,x,y)
    else rt.sys('app_touch',false,x,y,true) end
  end
  local v,held=p.owner,(at-p.t0)&0xffffffff
  local delay=(now()-at)&0xffffffff
  if delay>=100 then print("Touch: delayed",v,delay) end
  if v~=surface() then return end
  local panel=system_view(v) and not p.widget_edge
  if panel then
    local _,epoch=C.hit(x,y)
    if epoch~=p.epoch then print("Touch: layout changed",v) return end
    if v=='apps' and apps.trace_dialog then apps.trace_dialog(p,x,y) end
  end
  -- What a release does is gestures.lua's G.release (host-tested); the shell only carries it out.
  local action,why=G.release{view=v,panel=system_view(v),widget_edge=p.widget_edge,top=p.top,bottom=p.bottom,own=p.own,
    dx=dx,dy=dy,drag=p.drag,id=p.id,cancel=p.cancel,running=app.running}
  if action=='close' then
    if v=='apps' then apps.close()
    elseif v=='settings' then settings.close()
    elseif v=='wifi' then wifi.close() settings.close()
    elseif v=='question' then widgets.cancel()
    else widgets.tap('dismiss') end
  elseif action=='page' then apps.swipe(dx)
  elseif action=='app_swipe' then rt.sys('gesture',dx<0 and 'swipe_left' or 'swipe_right',true)   -- (the app's alone)
  elseif action=='activate' then activate(v,p.id,held)
  elseif action=='app_tap' then
    -- A deliberate stationary press still activates on release.
    local kind
    kind,last_tap=G.tap(last_tap,at,p.x0,p.y0)
    rt.sys('app_tap',kind,p.x0,p.y0)
  elseif panel then print("Touch:",v,why,p.x0,p.y0,x,y,held) end
  redraw()
end)

-- ------------------------------------------------------------------ the power key
-- Held: talk to Jarvis. Pressed once: the screen sleeps (unless that press woke it); twice: Home.
-- Three presses turn the badge off: that one is the kernel's (kernel.c), so it works whatever the
-- shell does. The kernel debounces; a press here is its release within TALK_MS.
local CLICK_GAP_MS = 400                         -- presses closer than this make one gesture
local key = {clicks = 0}
rt.on('key', function(state, ms)
  if state == 'down' then
    if key.clicks == 0 then key.woke = resting or widgets.ringing() end   -- (before used() wakes the screen)
    widgets.unring()
    if key.gap then rt.cancel(key.gap) key.gap = nil end
  end
  used(true, true)
  if state == 'down' then
    key.talk_t = rt.after(TALK_MS, function()
      key.talk_t = nil
      if rt.sys('input').key then cancel_press() key.talk = true talk(true) redraw() end
    end)
    return
  end
  if key.talk_t then rt.cancel(key.talk_t) key.talk_t = nil end
  if key.talk then key.talk = false talk(false) end
  if ms >= TALK_MS then key.clicks = 0 return end
  key.clicks = key.clicks + 1
  key.gap = rt.after(CLICK_GAP_MS, function()
    key.gap = nil
    local n = key.clicks
    key.clicks = 0
    if n == 2 then rt.sys('home')
    elseif n == 1 and not key.woke then rt.sys('power', 'sleep') end
  end)
end)

-- ------------------------------------------------------------------ gestures (awake: see rest())
sensors(not resting)

-- ------------------------------------------------------------------ offline without Wi-Fi: its screen
local offline_since, offered
rt.every(5000, function()
  local s = link ~= 'online' and link ~= 'pairing' and not resting and rt.sys('wifi')
  local o = G.wifi_offer{link = link, resting = resting, since = offline_since, offered = offered, at = now(),
    busy = system_view(surface()) or (library.active() or 0)>0 or wifi.active(),
    wifi = type(s) == 'table' and s.status or nil}
  offline_since, offered = o.since, o.offered
  if o.offer then
    used()                                           -- (the screen is on: it stays lit for the panel)
    wifi.open()
  end
end)

-- ------------------------------------------------------------------ the frame
local st = {mood = 'neutral', phase = 'idle', level = 0, t = 0}
local function lively()
  return G.lively{talking = talking, phase = phase, wifi_busy = wifi.busy()}
end
-- Home: the face (a canvas node, drawn again every frame it moves) and the lines under it.
local frames = 0
local function face_frame(dt,m)
  st.mood, st.phase, st.level, st.t, st.dt = m, phase, voice_level(), now(), dt or 33
  frames = frames + 1
  local key = face.still and face.still(st)
  if not key or key ~= face_key then face_rev = face_rev + 1 end
  face_key = key
  C.add(ui.canvas{x = 60, y = 60, w = 240, h = 240, rev = face_rev, draw = function() face.draw(st, st.dt) end})
  for i, l in ipairs(home_lines) do C.label(120, 14 + (i - 1) * 24, l.text, l.rgb, i == 1 and 20 or 16, 220) end
  captions.face(stage)
end

local function draw_frame(dt)
  if manual_standby or resting then return end
  animate()
  captions.tick()
  local v=surface()
  local voice_state=talking and 'listening' or phase~='idle' and phase or nil
  local retry=retry_until and now()<retry_until and not voice_state and
    (link=='online' and 'Ask again' or interrupted and 'Link lost' or 'Offline')
  local line=full_line(v)
  local status=G.status{view=v,panel=system_view(v),voice=voice_state,retry=retry,link=G.signal(connection),
    why=link=='offline' and detail=='no_wifi' and 'No Wi-Fi' or nil,
    alert=widgets.alert(),line=line and widgets.line(line)}
  local flag=(status.ring or status.pill) and (status.ring or '')..'|'..(status.pill or '') or nil
  if v~=owner then
    -- A rim drag opens the same panel over Home and over an app. It owns
    -- no button or app contact when the first app frame arrives mid-drag.
    if press and press.dir and not press.sliding and not press.closing
       and shared_rim(press.owner,v) then
      press.owner=v
    elseif press and not press.talk and not (press.sliding and press.owner==v) then cancel_press() end
    C.begin(v)
    ui.forget()
    owner=v
    last_tap=nil
  end
  if v=='apps' or v=='settings' or v=='wifi' then
    if not offset then shift(0) end
  elseif offset and v~='question' then shift(nil) end
  local want='shell'
  if v=='app' then want=(captions.any() or widgets.current() or flag) and 'app+shell' or 'app' end
  if want~=layers then layers=want rt.sys('layers',want) end
  if lively() then used() end
  if G.rests{view = v, widget = widgets.current() or widgets.sounding(), captions_idle = captions.idle(), idle_ms = now() - last_use,
             rest_ms = REST_MS} then
    rest(true)
    return
  end
  frame_rate((settle or (press and press.sliding) or (v=='apps' and apps.fast()))
    and FPS_LIVE or voice_state and FPS_VOICE or FPS_IDLE)
  if v=='apps' then
    apps.update()
    if not apps.active() then
      wifi.close()
      captions.clear()
      return draw_frame(dt)
    end
  end
  local nodes=C.build(function()
    local panel=v=='apps' and apps.view() or v=='settings' and settings.view() or v=='wifi' and wifi.view()
      or (v=='question' or v=='widget' or v=='bell') and widgets.view()
    if panel then for _,n in ipairs(panel) do C.add(n) end
    elseif v=='app' then
      local w=app.canvas~=360 and widgets.current()
      captions.overlay(w and widgets.line(w),w and w.color,voice_state)
    else face_frame(dt,mood()) end
    -- What shows where is gestures.lua's G.status (host-tested): lasting status never covers an app.
    if status.ring then C.voice_ring(status.ring,now()) end
    if status.pill then
      C.indicator(status.pill,status.tone=='line' and (line.color or CYAN) or C[status.tone])
    end
  end)
  nodes.w,nodes.h=360,360
  ui.show(ui.group(nodes),v=='app' and KEY or v=='face' and face.background() or C.bg)
end
redraw=draw_frame
rt.on('frame',redraw)
reminders.start{online = function() return link=='online' end, idle = function() return phase=='idle' and not talking end,
  ring = ring}
app_resting = resting
frame_rate(resting and 0 or FPS_LIVE)

do                                               -- a hotspot left on by the shell before this one
  local s = rt.sys('wifi')
  if type(s) == 'table' and s.setup then wifi.phone() end
end

rt.send('shell_started', {lang = T.code(), words = T.have()})          -- Jarvis puts back the widget it showed; speaks the language
