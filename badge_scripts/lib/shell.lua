-- Trusted system shell. App drawing and touch stay on their own layer.
-- Bottom opens Kept. Top opens quick controls. Only the key can stop the app.
local ui, G = use 'ui', use 'gestures'
local C = use 'chrome'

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
local say_caption
local apps = lazy('apps', {active = no, close = no})
local settings = lazy('settings', {active = no, close = no, link = no}, function(m) m.link(connection) end)
local widgets = lazy('widgets', {current = no, asking = no, alert = no, cancel = no, idle = no})
local wifi = lazy('wifi', {active = no, close = no}, function(m) m.setup(say_caption) end)
-- This UI's Kept (apps.lua, loaded on first open) reviews app updates: say so at start, not on open.
sys('catalog', 'supports_updates')
C.prepare_voice() -- Warm the glow before listening. Standalone screens don't need it.
local DIM, RED, AMBER, CYAN, WHITE, KEY = C.dim, C.danger, C.warn, C.accent, C.ink, 0xff00ff
local TALK_MS, DOUBLE_MS, SWIPE_PX = 250, 400, 50
local Z = C.zones                                -- the screen contract (display.lua)
local TOP, BOTTOM = G.strips(Z)                  -- square y: the system strips begin above/below these

local link, detail, phase, heard = 'finding', '', 'idle', ''
local jarvis_mood, app_mood, flash_mood, flash_until, mood_told = 'neutral', nil, nil, 0, nil
local app = {running = false, screen = false, touch = false, frames = false}
local app_line                                   -- the app's show(): {text, rgb, until}
local caption                                    -- {text, rgb, until | nil}
local talking, layers = false, nil
local retry_until, interrupted
local owner, indicator, press, redraw
local overlay_drawn                              -- what the overlay shows now (redrawn when it changes)

function say_caption(text, rgb, ms) caption = {text = text, rgb = rgb or DIM, ['until'] = ms and now() + ms} end

-- The kernel's frame rate (sys('frame_rate')): 5 a second while nothing happens (the face library takes
-- about 60 ms a frame: at 30 a second, both CPUs were 80% busy and the badge warm).
-- Voice uses 8 Hz; moving panels use 30. Static Wi-Fi pages use the idle
-- cadence; their status poll is only 2 Hz. App frames keep their own clock.
local FPS_IDLE, FPS_LIVE, FPS_VOICE, fps_now = 5, 30, 8, nil
local function frame_rate(fps)
  if fps ~= fps_now then fps_now = fps sys('frame_rate', fps) end
end

-- Idle standby turns the screen and unused motion sensor off. Native wake-word
-- detection keeps the microphone running. Touch, the key or Jarvis restores the screen.
local REST_MS, last_use, resting = 30000, now(), sys('backlight')==0
-- Native state replay finishes with the initial app snapshot. It restores
-- content after a UI reload; it must not count as an interaction and wake us.
local restoring_sleep=resting
local gest_timer,manual_standby
local function gestures(on)                      -- gestures.lua's detector on the motion sensor, 50 a second
  if on and not gest_timer then
    local d = G.new()
    gest_timer = every(20, function()
      local p, r, _, gx, gy, gz, _, _, az, still = imu()
      if not p then return end
      local name = d:update(p, r, az, gx, gy, gz, still, 0.02, now())
      if name then last_use = now() sys('gesture', name) end
    end)
  elseif not on and gest_timer then
    cancel(gest_timer)
    gest_timer = nil
  end
end
local function rest(on)
  if on == resting then return end
  resting = on
  if on then sys('backlight',0) print('standby: screen off')
  else brightness() end                       -- native saved brightness survives Lua replacement
  sys('sensors', not on, not on)                 -- (imu, mic)
  gestures(not on)
  frame_rate(on and 0 or FPS_IDLE)
end
local function used(interaction)
  if restoring_sleep and not interaction then return end
  if interaction then restoring_sleep=false end
  manual_standby=false
  last_use = now()
  if resting then rest(false) end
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
  sys('talk', on)
end

-- ------------------------------------------------------------------ the face style
local default                                    -- the built-in face: made only when no style draws
local function builtin() default = default or use('facekit').new {} return default end
local style, tries, tried, told = nil, 0, 0, true
do
  local ok, s = pcall(use, 'face')
  if ok and type(s) == 'table' and type(s.draw) == 'function' then
    style, tried, told = s, 0, false
    tries = s.kit and 8 or 32                     -- every mood once (a facekit style), else in every phase
  else
    if not ok and not tostring(s):find('no library', 1, true) then send('face_error', tostring(s)) end
    style = builtin()
  end
