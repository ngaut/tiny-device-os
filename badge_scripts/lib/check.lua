-- check: an app tried on before it is installed (badge_scripts/DESIGN.md, "The check"). It runs the
-- app through every event it can make up, without drawing, sending or waiting: start, answers to its
-- requests, ticks, a tap on every control twice round, failed answers, a gesture, a message, voice,
-- drags and commands. After each event the screen is laid out and judged. use 'check'(spec, appkit)
-- returns nil, or what is wrong: every flaw of the first screen that has one (its rule, what is wrong),
-- the events that led there, and what that screen held (each text and control with its place), so the
-- writer can fix the screen in one go instead of a flaw a try.
local theme, layout = use 'theme', use 'layout'

return function(spec, appkit)
local C, Z = theme.colors, theme.zones
local size = spec.full and 360 or 240

-- Budgets (instructions): one event, ticks per second (about a quarter of the badge), one frame.
-- A frame's budget is 70% of what the kernel lets a frame take (60 000, abi/kernel.toml frame_steps):
-- the check taps a few times, a wearer many. An animation that took 45 000 here with two bursts on
-- screen took 85 000 on the badge once it was tapped a dozen times; the kernel cut the frame off
-- and the app stopped.
local EVENT, TICKS_PER_S, FRAME = 1500000, 1200000, 42000

-- The app's world while it is checked: a scratch store over the real one, a made-up clock, no sound.
local real = {store = store, now = now, tone = tone, melody = melody, imu = imu, mic_level = mic_level, battery = battery,
  brightness = brightness}
local T0 = 1000000                      -- now() when the check starts: 09:05:00 on its clock
local scratch, clock_ms = {}, T0
local fake_store = {
  get = function(k)
    local v = scratch[k]
    if v == false then return nil end
    if v ~= nil then return v end
    return real.store.get(k)
  end,
  set = function(k, v)
    if v ~= nil and type(v) ~= 'string' then error('store.set(key, value): value is a string or nil', 2) end
    real.store.get(k)                                -- (the key is checked as the real store checks it)
    scratch[k] = v == nil and false or v
    return true
  end,
}

