-- chrome: the shell's screens and their input, on the ui library. A screen is built by calling these
-- helpers inside C.build(fn): each adds nodes (square coordinates, or the round screen's after
-- C.wide(true)); the shell shows what they built with ui.show. Hits, captures and the drift a press
-- may make are the shell's input policy over the targets last shown.
local _, rt = ...
local ui = use 'ui'
local W = use 'lang'                       -- the words drawn here (titles, rows, buttons) are said in it
local C = {}
for k, v in pairs(ui.colors) do C[k] = v end
C.zones = ui.zones
-- s as it fits width at size; suffix: what ends it ('...' when s is cut and none is given).
C.fit = function(s, size, width, suffix)
  s, size = tostring(s or ''), size or 16
  if not width then return s .. (suffix or '') end
  if suffix == nil then return (ui.fit(s, size, width)) end
  if gfx.measure(s .. suffix, size) <= width then return s .. suffix end
  local lo, hi = 0, #s
  local function prefix(n)
    while n > 0 and (s:byte(n + 1) or 0) & 0xc0 == 0x80 do n = n - 1 end
    return s:sub(1, n)
  end
  while lo < hi do
    local n = (lo + hi + 1) // 2
    if gfx.measure(prefix(n) .. suffix, size) <= width then lo = n else hi = n - 1 end
  end
  return prefix(lo) .. suffix
end
C.lines = function(text, size, width, limit) return (ui.lines(text, size, width, limit)) end
C.readout = ui.readout