end
local MOODS = {'neutral', 'happy', 'sad', 'angry', 'surprised', 'sleepy', 'thinking', 'love'}
local PHASES = {'idle', 'listening', 'thinking', 'speaking'}

local function mood()
  if link == 'pairing' then return 'neutral' end
  if link ~= 'online' then return link == 'offline' and 'sad' or 'sleepy' end
  if talking or phase == 'listening' then return 'surprised' end
  if phase == 'thinking' then return 'thinking' end
  if flash_mood and now() < flash_until then return flash_mood end
  return app_mood or jarvis_mood
end

-- ------------------------------------------------------------------ what this layer draws
local function text_line(text, y, rgb, size)
  C.label(120,y,text,rgb,size,238)
end

local stage,route='Finding Jarvis','Cloud'
local function lines_over_face()
  if caption and caption['until'] and now() > caption['until'] then caption = nil end
  if caption and caption.status then
    C.box(4,165,232,48,C.bg)
    C.label(120,170,stage,caption.rgb,16,224)
    C.label(120,191,'Swipe down for controls',DIM,16,224)
  elseif caption then C.label(120,192,caption.text,caption.rgb,16,236) end
  if app_line then text_line(app_line.text, 136, app_line.rgb, 32) end
end

-- A timer or counter line over a full-screen app: it has no free rim, so the
-- line takes the status pill. A square app shows it in the rim above the square.
local function full_line(v)
  return v=='app' and app.canvas==360 and widgets.current() or nil
end

