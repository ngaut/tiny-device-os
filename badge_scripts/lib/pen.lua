-- pen: what one layout makes (badge_scripts/DESIGN.md, "Libraries"): the scene nodes, the hit targets
-- and, while the check runs, what it judges (facts, texts, main buttons). Widgets (rows.lua) and shapes
-- (shapes.lua) draw through it; layout.lua begins and finishes each layout. One layout at a time.
local theme, typeset = use 'theme', use 'typeset'
local C = theme.colors
local measure, fit = typeset.measure, typeset.fit
local pen = {}

local L                                     -- the layout being made, or nil

-- Start a layout. pages: the paging of long lists, kept by the caller; facts: the check's list of
-- flaws, or nil (not judging).
function pen.begin(pages, facts)
  L = {nodes = {}, targets = {}, pages = pages or {}, facts = facts, texts = {}, mains = {}, seen = facts and {}}
end

-- While the check judges: has this layout met table t before? (A shape is its own table, ui.lua: one
-- given to two builders, or twice to a group, is one shape drawn twice in the same place.)
function pen.judging() return L.facts ~= nil end
function pen.again(t)
  local was = L.seen[t]
  L.seen[t] = true
  return was
end

-- End it: {nodes, targets, pages, facts, texts, mains}.
function pen.finish()
  local out = L
  L = nil
  return out
end

function pen.page(key) return L.pages[key] end
-- A list or page that fits again forgets its paging, so it opens on its first screen next time.
function pen.unpage(key) L.pages[key] = nil end