-- ------------------------------------------------------------------ building a screen
local out, origin = nil, 60
local function put(n) out[#out + 1] = n end

-- The nodes fn(...) adds, in the round screen's coordinates.
function C.build(fn, ...)
  local saved, at = out, origin
  out, origin = {}, 60
  fn(...)
  local list = out
  out, origin = saved, at
  return list
end
-- Coordinates of the round screen (true) or of the square in its middle (false).
function C.wide(on) origin = on and 0 or 60 end
function C.add(node) put(node) end

-- A surface (card, tile, button, track): round unless r says otherwise. Every square-cornered card found
-- on the badge was a C.box whose radius was left out; C.rect is for what is square on purpose (a hairline,
-- a bar of a glyph, a band cleared to the background).
C.ROUND = 14
function C.box(x, y, w, h, color, r)
  put(ui.rect{x = x + origin, y = y + origin, w = w, h = h, color = color, radius = r or math.min(C.ROUND, h // 2, w // 2)})
end
function C.rect(x, y, w, h, color) put(ui.rect{x = x + origin, y = y + origin, w = w, h = h, color = color}) end
function C.line(x1, y1, x2, y2, color, width)
  put(ui.line{x1 = x1 + origin, y1 = y1 + origin, x2 = x2 + origin, y2 = y2 + origin, color = color, width = width})
end
function C.circle(x, y, r, color, fill, width)
  put(ui.circle{x = x + origin, y = y + origin, r = r, color = color, fill = fill, width = width})
end
function C.label(x, y, s, color, size, width, align)
  size, align = size or 16, align or 'center'
  local t = tostring(s or '')
  if width then t = C.fit(t, size, width) end
  put(ui.label{x = x + origin, y = y + origin, text = t, color = color or C.ink, size = size, align = align})
  return (gfx.measure(t, size))
end
function C.target(x, y, w, h, id, pad)
  if id ~= nil then put(ui.target{x = x + origin, y = y + origin, w = w, h = h, id = id, pad = pad}) end
end

local function bright(c)
  return math.type(c) == 'integer' and ((c >> 16 & 255) * 299 + (c >> 8 & 255) * 587 + (c & 255) * 114) // 1000 > 140
end
-- A pill: the accent as its colour means the main action (accent fill, dark label).
function C.pill(id, x, y, w, h, text, color, bg, pad, size)
  if color == C.accent and not bg then color, bg = C.bg, C.accent end
  bg = bg or (color == C.danger and C.rose or C.surface)
  if bright(bg) and bright(color or C.ink) then color = C.bg end
  put(ui.button{id = id, x = x + origin, y = y + origin, w = w, h = h, label = W(text), color = color or C.ink, bg = bg,
    pad = pad, size = size or 20})
end
function C.control(id, x, y, w, h, label, color, bg, pad) C.pill(id, x, y, w, h, label, color, bg, pad, 16) end
-- A text button: its label alone, the same box for layout and touch.
function C.text_action(id, x, y, w, h, text, color, pad, size)
  size = size or 18
  local t, px = ui.readout(tostring(W(text) or ''), size, w - 6, 14)
  C.target(x, y, w, h, id, pad)
  C.label(x + w // 2, y + (h - px) // 2, t, color or C.accent, px)
end
function C.chevron(x, y, dir, color)
  C.line(x - 6 * dir, y - 6, x, y, color or C.dim, 2)
  C.line(x, y, x - 6 * dir, y + 6, color or C.dim, 2)
end
function C.tick(x, y, color)
  C.line(x - 6, y, x - 2, y + 4, color, 3)
  C.line(x - 2, y + 4, x + 7, y - 5, color, 3)
end

-- A row of a list: its label, a chevron when it opens something, a rule under it; h: its height (49).
function C.row(id, y, text, last, h)
  h = h or 49
  C.target(0, y, 240, h, id, {left = 8, right = 8})
  C.label(16, y + (h - 23) // 2, W(text), id and C.ink or C.dim, 22, 191, 'left')
  if id then C.chevron(222, y + h // 2, 1, C.dim) end
  if not last then C.rect(20, y + h - 1, 200, 1, C.edge) end
end
-- The label and the switch share one target; position and words both say the state.
function C.toggle(id, y, text, on)
  C.target(0, y, 240, 49, id, {left = 8, right = 8})
  C.label(7, y + 13, W(text), id and C.ink or C.dim, 22, 143, 'left')
  local ink = on and C.bg or C.ink
  C.box(156, y + 7, 78, 35, on and C.accent or C.surface, 17)
  C.circle(on and 216 or 174, y + 24, 11, ink, true)
  C.label(on and 182 or 208, y + 16, W(on and 'On' or 'Off'), ink, 16)
end
-- A segmented switch: one track, the whole width of each segment tappable.
function C.segments(x, y, w, h, items, selected, pad)
  C.box(x, y, w, h, C.surface, h // 2)
  for i, item in ipairs(items) do
    local left = x + (i - 1) * w // #items
    local width = x + i * w // #items - left
    if i == selected then C.box(left + 2, y + 2, width - 4, h - 4, C.accent, (h - 4) // 2) end
    C.text_action(item[1], left, y, width, h, item[2], i == selected and C.bg or C.ink, pad, 18)
  end
end
-- A d.stack-like page of rows in the square.
function C.page(rows) rows.x, rows.y = origin, origin put(rows) end

-- The shell's navigation and rim labels: they reach into the gesture strips and the round screen.
function C.back(id, text)
  local title = C.fit(W(text), 20, 176)
  local w = gfx.measure(title, 20)
  C.target(0, -33, 240, 58, id)
  C.chevron(110 - w // 2, 9, -1, C.accent)
  C.label(130, 0, title, C.accent, 20)
end
function C.footer(id, x, y, w, h, label, color, left, right, rim, style)
  style = style or {}
  C.pill(id, x, y, w, h, label, color or C.ink, style.bg or C.surface,
    {top = 5, bottom = (rim or 273) - y - h, left = left or 12, right = right or 12}, style.size or (w < 76 and 16 or 18))
end
function C.header(top)
  C.wide(true)
  C.rect(82, 25, 196, 26, C.bg)
  C.label(180, 28, W(top), C.dim, 16, 184)
  C.wide(false)
end
function C.ring(top, bottom, grip_top)
  if top then C.header(top) end
  C.wide(true)
  if bottom then
    C.rect(82, 309, 196, 25, C.bg)
    C.label(180, 311, W(bottom), C.dim, 16, 184)
  end
  C.box(157, grip_top and 17 or 338, 46, 4, C.edge, 2)
  C.wide(false)
end

-- The status pill: the top of the round display (zones.status) is the shell's.
function C.indicator(text, color)
  local Z = C.zones
  C.wide(true)
  C.box(Z.pill_x, Z.pill_y, Z.pill_w, Z.pill_h, color or (text == 'Mic on' and C.danger or C.warn), Z.pill_h // 2)
  C.label(Z.pill_x + Z.pill_w // 2, Z.pill_y + 2, W(text), C.bg, 14, Z.pill_w - 6)
  C.wide(false)
end

-- The voice glow: its colour and pace tell hearing from thinking from answering.
local colors = {
  listening = {0x64cbed, 0x68e3ce, 0x7fb8f5},
  thinking = {0xa399f5, 0xc79cf2, 0x8a8ff0},
  speaking = {0x7cdcbe, 0xfabb90, 0xf396c1},
  reconnecting = {0xf2bc75, 0xe9a65f, 0xf6d5a0},
  error = {0xee8f92, 0xe77d88, 0xf5b0a1},
}
local pace = {listening = 1, thinking = 3, speaking = 2}
local halo
function C.prepare_voice()
  if not halo then halo = use 'halo'{floor = 0.45} end   -- never so dim that Jarvis looks idle
end
function C.voice_ring(state, t)
  C.prepare_voice()
  local at = t * (pace[state] or 1)
  put(ui.canvas{x = 0, y = 0, w = 360, h = 360, rev = at // 40, draw = function() halo(at, colors[state]) end})
end

function C.symbol(y, kind)
  local color = kind == '!' and C.danger or C.accent
  C.box(98, y - 22, 44, 44, kind == '!' and C.rose or C.surface, 22)
  if kind == 'ok' then C.tick(120, y, color)
  elseif kind == 'apps' then
    for j = 0, 3 do C.box(110 + j % 2 * 11, y - 10 + j // 2 * 11, 9, 9, color, 3) end
  else C.label(120, y - 12, kind, color, 24) end
end

function C.tiles(tabs, filter, inbox_count)
  for n, label in ipairs(tabs) do
    local x = n * 80 - 40
    C.text_action('tab' .. n, x - 40, -8, 80, 43, label, n == filter + 1 and C.accent or C.ink, nil, 20)
  end
  if inbox_count and inbox_count > 0 then C.label(72, 3, tostring(inbox_count), C.dim, 12, 20) end
  C.box(filter * 80 + 23, 28, 34, 3, C.accent, 1)
end

-- A tile of the Kept grid (thumbnail.h places the icon): its icon over a monogram, the marker of a
-- picked or running app, a dot for an update, its name.
function C.tile(slot, id, picked, running, name, update, name_px)
  local col, row = slot % 3 * 80, slot // 3 * 83
  local x, y, size, round = col + 11, row + 40, 58, 12      -- (58: the firmware's icon, thumbnail.h ICON)
  local marked = picked or running
  local color = picked and C.accent or running and C.warn
  local left, right = col == 0 and 12 or 0, col == 160 and 12 or 0
  C.target(col - left, 35 + row, 80 + left + right, 83, id)
  if marked then C.box(x - 3, y - 3, size + 6, size + 6, color, 15) end
  C.box(x, y, size, size, C.surface, round)
  local first = name:sub(1, (utf8.offset(name, 2) or (#name + 1)) - 1)
  C.label(x + size // 2, y + size // 2 - 12, first, C.dim, 24)
  put(ui.icon{x = x + origin, y = y + origin, w = size, h = size, key = 'icon:' .. id, radius = round})
  if marked then
    local cx, cy = col + 66, y + size - 7
    C.box(cx - 12, cy - 12, 24, 24, C.bg, 12)
    C.box(cx - 10, cy - 10, 20, 20, color, 10)
    if picked then C.tick(cx - 1, cy, C.bg)
    else
      for i = 0, 9 do C.rect(cx - 3 + i, cy - 5 + i // 2, 1, 11 - i // 2 * 2, C.bg) end
    end
  end
  if update then C.box(col + 2, row + 103, 5, 5, C.accent, 2) end
  local px = name_px or 16                        -- (a long name smaller: apps.lua)
  C.label(col + 40, row + 101 + (16 - px) // 2, update and C.fit(name, px, 66) or name, update and C.accent or color or C.ink, px)
end

-- The arrows stay in place on every page, including the first and last.
local function arrow(x, direction, enabled)
  C.target(x - 18, 206, 36, 38, enabled and (direction < 0 and 'prev' or 'next') or nil)
  C.chevron(x + direction * 3, 225, direction, enabled and C.accent or C.edge)
end
function C.pager(page, pages, trash, resume)
  if pages > 1 then
    arrow(18, -1, page > 0)
    arrow(222, 1, page + 1 < pages)
  end
  if trash then
    local inset = pages > 1 and 36 or 0
    C.footer('empty', inset, 207, 140 - inset, 36, 'Empty Trash', C.danger, 0, 0, nil, {bg = C.bg, size = pages > 1 and 16 or 18})
    C.footer('close', 146, 207, 94 - inset, 36, 'Close', nil, 0, pages > 1 and 0 or 12)
  else
    local side = pages == 1 and 122 or 12
    C.footer('close', 62, 207, 116, 36, resume and 'Resume' or 'Close', resume and C.warn or C.ink, side, side, 300)
  end
end

function C.selection(total, pages, restore)
  C.wide(true)
  C.label(145, 30, total .. ' selected' .. pages, C.ink, 16, 139)
  C.wide(false)
  C.text_action('clear', 148, -40, 71, 36, 'Clear', nil, nil, 16)
  C.pill('keep', 18, 212, 98, 44, restore and 'Restore' or 'Keep', C.accent, nil, {left = 3, right = 1, top = 6, bottom = 17})
  C.pill(restore and 'inbox' or 'trash', 124, 212, 98, 44, restore and 'To Inbox' or 'Remove',
    restore and C.ink or C.danger, C.surface, {left = 1, right = 3, top = 6, bottom = 17})
end

-- Work under way: a bar that fills (done of count) or slides while there is no count.
function C.progress(title, done, count)
  C.label(120, 72, W(title), C.ink, 22, 234)
  C.box(30, 121, 180, 6, C.surface, 3)
  if count then
    if done > 0 then C.box(30, 121, math.max(6, 180 * done // count), 6, C.accent, 3) end
    C.label(120, 148, W(done .. ' of ' .. count), C.dim)
  else C.box(30 + math.abs(now() // 7 % 260 - 130), 121, 50, 6, C.accent, 3) end
end

-- ------------------------------------------------------------------ input over what is shown
-- A screen's generation changes when its key does: a press keeps the generation and control it
-- began on, never a position resolved on release.
local view, epoch, captured = nil, 0, nil
function C.begin(key)
  if key ~= view then epoch, view, captured = epoch + 1, key, nil end
end
function C.hit(x, y) return (ui.hit(x + 60, y + 60)), epoch end
function C.capture(x, y)
  local id, generation = C.hit(x, y)
  captured = id and view or nil
  return id, generation
end
function C.release() captured = nil end
-- A press belongs to the control touched on down: a small drift on release keeps it, a neighbour's
-- box or padding does not.
function C.retains(id, generation, x, y)
  if not id or generation ~= epoch then return false end
  local hit = C.hit(x, y)
  if hit then return hit == id end
  local box = ui.box(id)
  if not box then return false end
  local sx, sy = x + 60, y + 60
  local dx = math.max(box[1] - sx, 0, sx - (box[1] + box[3] - 1))
  local dy = math.max(box[2] - sy, 0, sy - (box[2] + box[4] - 1))
  return dx * dx + dy * dy <= 64
end

return C