-- Text over an app sits on a solid backing. Drawn straight onto the shell
-- layer's key colour, its anti-aliased edges would show as a magenta fringe,
-- and an app's own colours could hide it.
local function over_line(cx,y,text,rgb,size,width)
  size=size or 16
  local s=C.fit(text,size,width)
  local w=math.min(width,gfx.text(0,-400,s,0,size))
  C.box(cx-w//2-8,y-3,w+16,size+6,C.bg,(size+6)//2)
  C.label(cx,y,s,rgb,size,width)
end

local function overlay()                         -- over the app: only the lines it needs
  local w=app.canvas~=360 and widgets.current()
  local note=caption and not caption.voice and caption
  local key = (app_line and app_line.text or '') .. '|' .. (w and ui.line(w) or '') .. '|' .. (note and note.text or '')
  if key == overlay_drawn then return end
  overlay_drawn = key
  gfx.clear(KEY)
  if app_line then over_line(120, 136, app_line.text, app_line.rgb, 32, 222) end
  if w then                                      -- above the square, below the status pill
    gfx.canvas(360)
    over_line(180, Z.status + 2, ui.line(w), w.color or CYAN, 16, 176)
    gfx.canvas(240)
  end
  if note then over_line(120, 192, note.text, note.rgb, 16, 222) end
  gfx.present()
end

-- Offset is in physical display pixels. Lua arbitrates gestures and the
-- kernel translates the shell layer without redrawing or reloading the app.
local offset,settle
local function shift(y)
  if y~=offset then
    if y==nil then sys('panel',false) layers=nil
    else sys('panel',y) end
    offset=y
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
  local t=math.min(1,(now()-a.start)/140)
  if t>=1 then end_slide(a.view,a.opened)
  else shift(math.floor(a.to+(a.from-a.to)*(1-t)^2+0.5)) end
end
local function cancel_press()
  C.release()
  if settle then end_slide(settle.view,settle.opened) end
  if press and press.sliding then end_slide(press.owner,press.closing) end
  if press and press.app then sys('app_touch',false,press.x0,press.y0,true) end
  press=nil
end

local function surface()
  if widgets.asking() then return 'question' end
  if wifi.active() then return 'wifi' end
  if settings.active() then return 'settings' end
  if apps.active() then return 'apps' end
  if app.screen then return 'app' end
  if widgets.current() then return 'widget' end
  return 'face'
end

on('message',function(d)
  used(true)
  if type(d)=='table' and type(d.widget)=='table' then
    if d.widget.kind=='ask' or widgets.asking() then cancel_press() end
    widgets.open(d.widget,phase=='idle')
    redraw()
  end
end)
on('navigation',function()
  used(true)
  cancel_press()
  widgets.cancel()
  apps.close()
  settings.close()
  wifi.close()
  say_caption('Home',DIM,1500)
  redraw()
end)

-- ------------------------------------------------------------------ the kernel's events
on('link', function(state, why)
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
  connection = G.link(connection, link, detail, sys('wifi') or {}, now())
  stage, route = connection.stage, connection.route
  settings.link(connection)
  if state~='online' and widgets.asking() then widgets.cancel('offline') end
  if (sys('catalog','active') or 0)>0 then caption=nil
  elseif state == 'online' then
    say_caption(sys('wake_word') and 'Say "Jarvis"' or route..' connected', CYAN, 4000)
  else
    say_caption(stage,state=='offline' and RED or AMBER)
    caption.status=true
  end
  if state ~= 'online' then phase='idle' talk(false) end
end)

on('standby',function()
  if phase=='idle' and not talking then manual_standby=true rest(true) end
end)

on('voice_wake',function(online)
  local received=now()
  used(true)
  heard,retry_until='',nil
  if online then
    phase='listening' frame_rate(FPS_VOICE)
    say_caption('Listening',DIM,3000)
    caption.voice=true
  else
    interrupted,retry_until=false,now()+7000
  end
  redraw()
  if online then print('voice: local Listening frame submitted; render_ms='..(now()-received)) end
end)

on('phase', function(p)
  -- An idle notification during reconnect is not a voice interaction.
  if p~='idle' or phase~='idle' then used() end
  if p ~= 'idle' then frame_rate(FPS_LIVE) end
  phase = p
  if link ~= 'online' then return end
  if p == 'listening' then heard,retry_until='',nil say_caption('Listening', DIM)
  elseif p == 'thinking' then say_caption(heard ~= '' and heard or 'Thinking', DIM, 6000)
  elseif p == 'idle' then
    if caption then caption['until'] = now() + 1500 end
    widgets.idle()
  end
  if caption and p~='idle' then caption.voice=true end
end)

on('text', function(kind, text) if kind == 'transcript' then heard = text or '' end end)
on('jarvis_face', function(m) used() jarvis_mood = m or 'neutral' end)
on('app_face', function(m) used() app_mood = m end)
on('app_show', function(text, ms, rgb)
  used()
  app_line = text and {text = text, rgb = rgb or WHITE, ['until'] = ms and ms > 0 and now() + ms or nil} or nil
end)
on('app', function(st)
  if restoring_sleep then restoring_sleep=false else used() end
  app = st
  if not st.screen then overlay_drawn = nil end
end)

-- ------------------------------------------------------------------ a finger on the screen
local last_tap
local function system_view(v)
  return v=='apps' or v=='settings' or v=='wifi' or v=='question' or v=='widget'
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
    else
      animate()
      if settle then print("Touch: panel closing") return end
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
  local p={owner=v,x0=x,y0=y,t0=at,top=r.top,bottom=r.bottom,widget_edge=r.widget_edge,dir=r.dir,app=r.app}
  press=p
  if r.panel then
    p.id,p.epoch=C.capture(x,y)
    if v=='apps' and apps.is_grid() then p.dir=1
    elseif v=='settings' and settings.is_quick() then p.dir=-1 end
    p.closing=p.dir~=nil
    return
  end
  if p.app then sys('app_touch',true,x,y) end

end

-- Lock the axis early. An acquired drag never becomes a tap, even if the
-- finger returns to the starting point. Reversing 30px cancels a long pull.
local function slide(p,dx,dy,release)
  if not p.dir then return false end
  local distance=math.max(0,math.min(360,p.dir*dy))
  if not p.sliding then
    if math.abs(dx)>=18 and math.abs(dx)>math.abs(dy) then
      p.dir=nil
      return false
    end
    local slop=p.closing and p.id and 22 or 10
    -- A small vertical roll inside a button is still a press.
    if p.closing and p.id and distance<40 and C.retains(p.id,p.epoch,p.x0+dx,p.y0+dy) then return false end
    if distance<slop or distance<=math.abs(dx) then return false end
    local current=surface()
    if p.owner~=current and not shared_rim(p.owner,current) then cancel_press() return true end
    p.sliding,p.peak=true,0
    if p.app then sys('app_touch',false,p.x0,p.y0,true) p.app=false end
    C.release()
    frame_rate(FPS_LIVE)
    if not p.closing then
      p.owner=p.dir<0 and 'apps' or 'settings'
      shift(-360*p.dir)
      if p.owner=='apps' then apps.open(true) else settings.quick() end
      redraw()
    end
  end
  p.peak=math.max(p.peak,distance)
  local hidden=p.owner=='apps' and 360 or -360
  shift(p.closing and p.dir*distance or hidden+p.dir*distance)
  if release then
    local commit=distance>=SWIPE_PX and p.peak-distance<30
    local opened=commit~=(p.closing==true)
    press=nil
    settle={view=p.owner,opened=opened,start=now(),from=offset,to=opened and 0 or hidden}
    if settle.to==offset then end_slide(p.owner,opened) end
    redraw()
  end
  return true
end

on('finger',function(state,x,y,at)
  used(true)
  at=at or now() -- older kernels supplied only coordinates
  if state=='down' then capture(x,y,at) return end
  local p=press
  if not p then return end
  if state~='move' and state~='up' then cancel_press() redraw() return end
  local dx,dy=x-p.x0,y-p.y0
  if slide(p,dx,dy,state=='up') then return end
  if dx*dx+dy*dy>=40*40 then p.drag=true end
  if p.epoch then
    local id,epoch=C.hit(x,y)
    -- Leaving into empty space only disarms the press until it returns.
    -- Crossing another control or changing screens cancels it permanently.
    if epoch~=p.epoch or (id and id~=p.id) then p.cancel=true end
    if state=='up' and not C.retains(p.id,p.epoch,x,y) then p.cancel=true end
  end
  if state=='move' then
    if p.app then sys('app_touch',true,x,y) end
    return
  end
  press=nil
  C.release()
  if p.app then
    if p.owner==surface() then sys('app_touch',false,x,y)
    else sys('app_touch',false,x,y,true) end
  end
  local v,held=p.owner,(at-p.t0)&0xffffffff
  local delay=(now()-at)&0xffffffff
  if delay>=100 then print("Touch: delayed",v,delay) end
  local up=p.bottom and -dy>=SWIPE_PX and -dy>math.abs(dx)
  if v~=surface() then return
  elseif system_view(v) and not p.widget_edge then
    local _,epoch=C.hit(x,y)
    if epoch~=p.epoch then print("Touch: layout changed",v) return end
    if v=='apps' and apps.trace_dialog then apps.trace_dialog(p,x,y) end
    if up then
      if v=='apps' then apps.close()
      elseif v=='settings' then settings.close()
      elseif v=='wifi' then wifi.close() settings.close()
      elseif v=='question' then widgets.cancel()
      else widgets.tap('dismiss') end
    elseif v=='apps' and math.abs(dx)>=48 and math.abs(dx)>math.abs(dy) then apps.swipe(dx)
    elseif p.id and not p.cancel and not p.drag then activate(v,p.id,held)
    else print("Touch:",v,not p.id and "no target" or p.cancel and "left target" or "drag",
      p.x0,p.y0,x,y,held) end
  elseif not p.drag then
    -- A deliberate stationary press still activates on release. Drag and
    -- system-edge gestures have already been handled above.
    if app.running and G.app_tap(p) then
      local second=last_tap and ((at-last_tap.t)&0xffffffff)<DOUBLE_MS
        and (p.x0-last_tap.x)^2+(p.y0-last_tap.y)^2<=16^2
      sys('app_tap',second and 'double_tap' or 'tap',p.x0,p.y0)
      last_tap=not second and {t=at,x=p.x0,y=p.y0} or nil
    end
  end
  redraw()
end)

-- ------------------------------------------------------------------ the power key
local key = {}
on('key', function(state, ms)
  used(true)
  if state == 'down' then
    key.talk_t = after(TALK_MS, function()
      key.talk_t = nil
      if sys('input').key then cancel_press() key.talk = true talk(true) redraw() end
    end)
  else
    if key.talk_t then cancel(key.talk_t) key.talk_t = nil end
    if key.talk then key.talk = false talk(false) end
  end
end)

-- ------------------------------------------------------------------ gestures (awake: see rest())
sys('sensors', not resting, not resting)
gestures(not resting)

-- ------------------------------------------------------------------ offline without Wi-Fi: its screen
local offline_since, offered
every(5000, function()
  if link == 'online' or link == 'pairing' then offline_since, offered = nil, false return end
  offline_since = offline_since or now()
  if system_view(surface()) or (sys('catalog','active') or 0)>0 or offered or wifi.active() or now() - offline_since < 60000 then return end
  local s = sys('wifi')
  if type(s) == 'table' and s.status ~= 'connected' and s.status ~= 'joining' then
    offered = true
    used()
    wifi.open()
  end
end)

-- ------------------------------------------------------------------ the frame
local st, acc = {mood = 'neutral', phase = 'idle', level = 0, t = 0}, 0
local function lively()
  return talking or phase ~= 'idle' or (flash_mood and now() < flash_until) or wifi.active()
end
local function face_frame(dt,m)
  acc = acc + (dt or 33)
  if tried < tries then                          -- a new style: every mood once, before it shows
    local mo, ph = MOODS[tried % 8 + 1], style.kit and 'speaking' or PHASES[tried // 8 + 1]
    tried = tried + 1
    local ok, err = pcall(style.draw, {mood = mo, phase = ph, level = ph == 'speaking' and 60 or 0, t = now(),
      dt = 33, trial = true}, 33)
    if not ok then
      send('face_error', 'in mood ' .. mo .. ', phase ' .. ph .. ': ' .. tostring(err))
      style, tries, told = builtin(), 0, true
    end
    return
  end
  if not told then told = true send('face_ok', tries) end
  st.mood, st.phase, st.level, st.t, st.dt = m, phase, voice_level(), now(), acc
  acc = 0
  local ok, err = pcall(style.draw, st, st.dt)
  if not ok then
    send('face_error', tostring(err))
    style = builtin()
    return
  end
  lines_over_face()
  gfx.present()
end

local function draw_frame(dt)
  if manual_standby or resting then return end
  animate()
  if caption and caption['until'] and now()>caption['until'] then caption=nil end
  if app_line and app_line['until'] and now()>app_line['until'] then app_line=nil end
  local v=surface()
  local voice_state=talking and 'listening' or phase~='idle' and phase or nil
  local retry=retry_until and now()<retry_until and not voice_state and
    (link=='online' and 'Ask again' or interrupted and 'Link lost' or 'Offline')
  local line=full_line(v)
  local status=G.status{view=v,panel=system_view(v),voice=voice_state,retry=retry,link=G.signal(connection),
    why=link=='offline' and detail=='no Wi-Fi' and 'No Wi-Fi' or nil,
    alert=widgets.alert(),line=line and ui.line(line)}
  -- A changed flag repaints the overlay, so a ticking or finished timer pill never goes stale.
  local flag=(status.ring or status.pill) and (status.ring or '')..'|'..(status.pill or '') or nil
  local changed=v~=owner
  local force=changed or flag~=indicator
  if changed then
    -- A rim drag opens the same panel over Home and over an app. It owns
    -- no button or app contact when the first app frame arrives mid-drag.
    if press and press.dir and not press.sliding and not press.closing
       and shared_rim(press.owner,v) then
      press.owner=v
    elseif press and not press.talk and not (press.sliding and press.owner==v) then cancel_press() end
    C.begin(v)
    owner=v
    last_tap=nil
  end
  if v=='apps' or v=='settings' or v=='wifi' then
    if not offset then shift(0) end
  elseif offset and v~='question' then shift(nil) end
  indicator=flag
  if force then overlay_drawn=nil end
  local want='shell'
  if v=='app' then want=(app_line or widgets.current() or caption or flag) and 'app+shell' or 'app' end
  if want~=layers then layers=want sys('layers',want) overlay_drawn=nil end
  if lively() then used() end
  if not system_view(v) and not widgets.current() and (not caption or caption.status) and not app_line and now()-last_use>REST_MS then
    rest(true)
    return
  end
  frame_rate((settle or (press and press.sliding) or (v=='apps' and apps.fast()))
    and FPS_LIVE or voice_state and FPS_VOICE or FPS_IDLE)
  local m=mood()
  if m~=mood_told then mood_told=m sys('mood',m) end
  if v=='apps' then
    apps.update()
    apps.draw(force,settle or press and press.sliding)
    if not apps.active() then
      wifi.close()
      app_line,caption=nil,nil
      return draw_frame(dt)
    end
  elseif v=='settings' then settings.draw(force)
  elseif v=='wifi' then wifi.draw(force)
  elseif v=='question' or v=='widget' then widgets.draw(force)
  elseif v=='app' then overlay()
  else face_frame(dt,m) end
  -- What shows where is gestures.lua's G.status (host-tested): lasting status never covers an app.
  if status.ring then C.voice_ring(status.ring,now()) end
  if status.pill then
    C.indicator(status.pill,status.tone=='line' and (line.color or CYAN) or C[status.tone])
  end
end
redraw=function(dt) C.compose(draw_frame,dt) end
on('frame',redraw)
if resting then frame_rate(0) end

do                                               -- a hotspot left on by the shell before this one
  local s = sys('wifi')
  if type(s) == 'table' and s.setup then wifi.phone() end
end

send('shell_started', {})                        -- Jarvis puts back the widget it showed
