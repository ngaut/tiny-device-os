-- appkit: runs an app (badge_scripts/DESIGN.md, "The app model"): init / view / update / tick, events
-- in, requests out through fx. ui.app is appkit.app. While Jarvis tries an app on, the check
-- (check.lua) runs it instead.
local _, rt = ...
local theme, layout = use 'theme', use 'layout'
local C = theme.colors
local place, hit = layout.place, layout.hit
local appkit = {}

local SPEC = {init = true, view = true, update = true, tick = true, commands = true, full = true, name = true}

local function check_spec(spec)
  if type(spec) ~= 'table' then error('ui.app{init = , view = , update = , tick = }: give a table', 3) end
  for k in pairs(spec) do
    if not SPEC[k] then error(('ui.app: unknown field %q (init, view, update, tick, commands, full)'):format(tostring(k)), 3) end
  end
  if type(spec.view) ~= 'function' then error('ui.app: view is a function(s) that returns the screen', 3) end
  if spec.update ~= nil and type(spec.update) ~= 'function' then error('ui.app: update is a function(s, e, fx)', 3) end
  if spec.tick ~= nil and type(spec.tick) ~= 'function' then error('ui.app: tick is a function(s) returning ms, \'frame\' or nil', 3) end
  if spec.init ~= nil and type(spec.init) ~= 'function' and type(spec.init) ~= 'table' then
    error('ui.app: init is a function returning the state (or the state table)', 3)
  end
  if spec.commands ~= nil then
    if type(spec.commands) ~= 'table' then error('ui.app: commands is {name = \'what it does\'}', 3) end
    for name, d in pairs(spec.commands) do
      if type(name) ~= 'string' or not name:match('^[a-z][a-z0-9_]*$') or type(d) ~= 'string' then
        error('ui.app: commands is {name = \'what it does\'} (names: a-z, 0-9, _)', 3)
      end
    end
  end
end

-- A deep copy of a state table (init given as a table: each run starts from it).
local function copy(v, seen)
  if type(v) ~= 'table' then return v end
  seen = seen or {}
  if seen[v] then return seen[v] end
  local c = {}
  seen[v] = c
  for k, x in pairs(v) do c[copy(k, seen)] = copy(x, seen) end
  return c
end
local function initial(spec)
  if type(spec.init) == 'function' then
    local s = spec.init()
    if type(s) ~= 'table' then error('ui.app: init returns the state, a table', 0) end
    return s
  end
  return copy(spec.init or {})
end
appkit.initial = initial

-- What an app's tick asks for: a period of 20 ms or more, 'frame', or nil.
local function period(spec, s)
  if not spec.tick then return nil end
  local p = spec.tick(s)
  if p == nil or p == false then return nil end
  if p == 'frame' then return 'frame' end
  if type(p) ~= 'number' then error('tick returns milliseconds, \'frame\' or nil', 0) end
  return math.max(20, math.floor(p))
end
appkit.period = period