local function flaw(rule, msg, ...)
  if not L.facts then return end
  local f = L.facts
  f[#f + 1] = {rule = rule, text = rule .. ': ' .. msg:format(...)}
end
pen.flaw = flaw

local function emit(n) L.nodes[#L.nodes + 1] = n end
pen.emit = emit

-- A hit target: x, y, w, h, id, and the padding around it (a number, or {left, top, right, bottom})
-- that takes a press too. extra: more fields for it (label, drag, ox, oy...).
local function target(x, y, w, h, id, pad, extra)
  local t = {x, y, w, h, id, 0}
  if type(pad) == 'table' then
    t.pad4 = {pad.left or 0, pad.top or 0, pad.right or 0, pad.bottom or 0}
    t[6] = math.max(t.pad4[1], t.pad4[2], t.pad4[3], t.pad4[4])
  elseif pad then t[6] = pad end
  if extra then for k, v in pairs(extra) do t[k] = v end end
  L.targets[#L.targets + 1] = t
  return t
end
pen.target = target

function pen.last_target() return L.targets[#L.targets] end

-- Reuse (layout.lua): where the record stands, what it gained since, and replaying that.
function pen.mark() return #L.nodes + 1, #L.targets + 1 end
local function slice(list, from)
  local out = {}
  for i = from, #list do out[#out + 1] = list[i] end
  return out
end
function pen.since(n0, t0) return slice(L.nodes, n0), slice(L.targets, t0) end
local function append(list, items) for _, v in ipairs(items) do list[#list + 1] = v end end
function pen.replay(nodes, targets)
  append(L.nodes, nodes)
  append(L.targets, targets)
end

-- Text at x, y (align: left, center or right); returns its width. kind: what the check calls it.
local function text(x, y, s, color, size, align, kind)
  s = tostring(s)
  if s == '' then return 0 end
  local w, drawable = gfx.measure(s, size)
  emit({'text', x, y, s, color, size, align})
  if L.facts then
    if not drawable then
      flaw('ux-glyph', 'the font cannot draw a letter of %q (it shows as an empty box): use letters, digits, '..
        'punctuation and Chinese, and draw an icon with shapes', s)
    end
    local left = align == 'center' and x - w // 2 or align == 'right' and x - w or x
    L.texts[#L.texts + 1] = {left, y + size // 8, w, size - size // 8, s, kind}
  end
  return w
end
pen.text = text

-- Text with a colour a letter, the colours taken in turn (a logo, a rainbow word): one text node a
-- letter, placed by each letter's own width; judged as one text. Returns its width.
function pen.letters(x, y, s, colors, size, align, kind)
  s = tostring(s)
  if #colors == 0 then return text(x, y, s, C.ink, size, align, kind) end   -- (never dropped: ui.label refuses it)
  if s == '' then return 0 end
  local chars, widths, w = {}, {}, 0
  for _, code in utf8.codes(s) do
    local c = utf8.char(code)
    chars[#chars + 1], widths[#widths + 1] = c, measure(c, size)
    w = w + widths[#widths]
  end
  local pen_x = align == 'center' and x - w // 2 or align == 'right' and x - w or x
  local left, n = pen_x, 0
  for i, c in ipairs(chars) do
    if c ~= ' ' then
      n = n + 1
      emit({'text', pen_x, y, c, colors[(n - 1) % #colors + 1], size, 'left'})
    end
    pen_x = pen_x + widths[i]
  end
  if L.facts then
    local _, drawable = gfx.measure(s, size)
    if not drawable then flaw('ux-glyph', 'the font cannot draw a letter of %q (it shows as an empty box)', s) end
    L.texts[#L.texts + 1] = {left, y + size // 8, w, size - size // 8, s, kind}
  end
  return w
end

-- A value that changes while it shows (a clock, a timer, a score), centred on x: one text node a
-- character, digits in cells as wide as the widest digit (tabular, as on a watch), so the value does
-- not jitter as it counts and a tick repaints only the digits that changed. Judged as one text.
local digit_width = {}
function pen.value(x, y, s, color, size, kind)
  s = tostring(s)
  if #s > 16 or s:find('[\128-\255]') then return text(x, y, s, color, size, 'center', kind) end
  local dw = digit_width[size]
  if not dw then
    dw = 0
    for d = 0, 9 do dw = math.max(dw, measure(tostring(d), size)) end
    digit_width[size] = dw
  end
  local w = 0
  for i = 1, #s do w = w + (s:byte(i) >= 48 and s:byte(i) <= 57 and dw or measure(s:sub(i, i), size)) end
  local pen_x = x - w // 2
  for i = 1, #s do
    local c = s:sub(i, i)
    local own = measure(c, size)
    local cell = c:match('%d') and dw or own
    if c ~= ' ' then emit({'text', pen_x + (cell - own) // 2, y, c, color, size, 'left'}) end
    pen_x = pen_x + cell
  end
  if L.facts then
    local _, drawable = gfx.measure(s, size)
    if not drawable then flaw('ux-glyph', 'the font cannot draw a letter of %q (it shows as an empty box)', s) end
    L.texts[#L.texts + 1] = {x - w // 2, y + size // 8, w, size - size // 8, s, kind}
  end
  return w
end

-- The check's flaw for text cut to fit.
function pen.cut(s, size, width, shown)
  flaw('ux-cut', 'the text %q does not fit %d px at size %d and shows as %q: shorten it, or put it in ui.text, which wraps',
    tostring(s), width, size, shown)
end

local function bright(c)
  return math.type(c) == 'integer' and ((c >> 16 & 255) * 299 + (c >> 8 & 255) * 587 + (c & 255) * 114) // 1000 > 140
end

-- A pill-shaped control with its label (never cut: smaller down to 16 px, then a flaw).
-- main: it is the screen's main action (a button, not a choice shown in the accent colour).
function pen.pill(id, x, y, w, h, label, color, bg, size, pad, main)
  size = size or 20
  label = tostring(label or '')
  local room = w - 8
  local lw = measure(label, size)
  if lw > room and size > 16 then size = math.max(16, size * room // lw) lw = measure(label, size) end
  local shown = label
  if lw > room then
    shown = fit(label, size, room)
    flaw('ux-cut', 'the button %s label %q needs %d px and has %d: use fewer buttons in the row or a shorter label',
      tostring(id), label, lw, room)
  end
  bg = bg or (color == C.danger and C.rose or C.surface)
  color = color or C.ink
  if bright(bg) and bright(color) then color = C.bg end
  emit({'rect', x, y, w, h, bg, h // 2})
  text(x + w // 2, y + (h - size) // 2, shown, color, size, 'center', 'control')
  if id ~= nil then target(x, y, w, h, id, pad, {label = label, main = main or nil}) end
  if main and L.facts then L.mains[#L.mains + 1] = id end
end

return pen