local path, pending, kinds, requested = {}, {}, {}, 0
local function step(what) path[#path + 1] = what end
local function where()
  local from = math.max(1, #path - 6)
  return (from > 1 and '... ' or '') .. table.concat(path, ', ', from)
end

local Flaw = {}
local function fail(rule, msg, ...)
  error(setmetatable({text = rule .. ': ' .. msg:format(...) .. '. After: ' .. where()}, Flaw), 0)
end
-- What a refusal may take, in bytes (abi/kernel.toml limits.error_text, less the kernel's "load: " and
-- its NUL): the flaws first, FLAWS of it at most, then the screen's picture in what is left.
local ROOM, FLAWS = 1000, 640
-- A screen's flaws are gathered while it is judged and told together: told one a try, an app with a
-- page too tall and two long labels took all the writer's tries and was not made.
local found
local function flaw(rule, msg, ...)
  if not found then return fail(rule, msg, ...) end
  local text = rule .. ': ' .. msg:format(...)
  if not found.seen[text] then
    found.seen[text] = true
    found[#found + 1] = text
  end
end

-- Texts cut short are gathered over the whole run and told at once: stopping at the first, a learning
-- game spent all three tries fixing one long text a time, each on a deeper screen, and was not made.
-- (Each text is named by its start: a refusal has ROOM bytes, and the screen's picture wants some.)
local cuts, cut_seen, first_cut, cut_labels = {}, {}, nil, 0
local function short(s, n)
  local stop = utf8.offset(s, n + 1)
  return stop and s:sub(1, stop - 1) .. '...' or s
end
local function note_cut(text)
  if cut_seen[text] then return end
  cut_seen[text] = true
  first_cut = first_cut or where()
  local quoted = text:match('the text "(.-)" needs') or text:match('"(.-)"') or text
  local item = '"' .. short(quoted, 18) .. '"'
  -- A label too large for the width its app gave it: the size that fits is the fix, not fewer letters.
  local fits, room = text:match('size (%d+) fits its (%d+) px')
  if fits then
    item = item .. (' (size %s fits its %s px)'):format(fits, room)
    cut_labels = cut_labels + 1
  end
  cuts[#cuts + 1] = item
end
local function cut_report()
  if #cuts == 0 then return nil end
  local after = first_cut
  if #after > 48 then after = '...' .. after:sub(-45) end
  local list = table.concat(cuts, ', ', 1, math.min(#cuts, 8))
  if cut_labels == #cuts then
    return ('ux-cut: %d label%s too large for the width given (ui.label{w =}), use the size that fits or give more width: %s. After: %s')
      :format(#cuts, #cuts == 1 and '' or 's', list, after)
  end
  return ('ux-cut: %d text%s too long (ui.text 3 lines, ui.note 2; ~20 letters or 10 Chinese a line), shorten each%s: %s. After: %s')
    :format(#cuts, #cuts == 1 and '' or 's', cut_labels > 0 and ', or use the size given' or '', list, after)
end

-- Requests: recorded, answered by the check.
local ANSWER = {
  ask = 'Here is an answer from Jarvis.',
  fetch = {},
  recall = nil,
  jarvis = {},
  picture = {w = 120, h = 120, data = string.rep('\0', 120 * 120 * 2)},
}
-- What fetch answers: what the URL really answered. While Jarvis tries an app on, the badge has the
-- library 'samples' (url -> the answer, false for none, '*' for the rest; scripts/samples.py), and a
-- URL it lacks stops the check with ux-sample and the URL: Jarvis fetches it and tries again. Without
-- it (check_app, an install from Kept) fetch answers {}, and only the app's empty screen is judged: a
-- weather app passed with every reading on its data screen cut short, and a planted crash too.
local got, samples = pcall(use, 'samples')
local learning = got and type(samples) == 'table'
if not learning then samples = {} end
local function copy(v)
  if type(v) ~= 'table' then return v end
  local c = {}
  for k, x in pairs(v) do c[k] = copy(x) end
  return c
end
local function fetched(url)
  if type(url) ~= 'string' then return ANSWER.fetch end
  local key = url:sub(1, 230)                 -- (samples.py keys it the same)
  local v = samples[key]
  if v == nil then v = samples['*'] end
  if v == nil and learning then error(setmetatable({text = 'ux-sample: ' .. key}, Flaw), 0) end
  return v and copy(v) or ANSWER.fetch
end
-- The made-up clock's time of day (it runs with now()) and battery (87%, 1% less every 30 s).
local function clock_now()
  local t = 9 * 3600 + 5 * 60 + (clock_ms - T0) // 1000
  return {year = 2026, month = 12, day = 12, hour = t // 3600 % 24, min = t // 60 % 60, sec = t % 60, wday = 7, yday = 346}
end
local function fake_battery() return 87 - (clock_ms - T0) // 30000 end
local fx = {}
local function named(name, what)
  if type(name) ~= 'string' or name == '' then
    fail('ux-error', 'fx.%s: give the name of the event its answer comes back as, e.g. fx.%s(..., \'%s_done\')', what, what, what)
  end
  return name
end
for kind in pairs({ask = 1, clock = 1, fetch = 1, recall = 1, jarvis = 1, picture = 1}) do
  fx[kind] = function(...)
    local args = table.pack(...)
    local name = named(args[args.n], kind)
    kinds[name] = kind
    pending[#pending + 1] = {name = name, kind = kind, url = kind == 'fetch' and args[1] or nil}
    requested = requested + 1
  end
end
function fx.after(ms, name)
  if type(ms) ~= 'number' then fail('ux-error', 'fx.after(ms, name): ms is a number') end
  pending[#pending + 1] = {name = named(name, 'after'), kind = 'after'}
  requested = requested + 1
end
for _, kind in ipairs({'say', 'tell', 'status', 'remember', 'send', 'show'}) do
  fx[kind] = function() requested = requested + 1 end
end
function fx.sound(name)
  if not (use 'sfx').sounds[name] then fail('ux-error', 'fx.sound(%q): no such sound (ok, tick, beep, chime, error, alarm, win, lose)', tostring(name)) end
  requested = requested + 1
end

local state, last, pages = nil, nil, {}

local function steps() return perf().instructions end

-- The screen now, laid out and judged; last = {targets, sig}.
local function signature(nodes)
  local rows = {}
  for i, n in ipairs(nodes) do
    local p = {}
    for j = 1, #n do
      local v = n[j]
      if type(v) == 'table' then v = table.concat(v, ',')
      elseif type(v) == 'function' then v = 'fn'
      elseif type(v) == 'string' and #v > 64 then v = #v .. ':' .. v:sub(1, 16) .. v:sub(-16) end
      p[j] = tostring(v)
    end
    rows[i] = table.concat(p, '|')
  end
  return table.concat(rows, '\n')
end

local function covers(a, b, slack)
  return math.max(a[1] - (b[1] + b[3]), b[1] - (a[1] + a[3]), a[2] - (b[2] + b[4]), b[2] - (a[2] + a[4])) < -slack
end
local function inside(c, t) return t[1] >= c[1] and t[2] >= c[2] and t[1] + t[3] <= c[1] + c[3] and t[2] + t[4] <= c[2] + c[4] end
local function span(t) return ('(x %d..%d, y %d..%d)'):format(t[1], t[1] + t[3], t[2], t[2] + t[4]) end

-- Round corners stay round. A square rect drawn over a rounded one, reaching its corner (a strip along
-- its edge), shows a hard corner there: seen on a game whose ground strip squared its rounded field's
-- bottom. Not when what lies under that corner is the strip's own colour (the corner cannot be seen).
local function rgb(c) return type(c) == 'string' and tonumber(c:match('^#(%x%x%x%x%x%x)$') or '', 16) or c end
local function holds(n, px, py)           -- does rect node n cover the point px, py (its round corners too)?
  local x, y, w, h = n[2], n[3], n[4], n[5]
  if px < x or py < y or px > x + w or py > y + h then return false end
  local r = math.min(tonumber(n[7]) or 0, w // 2, h // 2)
  local dx, dy = math.max(x + r - px, px - (x + w - r), 0), math.max(y + r - py, py - (y + h - r), 0)
  return dx * dx + dy * dy <= r * r
end
local function round_corners(nodes)
  for i, s in ipairs(nodes) do
    if s[1] == 'rect' and (tonumber(s[7]) or 0) < 2 and s[4] >= 8 and s[5] >= 4 then
      local x, y, w, h = s[2], s[3], s[4], s[5]
      for j = i - 1, 1, -1 do
        local p = nodes[j]
        local r = p[1] == 'rect' and math.min(tonumber(p[7]) or 0, p[4] // 2, p[5] // 2) or 0
        if r >= 4 and x >= p[2] - 1 and y >= p[3] - 1 and x + w <= p[2] + p[4] + 1 and y + h <= p[3] + p[5] + 1 then
          for _, c in ipairs({{0, 0}, {1, 0}, {0, 1}, {1, 1}}) do
            local cx, cy = p[2] + c[1] * p[4], p[3] + c[2] * p[5]
            local reach_x = c[1] == 0 and x <= cx + 1 or c[1] == 1 and x + w >= cx - 1
            local reach_y = c[2] == 0 and y <= cy + 1 or c[2] == 1 and y + h >= cy - 1
            if reach_x and reach_y then
              local under                       -- what shows at that corner's tip without the strip
              local tx, ty = cx + (c[1] == 0 and 1 or -1), cy + (c[2] == 0 and 1 or -1)
              for k = j - 1, 1, -1 do
                if nodes[k][1] == 'rect' and holds(nodes[k], tx, ty) then under = nodes[k][6] break end
              end
              if rgb(under) ~= rgb(s[6]) then
                flaw('ux-corner', 'the square rect %s covers the round corner (radius %d) of the rect %s at %d, %d: '
                  .. 'give it radius = %d too, or keep it off that corner', span({x, y, w, h}), r,
                  span({p[2], p[3], p[4], p[5]}), cx, cy, r)
              end
            end
          end
          break
        end
      end
    end
  end
end

-- What a screen held, for the writer: each text and control with its place, top to bottom.
local function picture(out)
  local items = {}
  local function add(t, name)
    items[#items + 1] = {t[2], t[1], ('%s x %d..%d y %d..%d'):format(name, t[1], t[1] + t[3], t[2], t[2] + t[4])}
  end
  for _, t in ipairs(out.texts) do add(t, '"' .. short((tostring(t[5]):gsub('%c', ' ')), 16) .. '"') end
  for _, t in ipairs(out.targets) do
    if not t.more then add(t, (t.area and 'area ' or 'control ') .. short((tostring(t[5]):gsub('%c', ' ')), 16)) end
  end
  table.sort(items, function(a, b) if a[1] ~= b[1] then return a[1] < b[1] end return a[2] < b[2] end)
  local list = {}
  for i, it in ipairs(items) do list[i] = it[3] end
  return list
end

-- The flaws gathered on this screen, told together (the first whole, the rest while they fit).
local function told(out)
  local list = found
  found = nil
  if #list == 0 then return end
  local parts, used, more = {list[1]}, #list[1], 0
  for i = 2, #list do
    if used + #list[i] + 7 <= FLAWS then
      parts[#parts + 1] = list[i]
      used = used + #list[i] + 7
    else more = more + 1 end
  end
  local text = table.concat(parts, '. Also ')
  if more > 0 then text = text .. ('. And %d more on this screen'):format(more) end
  error(setmetatable({text = text .. '. After: ' .. where(), screen = picture(out)}, Flaw), 0)
end

-- Text the wearer cannot read: its colour too close to what it stands on (a word written in the theme's
-- rose, a background tint, on the dark screen). Judged at the text's middle against the last filled rect
-- or disc painted under it, else the app's background; a text over a drawing whose colours the check
-- does not know (a polygon, a canvas, a picture), or in a named colour, is left alone.
-- The least contrast (WCAG's ratio: 1 the same colour, 21 black on white). A disabled control's dim
-- label (edge on surface, 1.8) stays; a background tint as text (rose on the screen 1.5, surface 1.3) does not.
local FAINT = 1.7
local function light(c)
  c = rgb(c)
  if math.type(c) ~= 'integer' then return nil end
  local function part(v) v = v / 255 return v <= 0.03928 and v / 12.92 or ((v + 0.055) / 1.055) ^ 2.4 end
  return 0.2126 * part(c >> 16 & 255) + 0.7152 * part(c >> 8 & 255) + 0.0722 * part(c & 255)
end
local function over(n, px, py)           -- what node n paints at px, py: a colour, true (unknown), or nil (nothing)
  local k = n[1]
  if k == 'rect' then return holds(n, px, py) and n[6] or nil end
  if k == 'circle' then
    return n[6] and (px - n[2]) ^ 2 + (py - n[3]) ^ 2 <= n[4] ^ 2 and n[5] or nil
  end
  if k == 'canvas' or k == 'pixels' or k == 'indexed' or k == 'image' then
    return px >= n[2] and py >= n[3] and px <= n[2] + n[4] and py <= n[3] + n[5] or nil
  end
  if k == 'poly' then
    local x0, y0, x1, y1 = math.huge, math.huge, -math.huge, -math.huge
    for i = 1, #n[2], 2 do
      x0, y0, x1, y1 = math.min(x0, n[2][i]), math.min(y0, n[2][i + 1]), math.max(x1, n[2][i]), math.max(y1, n[2][i + 1])
    end
    return px >= x0 and py >= y0 and px <= x1 and py <= y1 or nil
  end
end
local function faint_text(nodes)
  for i, n in ipairs(nodes) do
    local ink = n[1] == 'text' and tostring(n[4]):find('%S') and light(n[5])
    if ink then
      local size = tonumber(n[6]) or 16
      local w = (gfx.measure(tostring(n[4]), size))
      local px = (n[7] == 'center' and n[2] or n[7] == 'right' and n[2] - w // 2 or n[2] + w // 2)
      local py = n[3] + size * 9 // 16
      local under = C.bg
      for j = i - 1, 1, -1 do
        local c = over(nodes[j], px, py)
        if c then under = c break end
      end
      local ground = under ~= true and light(under)
      if ground then
        local ratio = (math.max(ink, ground) + 0.05) / (math.min(ink, ground) + 0.05)
        if ratio < FAINT then
          flaw('ux-contrast', 'the text %q in #%06x on #%06x is too faint to read (contrast %.1f, at least %.1f): for text use '
            .. 'ui.colors.ink, dim, accent, warn or danger, or a bright colour; bg, surface, edge and rose are backgrounds',
            tostring(n[4]), rgb(n[5]), rgb(under), ratio, FAINT)
        end
      end
    end
  end
end

local function judge(out, facts)
  found = {seen = {}}
  for _, f in ipairs(facts) do
    if f.rule == 'ux-cut' then note_cut(f.text)
    else flaw(f.rule, '%s', (f.text:gsub('^[%w-]+: ', ''))) end
  end
  -- (What the layout itself refused, as a page too tall, leaves nothing placed to judge further.)
  if #found > 0 then return told(out) end
  round_corners(out.nodes)
  faint_text(out.nodes)
  if #out.mains > 1 then
    flaw('ux-main', 'buttons %s and %s are both main (accent): give only the screen\'s main action main = true',
      tostring(out.mains[1]), tostring(out.mains[2]))
  end
  local cx, cy, radius = size // 2, size // 2, size == 360 and Z.safe or 158
  for i, t in ipairs(out.targets) do
    if not t.more then
      if t[3] < Z.tap or t[4] < Z.tap then
        flaw('ux-layout', 'control %s %s is %dx%d px; make controls at least %d px each way (a fingertip covers about 60)',
          tostring(t[5]), span(t), t[3], t[4], Z.tap)
      end
      local x0, y0 = 0, 0
      local x1, y1 = size, size
      if size == 360 then y0, y1 = Z.strip, size - Z.strip end
      -- (A drawing that takes drags or taps, an area, may reach into the system's strips, whose presses
      -- the shell keeps anyway; it only needs some of the touch area. A control needs all of it.)
      local outside = t[1] < x0 or t[2] < y0 or t[1] + t[3] > x1 or t[2] + t[4] > y1
      if t.area then outside = t[1] >= x1 or t[2] >= y1 or t[1] + t[3] <= x0 or t[2] + t[4] <= y0 end
      if outside then
        flaw('ux-layout', 'control %s %s is outside the touch area (x %d..%d, y %d..%d): %s', tostring(t[5]), span(t),
          x0, x1, y0, y1, size == 360 and 'the round screen keeps its top and bottom strips for the system'
            or 'the app\'s square is 240 x 240 px, so a group in it is at most 240 tall (full = true gives 360 x 360)')
      end
      for j = 1, i - 1 do
        local o = out.targets[j]
        if not (o.area or t.area) and covers(o, t, 0) then
          flaw('ux-layout', 'controls %s %s and %s %s overlap; give each its own space', tostring(o[5]), span(o), tostring(t[5]), span(t))
        end
      end
    end
  end
  for i, t in ipairs(out.texts) do
    local ix, iy = t[3] // 5, t[4] // 5
    local dx = math.max(math.abs(t[1] + ix - cx), math.abs(t[1] + t[3] - ix - cx))
    local dy = math.max(math.abs(t[2] + iy - cy), math.abs(t[2] + t[4] - iy - cy))
    if dx * dx + dy * dy > radius * radius then
      flaw('ux-layout', 'the text %q %s runs past the round screen; keep text within %d px of the centre', t[5], span(t), radius)
    end
    for j = 1, i - 1 do
      local o = out.texts[j]
      local near = math.max(3, t[4] // 8)
      if covers(o, t, 1) and not (o[5] == t[5] and math.abs(o[1] - t[1]) <= near and math.abs(o[2] - t[2]) <= near) then
        flaw('ux-layout', 'the texts %q %s and %q %s overlap; give each its own line or show less', o[5], span(o), t[5], span(t))
      end
    end
    if t[6] ~= 'control' then              -- (a mark wholly inside its control, a cell's X, belongs to it)
      for _, c in ipairs(out.targets) do
        if not c.area and not c.more and covers(c, t, 3) and not inside(c, t) then
          flaw('ux-layout', 'the text %q %s runs across the edge of control %s %s; move it off the control or inside it',
            t[5], span(t), tostring(c[5]), span(c))
        end
      end
    end
  end
  told(out)
end

-- A canvas's drawing, run as the badge runs it (when its rev changes), through a gfx that checks each
-- call's arguments and paints nothing. Never run, a crash in draw passed the check and the app failed
-- as it started on the badge.
local real_gfx = gfx
local KINDS = {n = 'a number', c = 'a colour (0xrrggbb or "#rrggbb")', s = 'text', t = 'a table'}
local SIG = {clear = 'c', rect = 'nnnnc', circle = 'nnnc', line = 'nnnnc', arc = 'nnnnnc', text = 'nnsc',
  pixels = 'nnnns', indexed = 'nnnnss', poly = 'tc'}
local dry_gfx = setmetatable({}, {__index = real_gfx})
for name, sig in pairs(SIG) do
  dry_gfx[name] = function(...)
    local a = table.pack(...)
    for i = 1, #sig do
      local k, v = sig:sub(i, i), a[i]
      local ok = k == 'n' and type(v) == 'number' or k == 'c' and (type(v) == 'number' or type(v) == 'string')
        or k == 's' and (type(v) == 'string' or type(v) == 'number') or k == 't' and type(v) == 'table'
      if not ok then error(('gfx.%s: argument %d is %s, not %s'):format(name, i, KINDS[k], type(v)), 2) end
    end
    if name == 'text' then return (real_gfx.measure(tostring(a[3]), tonumber(a[5]) or 16)) end
  end
end
local drawn = {}
local function paint(nodes)
  for _, n in ipairs(nodes) do
    if n[1] == 'canvas' then
      local key = n[2] .. ',' .. n[3] .. ',' .. n[4] .. ',' .. n[5]
      if drawn[key] ~= n[7] then
        drawn[key] = n[7]
        gfx = dry_gfx
        local ok, err = pcall(n[6], n[4], n[5])
        gfx = real_gfx
        if not ok then error(err, 0) end
      end
    end
  end
end

-- own: the instructions the check has spent on its own work (judging a layout, the screen's signature),
-- which the badge never runs: deliver takes them off what an event cost, so the count is the badge's
-- (a frame of 83 shapes counted 54 000 where its view and layout took 45 000).
local own = 0
local function render()
  local facts = {}
  local tree = spec.view(state)
  local out = layout.place(tree, size, pages, facts)
  local s0 = steps()
  judge(out, facts)
  own = own + steps() - s0
  paint(out.nodes)
  s0 = steps()
  local first = ''
  for _, n in ipairs(out.nodes) do if n[1] == 'text' then first = tostring(n[4]) break end end
  last = {targets = out.targets, sig = signature(out.nodes), first = first, nodes = out.nodes}
  own = own + steps() - s0
  return last
end

-- The state as text (bounded), to tell whether an event changed anything.
local function dump(v, depth, out)
  local t = type(v)
  if t ~= 'table' then out[#out + 1] = t == 'string' and ('%q'):format(v:sub(1, 64)) or tostring(v) return end
  if depth > 5 or #out > 400 then out[#out + 1] = '…' return end
  local keys = {}
  for k in pairs(v) do keys[#keys + 1] = k end
  table.sort(keys, function(a, b) return tostring(a) < tostring(b) end)
  out[#out + 1] = '{'
  for _, k in ipairs(keys) do out[#out + 1] = tostring(k) .. '=' dump(v[k], depth + 1, out) out[#out + 1] = ',' end
  out[#out + 1] = '}'
end
local function snapshot() local out = {} dump(state, 0, out) return table.concat(out) end

-- One event through update, then the screen judged and the cost measured.
local function deliver(e, label, budget)
  step(label)
  e.now = clock_ms
  local s0, own0 = steps(), own
  local result
  if spec.update then result = spec.update(state, e, fx) end
  render()
  local used = steps() - s0 - (own - own0)
  if used > (budget or EVENT) then
    -- A frame's cost is mostly its shapes (each is built, laid out and drawn again): say how many.
    local drawn = e.type == 'frame' and (' drawing %d shapes'):format(#last.nodes) or ''
    fail('ux-slow', '%s took %d instructions (budget %d)%s: %s', label, used, budget or EVENT, drawn,
      e.type == 'frame' and 'draw fewer shapes each frame, or work out less for each' or 'do less per event, or keep big tables out of view')
  end
  return result, used
end

local function answer(ok)
  local n = 0
  while #pending > 0 and n < 20 do
    local p = table.remove(pending, 1)
    n = n + 1
    if p.kind == 'after' then deliver({type = p.name}, p.name)
    elseif ok then
      local v = p.kind == 'clock' and clock_now() or p.kind == 'fetch' and fetched(p.url) or ANSWER[p.kind]
      deliver({type = p.name, ok = true, value = v}, p.name .. ' answered')
    else deliver({type = p.name, ok = false, error = 'offline'}, p.name .. ' failed') end
  end
  pending = {}
end

-- Repainting costs the badge about 0.385 us a pixel, besides the Lua: a game whose 360 px canvas was
-- redrawn every frame ran at 12 frames a second (44-57 ms a frame), while the check counted only its
-- 1,000 instructions. A frame should fit 33 ms (30 frames a second; apps ask for 60).
local PX_US, FRAME_MS = 0.385, 33
local function canvases()               -- {where -> {rev, px}} of the canvases on screen, and the biggest
  local out, big = {}, nil
  for _, n in ipairs(last.nodes) do
    if n[1] == 'canvas' then
      out[n[2] .. ',' .. n[3] .. ',' .. n[4] .. ',' .. n[5]] = {rev = n[7], px = n[4] * n[5]}
      if not big or n[4] * n[5] > big[4] * big[5] then big = n end
    end
  end
  return out, big
end

local function tick()
  local p = appkit.period(spec, state)
  if p == 'frame' then
    local revs, least, big = canvases(), math.huge, nil
    for i = 1, 3 do
      clock_ms = clock_ms + 16
      deliver({type = 'frame', dt = 16, n = i}, 'frame', FRAME)
      local now_revs, now_big = canvases()
      local px = 0
      for where, c in pairs(now_revs) do
        if not revs[where] or revs[where].rev ~= c.rev then px = px + c.px end
      end
      revs, big, least = now_revs, now_big, math.min(least, px)
    end
    local ms = least * PX_US / 1000
    if ms > FRAME_MS and big then
      fail('ux-slow', 'every frame repaints a %dx%d canvas, about %d ms on the badge (under %d frames a second): draw what moves as shapes in a ui.group (only shapes that change repaint), or make the canvas smaller',
        big[4] // 1, big[5] // 1, math.floor(ms + 0.5), 1000 // FRAME_MS)
    end
  elseif p then
    clock_ms = clock_ms + p
    local _, used = deliver({type = 'tick', dt = p}, 'tick')
    if used * (1000 / p) > TICKS_PER_S then
      fail('ux-slow', 'a tick every %d ms takes %d instructions, %d%% of the badge: tick less often, or draw less on each tick',
        p, used, math.floor(used * (1000 / p) * 25 / TICKS_PER_S + 0.5))
    end
  end
end

local live, areas = {}, {}   -- areas: drawings that take a press (a canvas or group with an id)
local function tap(t)
  local x, y = t[1] + t[3] // 2, t[2] + t[4] // 2
  local h = layout.hit(last.targets, x, y)
  if not h then return end
  if h.more then
    pages[h.more] = (pages[h.more] or 0) + 1
    step('tap more')
    render()
    return
  end
  local before, asked = last.sig .. '\0' .. snapshot(), requested
  local e = {type = 'tap', tap = h[5], id = h[5], x = x, y = y}
  if h.ox then e.lx, e.ly = x - h.ox, y - h.oy end
  deliver(e, ('tap %s'):format(type(h[5]) == 'string' and ("'" .. h[5] .. "'") or tostring(h[5])))
  local changed = requested ~= asked or (last.sig .. '\0' .. snapshot()) ~= before
  live[h[5]] = live[h[5]] or changed
  if h.area then areas[h[5]] = true end
  answer(true)
  tick()
end

local function round()
  local ids, seen = {}, {}
  for _, t in ipairs(last.targets) do
    if not t.more and not seen[t[5]] then seen[t[5]] = true ids[#ids + 1] = t[5] end
  end
  for _, id in ipairs(ids) do
    for _, t in ipairs(last.targets) do
      if t[5] == id then tap(t) break end
    end
  end
  for _, t in ipairs(last.targets) do if t.more then tap(t) break end end
end

-- Then explore: on each screen (named by its controls) tap a control not tried there yet, so every
-- screen the controls lead to is judged. Rounds tap in a fixed order, where Prev undoes Next: an app's
-- third and fourth screens went unjudged, their labels cut short. When the screen in front has nothing
-- left to try, its controls are tapped in turn to move on, while some screen still has.
local function control(t) return t.more and 'more' or t[5] end
local function screen_key()             -- its first text (a title) and its controls
  local ids = {last.first or ''}
  for _, t in ipairs(last.targets) do ids[#ids + 1] = tostring(control(t)) end
  return table.concat(ids, ',')
end
-- A screen that shows the time or the battery shows it right a minute later too: the check lets a
-- minute pass there (the ticks the app asks for, or none) and looks again. A Sensor Lab read both
-- once at start and showed them stale; its Status screen asked for no ticks at all.
local function texts()
  local out = {}
  for _, n in ipairs(last.nodes) do if n[1] == 'text' and #tostring(n[4]) <= 24 then out[#out + 1] = tostring(n[4]) end end
  return out
end
-- A clock is a time standing alone (a clock face, a stat's value), not one in a sentence or under a
-- label that names when something happened ("Started 09:05" stays: the writer's own timer shows it).
local EVENT = {'start', 'since', 'last', 'set', 'alarm', 'began', 'update', 'until', 'due', 'end', 'next', 'wake',
  'remind', 'at', 'from', 'by', '开始', '上次', '闹钟', '提醒', '结束', '下次'}
local function names_event(label)
  label = label:lower()
  for _, w in ipairs(EVENT) do if label:find(w, 1, true) then return true end end
  return false
end
local function times()                  -- the clocks on screen, as minutes of a 12-hour dial
  local out, label = {}, ''
  for _, s in ipairs(texts()) do
    local h, m = s:match('^%s*(%d%d?):(%d%d)')
    if h and s:match('^%s*%d%d?:%d%d:?%d*%s*[AaPp]?%.?[Mm]?%.?%s*$') and not names_event(label) then
      out[#out + 1] = (tonumber(h) * 60 + tonumber(m)) % 720
    end
    label = s
  end
  return out
end
local function percents()
  local out = {}
  for _, s in ipairs(texts()) do
    for v in s:gmatch('%f[%d](%d+)%s*%%') do out[tonumber(v)] = true end
  end
  return out
end
local function hhmm(m) return ('%02d:%02d'):format(m // 60, m % 60) end
local probed = {}
local function minute_later(key)
  if probed[key] then return end
  probed[key] = true
  local c = clock_now()
  local now_m = (c.hour * 60 + c.min) % 720
  local shown_m, b0
  for _, m in ipairs(times()) do if m == now_m or m == (now_m + 719) % 720 then shown_m = m end end
  if percents()[fake_battery()] then b0 = fake_battery() end
  if not shown_m and not b0 then return end
  step('a minute later')
  local start, n = clock_ms, 0
  while clock_ms - start < 65000 and n < 80 do
    n = n + 1
    local p = appkit.period(spec, state)
    if not p then clock_ms = start + 65000 break end
    local dt = p == 'frame' and 1000 or math.max(p, 1000)
    clock_ms = clock_ms + dt
    deliver({type = p == 'frame' and 'frame' or 'tick', dt = dt, n = 1}, p == 'frame' and 'frame' or 'tick', p == 'frame' and FRAME or nil)
    answer(true)
  end
  if shown_m then
    local c2 = clock_now()
    local now2, fresh, still = (c2.hour * 60 + c2.min) % 720, false, false
    for _, m in ipairs(times()) do
      if m == shown_m then still = true elseif (now2 - m) % 720 <= 2 then fresh = true end
    end
    if still and not fresh then
      fail('ux-stale', 'the time %s still shows a minute later (the clock says %s): ask fx.clock again on a tick (tick returns a period on this screen, e.g. 30000) and show the answer',
        hhmm(shown_m), hhmm(now2))
    end
  end
  if b0 then
    local shown = percents()
    local fresh = false
    for v in pairs(shown) do if v < b0 and v >= fake_battery() then fresh = true end end
    if shown[b0] and not fresh then
      fail('ux-stale', 'battery %d%% still shows a minute later while battery() reads %d%%: read battery() on a tick (tick returns a period on this screen, e.g. 30000), not once',
        b0, fake_battery())
    end
  end
end

local function explore(budget)
  local tried, left, cursor = {}, {}, {}      -- per screen: controls tried, whether any is not, turn
  for _ = 1, budget do
    local key = screen_key()
    minute_later(key)
    local here = tried[key] or {}
    tried[key] = here
    local pick
    for _, t in ipairs(last.targets) do
      if not here[control(t)] then pick = t break end
    end
    if not pick then
      if not next(left) or #last.targets == 0 then return end
      cursor[key] = (cursor[key] or 0) % #last.targets + 1
      pick = last.targets[cursor[key]]
    end
    here[control(pick)] = true
    left[key] = nil
    for _, t in ipairs(last.targets) do if not here[control(t)] then left[key] = true break end end
    tap(pick)
    local after = screen_key()
    if not tried[after] and #last.targets > 0 then tried[after], left[after] = {}, true end
  end
end

local function replay()
  step('the first screen')
  state = appkit.initial(spec)
  render()
  deliver({type = 'start'}, 'start')
  answer(true)
  for _ = 1, 3 do tick() end
  answer(true)
  -- Time passes: a drawing that grows or moves with the clock (a breathing circle, a falling piece)
  -- is judged at its later sizes too, not only at its first frames (a circle grown over the title
  -- passed when only the first 300 ms were laid out). About 12 s of ticks, or 24 frames of 50 ms.
  step('time passing')
  for _ = 1, 24 do
    local p = appkit.period(spec, state)
    if not p then break end
    if p == 'frame' then
      clock_ms = clock_ms + 50
      deliver({type = 'frame', dt = 50, n = 1}, 'frame', FRAME)
    else
      clock_ms = clock_ms + math.max(p, 500)
      deliver({type = 'tick', dt = p}, 'tick')
    end
  end
  answer(true)
  -- What the world does to an app before anyone taps it (so a Reset has something to reset).
  deliver({type = 'gesture', name = 'shake'}, 'gesture shake')
  deliver({type = 'message', data = {}}, 'message')
  deliver({type = 'voice', phase = 'listening'}, 'voice listening')
  deliver({type = 'heard', kind = 'transcript', text = 'hello'}, 'heard')
  deliver({type = 'voice', phase = 'idle'}, 'voice idle')
  answer(true)
  round()
  round()
  explore(48)
  -- A control that changed nothing in the rounds may only be idle in that state (the cells of a game
  -- already won): it is dead when it does nothing as the first tap of a fresh start too.
  local idle = {}
  -- (A drawing that takes drags may ignore a press at its middle: the paddle is already there.)
  for id, ok in pairs(live) do if not ok and not areas[id] then idle[#idle + 1] = id end end
  table.sort(idle, function(a, b) return tostring(a) < tostring(b) end)
  for _, id in ipairs(idle) do
    step('a fresh start')
    state, pages, pending = appkit.initial(spec), {}, {}
    render()
    deliver({type = 'start'}, 'start')
    answer(true)
    -- (A page that pages itself may show the control on a later screen: step there first. A control
    -- a fresh start does not show at all, as a keypad opened by another tap, cannot be judged here.)
    local tapped = false
    for _ = 1, 3 do
      local found, more
      for _, t in ipairs(last.targets) do
        if t[5] == id and not t.more then found = t break end
        if t.more then more = more or t end
      end
      if found then tap(found) tapped = true break end
      if not more then break end
      tap(more)
    end
    if tapped and not live[id] then
      fail('ux-dead', 'tapping %s changes nothing on screen and asks for nothing: make it do something, or leave it out (a button that acts only in some states is disabled = true in the others)',
        type(id) == 'string' and ("'" .. id .. "'") or tostring(id))
    end
  end
  for name in pairs(kinds) do pending[#pending + 1] = {name = name, kind = kinds[name]} end
  answer(false)
  for _, name in ipairs({'tilt_left', 'tip_forward', 'face_down', 'swipe_left'}) do deliver({type = 'gesture', name = name}, 'gesture ' .. name) end
  deliver({type = 'link', state = 'offline'}, 'offline')
  deliver({type = 'link', state = 'online'}, 'online')
  for _, t in ipairs(last.targets) do
    if t.drag then
      local x, y = t[1] + t[3] // 2, t[2] + t[4] // 2
      for i, phase in ipairs({'down', 'move', 'move', 'up'}) do
        local px = x + (i - 1) * 4
        deliver({type = 'drag', id = t[5], phase = phase, x = px, y = y, lx = px - (t.ox or 0), ly = y - (t.oy or 0)}, 'drag ' .. phase)
      end
      break
    end
  end
  for name in pairs(spec.commands or {}) do deliver({type = 'command', name = name, args = 'test'}, 'command ' .. name) end
  answer(true)
end

-- The badge in a hand that sways and a room that gets louder and quieter, the same on every badge and
-- on the Mac: a motion app's Center then changes something (a still, sensorless Mac called it dead,
-- while the badge's sensor noise let the same app pass), and the time passing below moves it.
local function fake_imu()
  local t = clock_ms / 1000
  local pitch, roll = 12 * math.sin(t * 0.9), 20 * math.sin(t * 1.3)
  return pitch, roll, 0, 0, 0, 0, math.sin(math.rad(roll)), 0, math.cos(math.rad(roll)), false
end
local function fake_mic() return 35 + (math.floor(clock_ms / 1000) % 4) * 15 end
-- The wearer's brightness is 60; brightness(n) holds n, brightness() gives it back.
local function fake_brightness(p) return p or 60 end
store, now, tone, melody = fake_store, function() return clock_ms end, function() return true end, function() return true end
if real.imu then imu = fake_imu end
if real.mic_level then mic_level = fake_mic end
if real.battery then battery = fake_battery end
if real.brightness then brightness = fake_brightness end
local ok, err = pcall(replay)
store, now, tone, melody, imu, mic_level = real.store, real.now, real.tone, real.melody, real.imu, real.mic_level
battery, brightness = real.battery, real.brightness
if ok then return cut_report() end
if getmetatable(err) == Flaw then
  local also = cut_report()
  local text = also and not err.text:match('ux%-cut') and (err.text .. ' Also ' .. also) or err.text
  if #text > ROOM then                               -- (cut between characters)
    local stop = ROOM
    while stop > 0 and (text:byte(stop + 1) & 0xC0) == 0x80 do stop = stop - 1 end
    text = text:sub(1, stop)
  end
  -- What the screen held, in the room left: the writer sees where everything is, not only what clashed.
  local shown, n = {}, 0
  local head = ('. Screen (%d x %d px):'):format(size, size)
  local used = #text + #head
  for i, item in ipairs(err.screen or {}) do
    if used + #item + 2 > ROOM - 12 then break end
    shown[#shown + 1] = item
    used, n = used + #item + 2, i
  end
  if #shown > 0 then
    text = text .. head .. ' ' .. table.concat(shown, '; ')
    if n < #err.screen then text = text .. ('; +%d more'):format(#err.screen - n) end
  end
  return text
end
return ('ux-error: %s. After: %s'):format(tostring(err), where())
end
