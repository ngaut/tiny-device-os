-- facekit: draws an animated face from a short description (a spec) instead of a program: Home's
-- built-in face (facekit.new{}), and any app's face (local face = use 'facekit'.new{...}, then
-- face.draw(state, dt) each frame). The moods, blinking, listening, thinking and speaking come from
-- the rules here, so a face is a few lines of data: quick to write, and nothing to debug.
--
-- spec (every field optional):
--   palette    {bg, main, accent, dim}           colours: "#rrggbb" or a name
--   background {kind, color, color2, glyphs, text, density, speed, scanlines}
--              kind: solid, rain, grid, dots, stripes, honeycomb, stars, plasma, radar, terminal
--   eyes       {shape, size, gap, y, glyph, letters, color, highlight}
--              shape: round, oval, rect, rounded, hex, diamond, heart, glyph, letter
--   mouth      {shape, width, y, letter, color}   shape: line, curve, wave, dots, letter, none
--   brows      "mood" (default: only when a mood needs them), "always" or "none"
--   motion     {blink, bob, bob_speed, voice_pulse, jitter, morph}
--              morph 0-2: how much letters and glyphs bend, slant and stretch with the mood (1)
--   moods      {<mood> = {color, eyes, glyph, letters, mouth, background_color}}
--   extras     {{kind = "letter" | "glyph" | "text", value, x, y, size, color}, ...}
local K = {}
local floor, sin, abs, max, min, sqrt = math.floor, math.sin, math.abs, math.max, math.min, math.sqrt

local NAMED = {white = 0xffffff, black = 0, red = 0xff3b30, green = 0x34c759, blue = 0x0a84ff,
  yellow = 0xffd60a, orange = 0xff9f0a, cyan = 0x35c7e8, magenta = 0xff2d92, purple = 0xbf5af2,
  pink = 0xff5fa2, gray = 0x8e8e93, grey = 0x8e8e93}
local function col(c, d)
  if type(c) == 'number' then return floor(c) & 0xffffff end
  if type(c) == 'string' then
    local h = c:match('^#(%x%x%x%x%x%x)$')
    if h then return tonumber(h, 16) end
    if NAMED[c:lower()] then return NAMED[c:lower()] end
  end
  return d
end
local function mix(a, b, t)
  t = max(0, min(1, t))
  local function ch(s) return floor(((a >> s) & 255) * (1 - t) + ((b >> s) & 255) * t) end
  return ch(16) << 16 | ch(8) << 8 | ch(0)
end
local function num(v, d, lo, hi)
  v = tonumber(v) or d
  if lo then v = max(lo, v) end
  if hi then v = min(hi, v) end
  return v
end