-- The runtime for one app: real requests, real ticks, real drawing.
local function run(spec)
  local size = spec.full and 360 or 240
  gfx.canvas(size)
  local sfx = use 'sfx'
  local state, targets, pages, ticker, every_ms, framing, dragging = nil, {}, {}, nil, nil, false, nil
  local mem = {}
  local deliver, render, retime, watch_drag

  local function answer(name, wrap)
    return function(v, err)
      local e = {type = name, ok = v ~= nil and err == nil, value = v, error = err}
      if wrap and e.ok then e.value = wrap(v) end
      deliver(e)
    end
  end
  local function named(name, what)
    if type(name) ~= 'string' or name == '' then error(('fx.%s: give the name of the event its answer comes back as'):format(what), 3) end
    return name
  end
  local fx = {}
  function fx.ask(prompt, name) rt.ask(prompt, answer(named(name, 'ask'))) end
  function fx.clock(name) rt.clock(answer(named(name, 'clock'))) end
  -- An HTTP error (status 400 or more) is a failed answer, its body still in e.value: a 404 page once
  -- arrived as ok = true, and the app showed the error page as its data.
  function fx.fetch(url, name)
    name = named(name, 'fetch')
    rt.fetch(url, function(r, err)
      local e = {type = name, ok = r ~= nil and err == nil, value = r, error = err}
      if e.ok and type(r) == 'table' then
        e.value, e.status = r.json ~= nil and r.json or r.body, r.status
        if (tonumber(r.status) or 200) >= 400 then e.ok, e.error = false, 'HTTP ' .. tostring(r.status) end
      end
      deliver(e)
    end)
  end
  function fx.recall(key, name) rt.recall(key, answer(named(name, 'recall'))) end
  function fx.jarvis(tool, args, name) rt.jarvis(tool, args, answer(named(name, 'jarvis'), function(r) return type(r) == 'table' and r.result or r end)) end
  function fx.picture(url, name)
    rt.picture(url, answer(named(name, 'picture'), function(r) return {w = r.w, h = r.h, data = gfx.decode64(r.data)} end))
  end
  function fx.after(ms, name) named(name, 'after') rt.after(ms, function() deliver({type = name}) end) end
  function fx.say(t) rt.say(t) end
  function fx.tell(t) rt.tell(t) end
  function fx.status(t) rt.status(t) end
  function fx.remember(k, v) rt.remember(k, v) end
  function fx.send(name, data) rt.send(name, data) end
  function fx.show(t, ms) rt.show(t, ms) end
  function fx.sound(name) sfx.play(name) end

  -- A control under the finger shows it: its pill lighter (darker when it is light) until the finger
  -- lifts or slides off. A tap acted on release and nothing on the screen said the press was felt.
  -- Only that pill's shape is recoloured in the finished scene: layout and its reuse are untouched.
  local pressed, press_x, press_y
  local function shade(c)
    local r, g, b = c >> 16 & 255, c >> 8 & 255, c & 255
    local light = (r * 299 + g * 587 + b * 114) // 1000 > 140
    local function ch(v) return light and v * 4 // 5 or v + (255 - v) // 4 end
    return ch(r) << 16 | ch(g) << 8 | ch(b)
  end

  function render()
    local out = place(spec.view(state), size, pages, nil, mem)
    targets = out.targets
    rt.targets(targets)
    local nodes = out.nodes
    if pressed then
      for i, n in ipairs(nodes) do
        if n[1] == 'rect' and math.type(n[6]) == 'integer' and n[2] == pressed[1] and n[3] == pressed[2]
           and n[4] == pressed[3] and n[5] == pressed[4] then
          local c = {}
          for k, v in pairs(n) do c[k] = v end      -- (a copy: the node may be reused next layout)
          c[6] = shade(n[6])
          nodes[i] = c
          break
        end
      end
    end
    gfx.scene(nodes, C.bg)
  end

  function retime()
    local p = period(spec, state)
    if p == 'frame' then
      if ticker then rt.cancel(ticker) ticker, every_ms = nil, nil end
      framing = true
      return
    end
    framing = false
    if p ~= every_ms then
      if ticker then rt.cancel(ticker) end
      ticker, every_ms = nil, p
      if p then ticker = rt.every(p, function() watch_drag() deliver({type = 'tick', dt = p}) end) end
    end
  end

  function deliver(e)
    e.now = e.now or now()
    local result
    if spec.update then result = spec.update(state, e, fx) end
    render()
    retime()
    return result
  end

  rt.on('frame', function(dt, n)
    if not framing then return false end
    watch_drag()
    deliver({type = 'frame', dt = dt, n = n})
    return framing
  end)
  local function tapped(kind, x, y)
    local t = hit(targets, x, y)
    if t and t.more then pages[t.more] = (pages[t.more] or 0) + 1 render() return end
    local e = {type = kind, x = x, y = y}
    if t then
      e.tap, e.id = t[5], t[5]
      if t.ox then e.lx, e.ly = x - t.ox, y - t.oy end
    end
    deliver(e)
  end
  rt.on('touch', tapped)
  -- Every drag an app is given ends, with 'up' or 'cancel': an app that waits for the end stops its
  -- own work meanwhile (a Sensor Lab stopped reading motion, its drag never ended). A drag still open
  -- when the next finger comes down, or 300 ms after the finger has left, is cancelled here.
  local lifted, dragged_at = nil, -1000          -- (dragged_at: when the last drag ended; swipes below)
  local function drag_event(t, phase, x, y)
    deliver({type = 'drag', id = t[5], phase = phase, x = x, y = y, lx = x - (t.ox or 0), ly = y - (t.oy or 0)})
  end
  local function close_drag(why, x, y)
    local t = dragging
    dragging, lifted = nil, nil
    print('App: a drag ended without its release (' .. why .. '): cancelled')
    drag_event(t, 'cancel', x or t[1], y or t[2])
  end
  function watch_drag()
    if not dragging then return end
    if rt.touch() then lifted = nil return end
    local t = now()
    if not lifted then lifted = t elseif t - lifted >= 300 then close_drag('the finger left') end
  end
  rt.on('finger', function(phase, x, y)
    if phase == 'down' then
      if dragging then close_drag('a new press', x, y) end
      local t = hit(targets, x, y)
      dragging, lifted = t and t.drag and t or nil, nil
      if t and not t.drag and not t.area and t[5] ~= nil then
        pressed, press_x, press_y = {t[1], t[2], t[3], t[4]}, x, y
        render()
      end
    elseif pressed and (phase ~= 'move' or (x - press_x) ^ 2 + (y - press_y) ^ 2 > 24 * 24) then
      pressed = nil                               -- lifted, or slid off: as it was
      render()
    end
    if not dragging then return end
    local t = dragging
    if phase == 'up' or phase == 'cancel' then dragging, dragged_at = nil, now() end
    drag_event(t, phase, x, y)
  end)
  -- A sideways swipe turns a paged screen's page (left: the next), as its "1/2 ›" does: on a round
  -- screen a swipe comes before a small pill. Else, or just after a drag the app was given, it is
  -- the app's gesture (swipe_left, swipe_right).
  rt.on('gesture', function(name)
    local swipe = name == 'swipe_left' and 1 or name == 'swipe_right' and -1 or nil
    if swipe and now() - dragged_at < 400 then return end
    if swipe then
      for _, t in ipairs(targets) do
        if t.more then
          pages[t.more] = (pages[t.more] or 0) + swipe
          render()
          return
        end
      end
    end
    deliver({type = 'gesture', name = name})
  end)
  rt.on('message', function(data) deliver({type = 'message', data = data}) end)
  rt.on('phase', function(phase) deliver({type = 'voice', phase = phase}) end)
  rt.on('link', function(state_) deliver({type = 'link', state = state_}) end)
  rt.on('text', function(kind, t) deliver({type = 'heard', kind = kind, text = t}) end)
  for name, d in pairs(spec.commands or {}) do
    rt.command(name, d, function(args) return deliver({type = 'command', name = name, args = args}) end)
  end

  state = initial(spec)
  render()
  retime()
  rt.on('start', function() deliver({type = 'start'}) end)
end

-- appkit.app{init, view, update, tick, commands, full}: run an app. While Jarvis tries it on (in a
-- sandbox of its own: lua_runtime.c check_trial), the check runs it through every event it can make up
-- instead, and a flaw fails the install.
function appkit.app(spec)
  check_spec(spec)
  if rt.trial then
    local flaw_text = use 'check'(spec, appkit)
    if flaw_text then error(setmetatable({}, {__tostring = function() return flaw_text end}), 0) end
    return
  end
  run(spec)
end

return appkit