-- a 5 x 7 block font for big letters (gfx.text stops at 32 px)
local FONT = {}
for ch, hex in ([[A0e11111f111111 B1e11111e11111e C0e11101010110e D1e11111111111e E1f10101e10101f F1f10101e101010
G0e11101711110f H1111111f111111 I0e04040404040e J0702020202120c K11121418141211 L1010101010101f
M111b1515111111 N11111915131111 O0e11111111110e P1e11111e101010 Q0e11111115120d R1e11111e141211
S0f10100e01011e T1f040404040404 U1111111111110e V11111111110a04 W1111111515150a X11110a040a1111
Y1111110a040404 Z1f01020408101f 00e11131519110e 1040c040404040e 20e11010204081f 31f02040201110e
402060a121f0202 51f101e0101110e 60608101e11110e 71f010204080808 80e11110e11110e 90e11110f01020c
?0e110102040004 !04040404040004 <02040810080402 >08040201020408 *0004150e150400 +0004041f040400
-0000001f000000 =00001f001f0000 ^040a1100000000 _0000000000001f #0a0a1f0a1f0a0a .00000000000c0c]]):gsub('%s', ''):gmatch('(.)(' .. ('%x'):rep(14) .. ')') do
  local rows = {}
  for i = 1, 7 do rows[i] = tonumber(hex:sub(i * 2 - 1, i * 2), 16) end
  FONT[ch] = rows
end
-- draw a block letter centred at cx, cy, h pixels tall; sy squashes it (blink, moods)
local function letter(ch, cx, cy, h, color, sy)
  local rows = FONT[(ch or '?'):upper()] or FONT['?']
  local p = max(1, floor(h / 7))
  local py = max(1, floor(p * (sy or 1)))
  local x0, y0 = floor(cx - p * 5 / 2), floor(cy - py * 7 / 2)
  for r = 1, 7 do
    local bits, c = rows[r], 0
    while c < 5 do
      if bits & (16 >> c) ~= 0 then
        local s = c
        while c < 5 and bits & (16 >> c) ~= 0 do c = c + 1 end
        gfx.rect(x0 + s * p, y0 + (r - 1) * py, (c - s) * p, py, color)
      else
        c = c + 1
      end
    end
  end
end
K.letter = letter
FONT['\u{2665}'] = {0, 0x0a, 0x1f, 0x1f, 0x0e, 0x04, 0}   -- a heart, for the love mood

-- a block letter bent by a warp (moods, the voice): each block of the 5 x 7 font moves on its own.
-- w = {sx, sy, shear, bend, lean, wave, ph, dx, dy}: sx, sy stretch; shear slants it (the top moves by
-- shear blocks); bend arches it (the outer columns move bend blocks down, up when negative); lean tilts
-- it (the right side moves lean blocks down); wave ripples the columns (wave blocks, at phase ph)
local function wletter(ch, cx, cy, h, color, w)
  local rows = FONT[(ch or '?'):upper()] or FONT['?']
  local p = max(1, floor(h / 7))
  local n = w.shear == 0 and w.bend == 0 and w.lean == 0 and 1 or max(1, min(3, p // 3))   -- sub-blocks
  local bw, bh = p * w.sx, max(0.5, p * w.sy)
  local ox, oy = cx + (w.dx or 0) - 2.5 * bw, cy + (w.dy or 0) - 3.5 * bh
  local sh = w.shear * p / 3                      -- x shift a block row away from the middle row
  for c = 0, 4 do
    local bit = 16 >> c
    for j = 0, n - 1 do                           -- each column in n slices, each bent on its own
      local f0, f1 = c + j / n, c + (j + 1) / n
      local u = ((f0 + f1) / 2 - 2.5) / 2
      local yc = (w.bend * u * u + w.lean * u) * p
      local x0, x1 = ox + f0 * bw, ox + f1 * bw
      local r = 1
      while r <= 7 do
        if rows[r] & bit ~= 0 then                -- a run down the column
          local s = r
          while r <= 7 and rows[r] & bit ~= 0 do r = r + 1 end
          if sh == 0 then
            local xa, ya = floor(x0), floor(oy + (s - 1) * bh + yc)
            gfx.rect(xa, ya, max(1, floor(x1) - xa), max(1, floor(oy + (r - 1) * bh + yc) - ya), color)
          else                                    -- slanted: in slices down the run too
            for q = (s - 1) * n, (r - 1) * n - 1 do
              local xs = -sh * ((q + 0.5) / n - 3.5)
              local xa, ya = floor(x0 + xs), floor(oy + q / n * bh + yc)
              gfx.rect(xa, ya, max(1, floor(x1 + xs) - xa), max(1, floor(oy + (q + 1) / n * bh + yc) - ya), color)
            end
          end
        else
          r = r + 1
        end
      end
    end
  end
end
K.wletter = wletter

-- Letters are animated like cartoon characters. Each mood and phase gives a pose (where a
-- letter is headed: stretch, slant, arch, tilt, offset) and how lively it is (bounce, tremble,
-- sway, breathing, a scan while Jarvis thinks, the voice while it speaks); every number of it
-- is a spring that follows the pose, so a change of mood squashes, overshoots and settles instead
-- of jumping. side: 1 the left eye, -1 the right one, 0 the middle (+x is toward the nose for the
-- left eye).
local POSE_KEYS = {'sx', 'sy', 'shear', 'bend', 'lean', 'dx', 'dy', 'bounce', 'tremble', 'sway', 'breathe',
  'scan', 'talk', 'glance', 'hop', 'beat'}
local function pose(mood, phase, side, mouth)
  local p = {sx = 1, sy = 1, shear = 0, bend = 0, lean = 0, dx = 0, dy = 0, bounce = 0, tremble = 0, sway = 0,
    breathe = 1, scan = 0, talk = 0, glance = 0, hop = 0, beat = 0}
  if mood == 'happy' then
    p.sx, p.sy, p.bend, p.dy, p.hop = 1.1, 0.88, mouth and -0.8 or -0.5, -2, 1
  elseif mood == 'sad' then
    p.sx, p.sy, p.bend, p.lean, p.dy, p.sway, p.breathe = 0.95, 0.9, 0.55, -0.45 * side, 8, 1, 0.6
  elseif mood == 'angry' then
    p.sx, p.sy, p.shear, p.lean, p.dy, p.tremble = 1.15, 0.85, -0.55 * side, 0.5 * side, 3, 1.5
  elseif mood == 'surprised' then
    p.sx, p.sy, p.dy = 0.8, 1.3, -10
  elseif mood == 'thinking' then
    p.shear, p.dx, p.dy, p.sway = 0.4, 6, side == -1 and -10 or -4, 1
  elseif mood == 'sleepy' then
    p.sx, p.sy, p.lean, p.dy, p.breathe = 1.1, 0.6, 0.3, 9, 3
  elseif mood == 'love' then
    p.bounce, p.beat = 2, 1
  else
    p.glance = mouth and 0 or 1                   -- neutral eyes look around now and then
  end
  if phase == 'listening' then
    p.sx, p.sy, p.dy, p.glance = p.sx * 0.95, p.sy * 1.08, p.dy - 3, 0
  elseif phase == 'thinking' then
    p.scan, p.glance = 1, 0
  elseif phase == 'speaking' then
    p.talk, p.glance = 1, 0
  end
  return p
end

-- one frame of a spring (stiff enough to follow in ~0.3 s, a little bouncy) toward a pose. A spring at
-- rest on its target costs nothing: Lua's doubles are software floats on the badge, so these loops are
-- the face's main cost.
local function spring(st, target, dt, stiff)
  local v = st.v
  local moving = false
  for _, key in ipairs(POSE_KEYS) do
    if abs(target[key] - st[key]) > 0.002 or abs(v[key]) > 0.002 then moving = true break end
  end
  if not moving then return end
  local k, c = stiff and 600 or 170, stiff and 40 or 13
  while dt > 0 do
    local h = min(dt, stiff and 0.02 or 0.033)
    for _, key in ipairs(POSE_KEYS) do
      local x = st[key]
      local a = (target[key] - x) * k - v[key] * c
      v[key] = v[key] + a * h
      st[key] = x + v[key] * h
    end
    dt = dt - h
  end
end

-- the warp to draw a letter with at time t: the spring's pose plus its motion right now
local function motion_warp(p, t, side, level, amount, mouth, order)
  local sx, sy, dx, dy, lean = p.sx, p.sy, p.dx, p.dy, p.lean
  local b = sin(t / 450)
  sy = sy * (1 + 0.035 * p.breathe * b)
  sx = sx * (1 - 0.025 * p.breathe * b)
  dy = dy - p.bounce * abs(sin(t / 170 + side * 0.8))
  local hop = max(0, sin(t / 150 - (order or 0) * 0.9))  -- happy: a wave of hops, T, I, D, B in turn
  dy = dy - p.hop * 10 * hop * hop
  local beat = max(0, sin(t / 140))                -- love: a heartbeat thump
  beat = 1 + 0.16 * p.beat * beat ^ 6
  sx, sy = sx * beat, sy * beat
  dx = dx + p.tremble * (((t // 45) % 3) - 1)
  dx = dx + 3 * p.sway * sin(t / 900)
  lean = lean + 0.15 * p.sway * sin(t / 700)
  dx = dx + 5 * p.scan * sin(t / 260)
  dy = dy - 2 * p.scan * abs(sin(t / 260))
  if p.talk > 0.01 then
    local v = level / 100
    if mouth then                                 -- the mouth opens with the voice, keeping its mass
      local st = 0.7 + v * 0.9
      sy, sx = sy * (1 + (st - 1) * p.talk), sx * (1 + (1 / sqrt(st) - 1) * p.talk)
    else                                          -- the eyes rise a little on loud syllables
      dy = dy - p.talk * v * 5
      sy = sy * (1 + p.talk * v * 0.12)
    end
  end
  if p.glance > 0.01 then                         -- a look aside every few seconds
    local cyc = t % 5300
    local dir = (t // 5300) % 2 == 0 and 1 or -1
    local g = cyc < 700 and 0 or cyc < 1500 and 1 or 0
    dx = dx + p.glance * g * 7 * dir
  end
  local a = amount
  return {sx = 1 + (sx - 1) * a, sy = 1 + (sy - 1) * a, shear = p.shear * a, bend = p.bend * a,
    lean = lean * a, wave = 0, ph = 0, dx = floor(dx * a + 0.5), dy = floor(dy * a + 0.5)}
end

-- shapes on the unit square (x, y in -1..1, y down)
local function heart(x, y)
  x, y = x * 1.25, -y * 1.25 + 0.3
  local a = x * x + y * y - 1
  return a * a * a - x * x * y * y * y <= 0
end
local SHAPES = {
  round = function(x, y) return x * x + y * y <= 1 end,
  oval = function(x, y) return x * x + y * y <= 1 end,
  rect = function(x, y) return abs(x) <= 1 and abs(y) <= 1 end,
  rounded = function(x, y)
    local a, b = max(0, abs(x) - 0.55), max(0, abs(y) - 0.55)
    return a * a + b * b <= 0.2025
  end,
  hex = function(x, y) return abs(y) <= 0.87 and abs(x) <= 1 - abs(y) * 0.577 end,
  diamond = function(x, y) return abs(x) + abs(y) <= 1 end,
  heart = heart,
}
-- what of the shape a mood keeps; u = x toward the nose
local MOODS = {
  neutral = function(f, x, y) return f(x, y) end,
  happy = function(f, x, y) return f(x, y) and not f(x * 0.9, y - 0.85) and y < 0.35 end,
  sad = function(f, x, y, u) return f(x, y) and y >= -0.15 - 0.55 * u end,
  angry = function(f, x, y, u) return f(x, y) and y >= -0.15 + 0.55 * u end,
  surprised = function(f, x, y) return f(x, y) and (not f(x / 0.62, y / 0.62) or f(x / 0.3, y / 0.3)) end,
  sleepy = function(f, x, y) return f(x, y * 5.5) and y > 0 end,
  thinking = function(f, x, y) return f(x, y) end,
  love = function(_, x, y) return heart(x, y) end,
}

-- One eye's outline for a mood (the left eye; the right one is drawn mirrored): at N heights across
-- the unit square, the x where the shape starts and stops, to a fraction of a pixel. xs holds them
-- all, height i's from at[i] to at[i + 1] - 1. Too costly for one frame (or the shell's start), it
-- is made a few heights at a time (outline_step) and kept.
local N = 49
local function outline(shape, mood, squint)
  local f = SHAPES[shape] or SHAPES.round
  if mood == 'love' then f = heart end
  local keep = MOODS[mood] or MOODS.neutral
  return {xs = {}, at = {}, i = 0, on = function(x, y)
    local yy = squint and (y + 0.3) * 1.8 or y
    return keep(f, x, yy, x) and true or false
  end}
end
local function outline_step(o, heights)
  local xs, at, on = o.xs, o.at, o.on
  for _ = 1, heights do
    if o.done then return true end
    local i = o.i + 1
    o.i = i
    at[i] = #xs + 1
    local y = -1 + 2 * (i - 1) / (N - 1)
    local was, px = false, -1.3
    for q = 0, 26 do
      local x = -1.3 + q * 0.1
      local now = on(x, y)
      if now ~= was then
        local lo, hi = px, x
        for _ = 1, 7 do
          local mid = (lo + hi) / 2
          if on(mid, y) == was then lo = mid else hi = mid end
        end
        xs[#xs + 1] = (lo + hi) / 2
        was = now
      end
      px = x
    end
    if was then xs[#xs + 1] = 1.3 end
    if i == N then at[N + 1], o.done, o.on = #xs + 1, true, nil end
  end
  return o.done
end

-- Draw an outline at cx, cy, hw x hh pixels from its centre: a strip between each two heights, one
-- gfx.poly of them all, which the kernel fills with smooth edges as one shape. The eyes were blocks
-- four or five pixels tall: a staircase on every curve.
local Q = {}
local function draw_outline(o, cx, cy, hw, hh, mirror, color)
  if not o or hh < 0.3 or hw < 0.5 then return end
  local xs, at, q = o.xs, o.at, 0
  local sx, step = mirror and -hw or hw, 2 * hh / (N - 1)
  local ya = cy - hh
  for i = 1, N - 1 do
    local yb = ya + step
    local a0, b0 = at[i], at[i + 1]
    local na, nb = b0 - a0, at[i + 2] - b0
    local ym = na == nb and yb or (ya + yb) / 2       -- (an edge appears: each height its half)
    for j = 0, na - 1, 2 do
      local l, r = xs[a0 + j], xs[a0 + j + 1]
      local l2, r2 = l, r
      if na == nb then l2, r2 = xs[b0 + j], xs[b0 + j + 1] end
      Q[q + 1], Q[q + 2], Q[q + 3], Q[q + 4] = cx + l * sx, ya, cx + r * sx, ya
      Q[q + 5], Q[q + 6], Q[q + 7], Q[q + 8] = cx + r2 * sx, ym, cx + l2 * sx, ym
      q = q + 8
    end
    if na ~= nb then
      for j = 0, nb - 1, 2 do
        local l, r = xs[b0 + j], xs[b0 + j + 1]
        Q[q + 1], Q[q + 2], Q[q + 3], Q[q + 4] = cx + l * sx, ym, cx + r * sx, ym
        Q[q + 5], Q[q + 6], Q[q + 7], Q[q + 8] = cx + r * sx, yb, cx + l * sx, yb
        q = q + 8
      end
    end
    ya = yb
  end
  for k = #Q, q + 1, -1 do Q[k] = nil end
  if q >= 8 then gfx.poly(Q, color, 4) end
end

-- ------------------------------------------------------------ backgrounds
local BG = {}
function BG.solid(S) gfx.clear(S.bg) end
function BG.grid(S, t)
  gfx.clear(S.bg)
  local g = S.gap or 20
  local off = floor(t * S.speed / 60) % g
  for x = 0, 239, g do gfx.rect(x, 0, 1, 240, S.dim) end
  for y = off, 239, g do gfx.rect(0, y, 240, 1, S.dim) end
end
function BG.dots(S, t)
  gfx.clear(S.bg)
  local g = S.gap or 24
  local off = floor(t * S.speed / 80) % g
  for x = g // 2, 239, g do
    for y = (g // 2 + off) % g, 239, g do gfx.rect(x, y, 2, 2, S.dim) end
  end
end
function BG.stripes(S, t)
  local off = floor(t * S.speed / 50) % 30
  for i = -1, 7 do gfx.rect(0, i * 30 + off, 240, 30, S.bands[i % 8 + 1]) end
end
function BG.plasma(S, t)
  local tt = t * S.speed / 900
  for y = 0, 239, 12 do
    local a = 0.5 + 0.5 * sin(y / 31 + tt) * sin(y / 53 - tt * 0.7 + 1)
    gfx.rect(0, y, 240, 12, mix(S.color, S.color2, a))
  end
end
function BG.stars(S, t)
  gfx.clear(S.bg)
  for i = 1, S.count do
    local p = S.pts[i]
    local x = floor((p[1] + t * S.speed * p[3] / 40) % 240)
    gfx.rect(x, p[2], p[3], p[3], p[3] > 1 and S.color or S.dim)
  end
end
function BG.rain(S, t)
  gfx.clear(S.bg)
  local G, n = S.glyphs, #S.glyphs
  for i = 1, #S.cols do
    local c = S.cols[i]
    local head = floor((c.y0 + t * c.v * S.speed / 1000) % 300) - 30
    for k = 0, 7 do
      local y = head - k * 15
      if y > -15 and y < 240 then
        local g = G[(c.seed + (y // 15) * 7 + (t // 180) * (k == 0 and 1 or 0)) % n + 1]
        gfx.text(c.x, y, g, k == 0 and S.head or S.trail[k], 16)
      end
    end
  end
end
function BG.honeycomb(S, t)
  gfx.clear(S.bg)
  local cells, n = S.cells, #S.cells
  for i = 1, n do local c = cells[i] gfx.rect(c[1] - 7, c[2] - 6, 14, 12, S.dim) end
  local hot = (t // 260) % n                      -- three cells light up in turn (copies of the data)
  for _, k in ipairs({hot, (hot * 7) % n, (hot * 13) % n}) do
    local c = cells[k + 1]
    gfx.rect(c[1] - 7, c[2] - 6, 14, 12, S.color)
  end
end
function BG.radar(S, t)
  gfx.clear(S.bg)
  for i = 1, #S.ring do local p = S.ring[i] gfx.rect(p[1], p[2], 2, 2, S.dim) end
  gfx.rect(0, 119, 240, 1, S.dim)
  gfx.rect(119, 0, 1, 240, S.dim)
  local a = t * S.speed / 700
  for r = 8, 116, 6 do
    gfx.rect(floor(120 + r * sin(a)), floor(120 - r * math.cos(a)), 3, 3, S.color)
  end
end
function BG.terminal(S, t)
  gfx.clear(S.bg)
  local lines, n = S.text, #S.text
  local off = floor(t * S.speed / 90) % 22
  for i = 0, 11 do
    local s = lines[(i + floor(t * S.speed / 1980)) % n + 1]
    gfx.text(6, 238 - i * 22 - off, s, S.dim, 16)
  end
end

local function setup_bg(spec, pal)
  local b = spec.background or {}
  local S = {kind = BG[b.kind] and b.kind or 'solid', bg = pal.bg, dim = col(b.dim, pal.dim),
             color = col(b.color, mix(pal.bg, pal.main, 0.55)), color2 = col(b.color2, pal.accent),
             speed = num(b.speed, 1, 0, 4), density = num(b.density, 0.7, 0.1, 1), scanlines = b.scanlines,
             gap = b.gap and floor(num(b.gap, 20, 10, 48)) or nil}
  if S.kind == 'rain' then
    S.glyphs = {}
    for _, c in utf8.codes(tostring(b.glyphs or '01')) do S.glyphs[#S.glyphs + 1] = utf8.char(c) end
    if #S.glyphs == 0 then S.glyphs = {'0', '1'} end
    S.head = col(b.head, mix(pal.main, 0xffffff, 0.6))
    S.trail = {}
    for k = 1, 7 do S.trail[k] = mix(S.color, pal.bg, k / 8) end
    S.cols = {}
    local n = floor(6 + 12 * S.density)
    for i = 1, n do
      S.cols[i] = {x = floor((i - 0.5) * 240 / n) - 4, y0 = (i * 97) % 300, v = 50 + (i * 37) % 70, seed = i * 5}
    end
  elseif S.kind == 'stars' then
    S.count, S.pts = floor(15 + 35 * S.density), {}
    for i = 1, S.count do S.pts[i] = {(i * 71) % 240, (i * 113) % 240, 1 + (i % 3 == 0 and 1 or 0)} end
    S.color = col(b.color, pal.accent)
  elseif S.kind == 'honeycomb' then
    S.cells = {}
    for row = 0, 8 do
      for c = 0, 7 do
        S.cells[#S.cells + 1] = {14 + c * 30 + (row % 2) * 15, 12 + row * 27}
      end
    end
    S.color = col(b.color, pal.main)
  elseif S.kind == 'radar' then
    S.ring = {}
    for _, r in ipairs({40, 80, 114}) do
      for i = 0, r // 4 do
        local a = i / (r // 4) * 6.2832
        S.ring[#S.ring + 1] = {floor(120 + r * sin(a)), floor(120 + r * math.cos(a))}
      end
    end
    S.color = col(b.color, pal.main)
  elseif S.kind == 'terminal' then
    S.text = {}
    for _, s in ipairs(type(b.text) == 'table' and b.text or {}) do S.text[#S.text + 1] = tostring(s):sub(1, 40) end
    if #S.text == 0 then S.text = {'> ready', '> _'} end
  elseif S.kind == 'stripes' or S.kind == 'plasma' then
    S.color = col(b.color, mix(pal.bg, pal.main, 0.4))
    S.bands = {}
    for i = 1, 8 do S.bands[i] = mix(S.color, S.color2, (i - 1) / 7) end
  end
  S.scan = mix(pal.bg, 0, 0.5)
  return S
end

-- ------------------------------------------------------------ the style
function K.new(spec)
  spec = type(spec) == 'table' and spec or {}
  local p = spec.palette or {}
  local pal = {bg = col(p.bg, 0x000000), main = col(p.main, 0x35c7e8)}
  pal.accent = col(p.accent, mix(pal.main, 0xffffff, 0.5))
  pal.dim = col(p.dim, mix(pal.bg, pal.main, 0.22))
  pal.tear = mix(pal.accent, 0x5ac8fa, 0.6)          -- (tears are a little blue whatever the style)
  local S = setup_bg(spec, pal)
  local e = spec.eyes or {}
  local shape = (SHAPES[e.shape] or e.shape == 'glyph' or e.shape == 'letter') and e.shape or 'round'
  local size = floor(num(e.size, 48, 16, 90))
  local gap = floor(num(e.gap, 76, 30, 120))
  local ey = floor(num(e.y, 104, 60, 150))
  local ew, eh = size, shape == 'oval' and floor(size * 1.35) or (shape == 'hex' and floor(size * 0.87) or size)
  local m = spec.mouth or {}
  local mshape = m.shape or 'line'
  local mw = floor(num(m.width, 44, 10, 140))
  local my = floor(num(m.y, ey + 66, 120, 225))
  local mo = spec.motion or {}
  local blink = floor(num(mo.blink, 4200, 0, 20000))
  local bob, bob_speed = num(mo.bob, 0, 0, 20), num(mo.bob_speed, 1, 0.1, 5)
  local pulse, jitter = mo.voice_pulse ~= false, num(mo.jitter, 0, 0, 8)
  local morph = num(mo.morph, 1, 0, 2)               -- how much letters bend with the mood
  local brows = spec.brows or 'mood'
  local moods = type(spec.moods) == 'table' and spec.moods or {}
  local extras = type(spec.extras) == 'table' and spec.extras or {}
  local cache = {}
  local anim, last_cycle = {}, nil                               -- the letters' springs, by element
  local function animated(id, mood, phase, level, t, dt, side, mouth, order)
    local target = pose(mood, phase, side, mouth)
    local st = anim[id]
    if not st then
      st = {v = {}}
      for _, key in ipairs(POSE_KEYS) do st[key], st.v[key] = target[key], 0 end
      anim[id] = st
    end
    spring(st, target, dt, mouth and phase == 'speaking')
    return motion_warp(st, t, side, level, morph, mouth, order)
  end

  -- A letter as a swarm of blocks: every lit block of the 5 x 7 font is a particle on its own
  -- spring, heading for where the letter's pose puts it. When the glyph changes (T to O when
  -- surprised, to > < when angry, to hearts in love) the blocks fly over to the new shape one
  -- after another; a kick scatters them and they snap back. fx: eq (the voice: the mouth's
  -- columns open like a level meter), ripple (listening), spin (a lit block runs round the
  -- letter: thinking), accent (its colour).
  local swarms = {}
  local TX, TY = {}, {}
  local function kick(P, strength, radial, cx, cy)
    for i = 1, P.n do
      local r1 = ((i * 7919 + P.seed) % 1000) / 1000 - 0.5
      local r2 = ((i * 104729 + P.seed * 3) % 1000) / 1000 - 0.5
      if radial then
        local ddx, ddy = P.x[i] - cx, P.y[i] - cy
        local d = sqrt(ddx * ddx + ddy * ddy) + 1
        P.vx[i], P.vy[i] = P.vx[i] + ddx / d * strength * (0.6 + r1), P.vy[i] + ddy / d * strength * (0.6 + r2)
      else
        P.vx[i], P.vy[i] = P.vx[i] + r1 * strength, P.vy[i] + r2 * strength
      end
    end
    P.seed = (P.seed * 31 + 17) % 9973
    P.rest = false
  end
  local function swarm(id, glyph, cx, cy, h, color, w, dt, fx, t)
    local rows = FONT[glyph:upper()] or FONT[glyph] or FONT['?']
    local p = max(1, floor(h / 7))
    local bw, bh = p * w.sx, max(0.6, p * w.sy)
    local ox, oy = cx + w.dx, cy + w.dy
    local n, eq, ripple = 0, fx and fx.eq or 0, fx and fx.ripple or 0
    for r = 1, 7 do
      local bits = rows[r]
      if bits ~= 0 then
        local v = r - 4
        for c = 0, 4 do
          if bits & (16 >> c) ~= 0 then
            n = n + 1
            local u = (c - 2) / 2
            local open = 1
            if eq > 0 then open = 1 + eq * (0.35 + 0.65 * abs(sin(t / 70 + c * 1.7))) end
            TX[n] = (c - 2) * bw - w.shear * p * v / 3     -- (relative to the letter: a bob moves
            TY[n] = v * bh * open + (w.bend * u * u + w.lean * u) * p + ripple * 2 * sin(t / 110 - c * 1.1)   -- it, not its springs)
          end
        end
      end
    end
    if n == 0 then return end
    local sw, sh = max(1, floor(bw + 0.999)), max(1, floor(bh + 0.999))
    local P = swarms[id]
    if not P then
      P = {x = {}, y = {}, vx = {}, vy = {}, n = 0, seed = #id * 97 + 13, glyph = glyph}
      swarms[id] = P
    end
    while P.n < n do                              -- new blocks start where the letter already is
      local i = P.n + 1
      local src = P.n > 0 and ((i - 1) % P.n + 1) or nil
      P.x[i], P.y[i] = src and P.x[src] or TX[i], src and P.y[src] or TY[i]
      P.rest = false
      P.vx[i], P.vy[i] = 0, 0
      P.n = i
    end
    if P.glyph ~= glyph then                      -- a new shape: a little burst to set them off
      P.glyph = glyph
      kick(P, 120, true, 0, 0)
      P.rest = false
    end
    if P.rest then                                -- at rest it follows the letter's gentle sway as is;
      for i = 1, P.n do                           -- only a real move sets the springs going again
        local j = (i - 1) % n + 1
        if abs(P.x[i] - TX[j]) + abs(P.y[i] - TY[j]) > 1.5 then P.rest = false break end
      end
      if P.rest then
        for i = 1, P.n do
          local j = (i - 1) % n + 1
          P.x[i], P.y[i] = TX[j], TY[j]
        end
      end
    end
    if not P.rest then
      local still = true
      for i = 1, P.n do                           -- springs, each a little different: a cascade
        local j = (i - 1) % n + 1
        local k, c = 230 + (i * 37) % 120, 19
        local x, y, vx, vy = P.x[i], P.y[i], P.vx[i], P.vy[i]
        local left = dt
        while left > 0 do
          local hh = min(left, 0.033)
          vx = vx + ((TX[j] - x) * k - vx * c) * hh
          vy = vy + ((TY[j] - y) * k - vy * c) * hh
          x, y = x + vx * hh, y + vy * hh
          left = left - hh
        end
        if abs(TX[j] - x) + abs(TY[j] - y) > 0.3 or abs(vx) + abs(vy) > 2 then still = false end
        P.x[i], P.y[i], P.vx[i], P.vy[i] = x, y, vx, vy
      end
      if still then                               -- settled: snap home and stop integrating
        for i = 1, P.n do
          local j = (i - 1) % n + 1
          P.x[i], P.y[i], P.vx[i], P.vy[i] = TX[j], TY[j], 0, 0
        end
        P.rest = true
      end
    end
    local spin = fx and fx.spin and (t // 70) % P.n + 1 or 0
    for i = 1, P.n do
      gfx.rect(floor(ox + P.x[i] - sw / 2), floor(oy + P.y[i] - sh / 2), sw, sh,
        (i == spin or i == spin - 1) and fx.accent or color)
    end
    return P
  end

  local pending = {}                              -- outlines being made, a few heights a frame
  local function eye_outline(mood, eshape, squint)
    local key = mood .. eshape .. (squint and 's' or '')
    local o = cache[key]
    if not o then
      o = outline(eshape, mood, squint)
      cache[key] = o
      pending[#pending + 1] = o
    end
    if o.done then return o end
    if pending[1] ~= o then                        -- (wanted on screen: it is made first, and faster)
      for j = #pending, 1, -1 do if pending[j] == o then table.remove(pending, j) end end
      table.insert(pending, 1, o)
    end
    o.wanted = true
    local plain = cache['neutral' .. eshape]       -- (until it is made: the plain eye)
    return plain and plain.done and plain or nil
  end
  local base = SHAPES[shape] and shape or 'round'
  cache['neutral' .. base] = outline(base, 'neutral', false)
  outline_step(cache['neutral' .. base], N)         -- (now: the face's first frame needs it)
  for mood in pairs(MOODS) do
    local es = type(moods[mood]) == 'table' and moods[mood].eyes or shape
    if SHAPES[es] then eye_outline(mood, es, false) end
  end
  if SHAPES[shape] then eye_outline('thinking', shape, true) end
  eye_outline('love', 'heart', false)
  local function make_some()                      -- each frame: four more heights of the next one
    local o = pending[1]
    if o and outline_step(o, o.wanted and 6 or 4) then table.remove(pending, 1) end
  end

  -- What each eye shows when the mood changes: a quick blink, closing on the old shape and opening
  -- on the new (220 ms); the eyes jumped from round to crescent at once. (Blending the shapes edge
  -- by edge left holes and stray pieces half way.) Returns the outline and how open it is (0..1).
  local MORPH_MS, shown = 220, {}
  local function eye_now(i, target, t)
    local m = shown[i]
    if not m then m = {to = target} shown[i] = m end
    if target and target ~= m.to then
      local open = 1
      if m.from then                              -- (mid-way: from how far it already closed)
        local f = (t - m.t0) / MORPH_MS
        if f < 0.5 then open = 1 - f * 2 else m.from = m.to open = 0 end
      end
      m.from, m.to, m.t0 = m.from or m.to, target, t - (1 - open) * MORPH_MS / 2
    end
    if m.from then
      local f = (t - m.t0) / MORPH_MS
      if f >= 1 or f < 0 then m.from = nil
      elseif f < 0.5 then return m.from, max(0.08, 1 - f * 2)
      else return m.to, max(0.08, f * 2 - 1) end
    end
    return m.to, 1
  end

  local MOOD_GLYPHS = {surprised = {'O', 'O'}, angry = {'>', '<'}, sleepy = {'-', '-'},
    love = {'\u{2665}', '\u{2665}'}}
  local function draw_eye(i, cx, cy, mood, mm, color, k, scale, t, phase, level, dt)
    local eshape = mm.eyes or shape
    if eshape == 'glyph' or eshape == 'letter' then
      local w = animated('e' .. i, mood, phase, level, t, dt, i == 1 and 1 or -1, false, i == 1 and 0 or 2)
      w.sy, w.sx = w.sy * k, w.sx * (1 + (1 - k) * 0.3)      -- a blink squashes the letter
      local g
      if eshape == 'letter' then
        local L = mm.letters or e.letters or {'O', 'O'}
        g = tostring(L[i] or L[1] or 'O')
      else
        g = tostring(mm.glyph or e.glyph or 'O')
      end
      if not mm.letters and not mm.glyph and morph > 0 and MOOD_GLYPHS[mood] and FONT[g:upper()] then
        g = MOOD_GLYPHS[mood][i]                  -- the blocks fly into the mood's shape
      end
      if not FONT[g:upper()] and not FONT[g] then -- (a character the block font lacks: plain text)
        if w.sy < 0.5 then gfx.rect(cx - 14, cy, 28, 4, color)
        else
          local big = not g:find('[\128-\255]')     -- (size 32 has English letters and digits only)
          gfx.text(cx, cy - (big and 16 or 8), g, color, big and 32 or 16, 'center')
        end
        return w
      end
      if morph == 0 then
        if mood == 'sleepy' then w.sy = 0.25 * k elseif mood == 'happy' then w.sy = 0.6 * k end
        wletter(g, cx, cy, floor(size * scale), color, w)
        return w
      end
      local P = swarm('e' .. i, g, cx, cy, floor(size * scale), color, w, dt,
        {ripple = phase == 'listening' and 1 or 0, spin = mood == 'thinking' and i == 2, accent = pal.accent}, t)
      w.swarm = P
      return w
    end
    local squint = mood == 'thinking' and i == 2
    local o, open = eye_now(i, eye_outline(mood, eshape, squint), t)
    draw_outline(o, cx, cy, ew / 2 * scale, eh / 2 * k * open * scale, i == 2, color)
    if e.highlight ~= false and k * open > 0.6 and (mood == 'neutral' or mood == 'surprised' or mood == 'thinking') then
      local hr = max(2, floor(size * 0.08 * scale))         -- a round glint, up and to the left
      gfx.circle(cx - floor(ew * 0.22 * scale), cy - floor(eh * 0.22 * scale), hr, pal.accent, true)
    end
  end

  local function draw_brow(i, cx, cy, mood, color, glyph_mood)
    if glyph_mood and mood == 'angry' then return end   -- (> < say it already)
    local show = brows == 'always' or (brows == 'mood' and (mood == 'angry' or mood == 'sad' or mood == 'surprised'
      or mood == 'thinking'))
    if not show or brows == 'none' then return end
    local bw, th = floor(ew * 0.9), max(3, floor(size / 12))
    local by = cy - floor(eh / 2) - 12 - (mood == 'surprised' and 8 or 0)
    local inner = i == 1 and 1 or -1              -- toward the nose
    local tilt = mood == 'angry' and 6 or mood == 'sad' and -6 or 0
    if mood == 'thinking' and i == 1 then by = by - 6 end
    local h = th // 2                             -- one slanted stroke, round at its ends
    gfx.line(cx - bw // 2 + h, by + h - inner * tilt // 2, cx + bw // 2 - h, by + h + inner * tilt // 2, color, th)
  end

  local function curve(cx, cy, w, bend, color, th)          -- a smooth stroke through 9 points
    local n, h = 8, th // 2
    local w2 = w - th
    local px, py
    for i = 0, n do
      local u = i / n * 2 - 1
      local x, y = floor(cx - w2 / 2 + i * w2 / n + 0.5), floor(cy + h - bend * (u * u - 0.5) + 0.5)
      if px then gfx.line(px, py, x, y, color, th) end
      px, py = x, y
    end
  end

  local function draw_mouth(mood, phase, level, color, t, mm, dt)
    local ms = mm.mouth or mshape
    if phase == 'speaking' then
      local o = 4 + floor(level * 0.32)
      if ms == 'letter' then
        local w = animated('m', mood, phase, level, t, dt, 0, true, 3)
        if morph == 0 then wletter(tostring(m.letter or 'O'), 120, my, 28, color, w)
        else swarm('m', tostring(m.letter or 'O'), 120, my, 28, color, w, dt, {eq = level / 100}, t) end
      else
        gfx.rect(120 - floor(mw * 0.3), my - o // 2, floor(mw * 0.6), o, color, min(o // 2, 8))
      end
      return
    end
    if ms == 'none' then return end
    if ms == 'letter' then
      local w = animated('m', mood, phase, level, t, dt, 0, true, 3)
      if morph == 0 then
        w.sy = mood == 'surprised' and 1.3 or mood == 'sleepy' and 0.4 or 1
        wletter(tostring(m.letter or 'I'), 120, my, 28, color, w)
      else
        swarm('m', tostring(m.letter or 'I'), 120, my, 28, color, w, dt, nil, t)
      end
      return
    end
    local th = max(3, floor(mw / 14))
    if mood == 'thinking' or ms == 'dots' then
      local k = (t // 300) % 3
      for i = 0, 2 do gfx.circle(109 + i * 12, my, 4, (i == k or ms == 'dots' and mood ~= 'thinking') and color or S.dim, true) end
    elseif mood == 'surprised' then
      gfx.circle(120, my, 9, color, false, 3)
    elseif mood == 'love' then
      draw_outline(eye_outline('love', 'heart', false), 120, my, ew / 2 * 0.35, eh / 2 * 0.35, false, color)
    elseif ms == 'wave' then
      local px, py
      for i = 0, 10 do
        local x, y = floor(120 - mw / 2 + th / 2 + i * (mw - th) / 10 + 0.5), floor(my + th / 2 + 4 * sin(i * 0.9 + t / 220) + 0.5)
        if px then gfx.line(px, py, x, y, color, th) end
        px, py = x, y
      end
    else
      local bend = mood == 'happy' and 14 or mood == 'sad' and -12 or 0
      local w = mood == 'sleepy' and floor(mw * 0.5) or mw
      if mood == 'angry' then th = th + 2 end
      if ms == 'curve' and bend == 0 then bend = 4 end
      curve(120, my, w, bend, color, th)
    end
  end

  local function draw_extras(color, mood, phase, level, t, dt)
    for n, x in ipairs(extras) do
      local c = col(x.color, color)
      local px, py = floor(num(x.x, 120, 0, 239)), floor(num(x.y, 120, 0, 239))
      if x.kind == 'letter' then
        local side = px < 100 and 1 or px > 140 and -1 or 0
        local w = animated('x' .. n, mood, phase, level, t, dt, side, false, 1)
        if morph == 0 then wletter(tostring(x.value or 'T'), px, py, floor(num(x.size, 28, 7, 90)), c, w)
        else swarm('x' .. n, tostring(x.value or 'T'), px, py, floor(num(x.size, 28, 7, 90)), c, w, dt, nil, t) end
      elseif x.kind == 'glyph' then
        local g = tostring(x.value or '*')
        local big = not g:find('[\128-\255]')
        gfx.text(px, py - (big and 16 or 8), g, c, big and 32 or 16, 'center')
      elseif x.kind == 'text' then gfx.text(px, py - 8, tostring(x.value or ''):sub(1, 30), c, 16, 'center') end
    end
  end

  local style = {}
  function style.background() return S.bg end   -- (around the face: the round screen's rim)
  function style.draw(s, dt)
    local t, mood, phase, level = s.t or 0, s.mood or 'neutral', s.phase or 'idle', s.level or 0
    make_some()
    local fdt = min(0.1, max(0, (s.dt or dt or 33) / 1000))
    local mm = type(moods[mood]) == 'table' and moods[mood] or {}
    local color = col(mm.color, pal.main)
    if mm.background_color then S.bg = col(mm.background_color, pal.bg) else S.bg = pal.bg end
    BG[S.kind](S, t)
    if S.scanlines then
      for y = 0, 239, 4 do gfx.rect(0, y, 240, 1, S.scan) end
    end
    draw_extras(color, mood, phase, level, t, fdt)
    local k = 1                                   -- blink: the eyes close for 150 ms
    if blink > 0 and mood ~= 'sleepy' then
      local b = t % blink
      if b < 150 then k = max(0.1, abs(b - 75) / 75) end
    end
    local scale = 1
    if pulse and phase == 'speaking' then scale = 1 + level / 400 end
    local dy = bob > 0 and floor(bob * sin(t * bob_speed / 400)) or 0
    local jx = jitter > 0 and (t // 90) % 11 == 0 and floor(jitter * sin(t)) or 0
    local E = {}
    for i = 1, 2 do
      local cx, cy = 120 + (i == 1 and -1 or 1) * gap // 2 + jx, ey + dy
      local w = draw_eye(i, cx, cy, mood, mm, color, k, scale, t, phase, level, fdt)
      E[i] = {x = cx + (w and w.dx or 0), y = cy + (w and w.dy or 0), swarm = w and w.swarm}
      draw_brow(i, E[i].x, E[i].y, mood, color, w and w.swarm and MOOD_GLYPHS[mood])
    end
    draw_mouth(mood, phase, level, col(m.color, color), t, mm, fdt)
    -- the little shows around the letters
    if morph > 0 then
      local half = floor(size / 2)
      if mood == 'sad' then                       -- a tear falls from each eye
        for i = 1, 2 do
          local q = E[i]
          local ph = ((t + i * 700) % 1500) / 1500
          local tx, ty = floor(q.x + (i == 1 and 10 or -10)), floor(q.y + half + 4 + ph * ph * 80)
          local tc = mix(pal.tear, S.bg, ph * 0.7)
          gfx.circle(tx, ty + 2, 2, tc, true) gfx.circle(tx, ty + 7, 4, tc, true)
        end
      elseif mood == 'sleepy' then                -- z z Z drift up
        for q = 0, 2 do
          local ph = (t / 2200 + q / 3) % 1
          local zs = 14 + floor(ph * 21)
          gfx.text(floor(E[2].x + 12 + ph * 26), floor(E[2].y - 26 - ph * 62 - zs / 2), 'Z', mix(color, S.bg, ph * ph), zs, 'center')
        end
      elseif mood == 'love' then                  -- small hearts float up
        for q = 0, 1 do
          local ph = (t / 1700 + q / 2) % 1
          local hs = (14 + ph * 14) / 2
          draw_outline(eye_outline('love', 'heart', false), 120 + sin(ph * 6 + q * 2) * 50, 225 - ph * 170, hs, hs,
            false, mix(color, S.bg, ph * ph))
        end
      end
      if phase == 'thinking' then                 -- replication: a block of data hops eye to eye
        local cyc, ph = t // 700, (t % 700) / 700
        local a, b = E[cyc % 2 + 1], E[(cyc + 1) % 2 + 1]
        for tr = 0, 2 do
          local f = max(0, ph - tr * 0.07)
          local x = a.x + (b.x - a.x) * f
          local y = a.y - half - 14 - sin(math.pi * f) * 30
          local sz = 7 - tr * 2
          gfx.rect(floor(x - sz / 2), floor(y - sz / 2), sz, sz, tr == 0 and pal.accent or mix(pal.accent, S.bg, tr * 0.35), sz // 3)
        end
      end
      if mood == 'neutral' and phase == 'idle' then   -- now and then a letter rebalances
        local cyc = t // 6500
        if last_cycle and cyc ~= last_cycle and E[cyc % 2 + 1].swarm then kick(E[cyc % 2 + 1].swarm, 420, false) end
        last_cycle = cyc
      end
    end
  end
  -- When the face would draw the same picture as its last frame, a key for it (else nil): the shell keeps
  -- its canvas then, and the kernel neither calls draw nor repaints (a face frame took about 60 ms, a
  -- third of a core at 5 frames a second, though between blinks a plain face does not move). Only the
  -- plain case: idle, a solid background, no bob or jitter, no blink under way, outline eyes not changing
  -- shape, a mouth and mood that do not move with time, nothing still being made.
  local STILL_MOUTH = {line = true, curve = true, none = true, dots = true}
  function style.still(s)
    local t, mood = s.t or 0, s.mood or 'neutral'
    if (s.phase or 'idle') ~= 'idle' or S.kind ~= 'solid' or bob > 0 or jitter > 0 or #extras > 0
        or pending[1] then return nil end
    if blink > 0 and mood ~= 'sleepy' and t % blink < 150 then return nil end
    local mm = type(moods[mood]) == 'table' and moods[mood] or {}
    local eshape, ms = mm.eyes or shape, mm.mouth or mshape
    if not SHAPES[eshape] or not STILL_MOUTH[ms] or mood == 'thinking' then return nil end
    if morph > 0 and (mood == 'sad' or mood == 'sleepy' or mood == 'love') then return nil end
    for i = 1, 2 do
      local m = shown[i]
      if not m or m.from then return nil end      -- (not drawn yet, or changing shape)
    end
    return mood .. '|' .. eshape .. '|' .. ms
  end
  return style
end

-- A spec kept as text (the shell's store keeps strings): a line "path=value" each, a list's items by
-- number ("extras.1.kind='letter"); a text value starts with ' (so "01" stays text, never the number 1)
-- and keeps a line break as \n; a number, true and false are as Lua writes them. Jarvis checks a spec
-- before it comes (server/jarvis/face.py).
function K.pack(spec, path, out)
  out = out or {}
  local keys = {}
  for k in pairs(spec) do keys[#keys + 1] = k end
  table.sort(keys, function(a, b) return tostring(a) < tostring(b) end)
  for _, k in ipairs(keys) do
    local v, p = spec[k], path and path .. '.' .. tostring(k) or tostring(k)
    if type(v) == 'table' then K.pack(v, p, out)
    elseif type(v) == 'string' then out[#out + 1] = p .. "='" .. v:gsub('\\', '\\\\'):gsub('\n', '\\n')
    else out[#out + 1] = p .. '=' .. tostring(v) end
  end
  return path and out or table.concat(out, '\n')
end
function K.unpack(text)
  if type(text) ~= 'string' or text == '' then return nil end
  local spec = {}
  for line in text:gmatch('[^\n]+') do
    local path, v = line:match('^([^=]+)=(.*)$')
    if path then
      local value
      if v:sub(1, 1) == "'" then value = v:sub(2):gsub('\\(.)', function(c) return c == 'n' and '\n' or c end)
      elseif v == 'true' or v == 'false' then value = v == 'true'
      else value = tonumber(v) or v end
      local t, keys = spec, {}
      for k in path:gmatch('[^.]+') do keys[#keys + 1] = tonumber(k) or k end
      for i = 1, #keys - 1 do
        if type(t[keys[i]]) ~= 'table' then t[keys[i]] = {} end
        t = t[keys[i]]
      end
      t[keys[#keys]] = value
    end
  end
  return spec
end

return K
