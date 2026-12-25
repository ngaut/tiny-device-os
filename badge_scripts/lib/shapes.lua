-- shapes: what a ui.group holds (badge_scripts/DESIGN.md, "Libraries"), in the group's own coordinates.
-- shapes[kind](s, ox, oy) draws shape s offset by (ox, oy) through pen and returns its box (x, y, w, h)
-- in the group, so layout.lua can make a shape with an id take a press.
local theme, typeset, pen = use 'theme', use 'typeset', use 'pen'
local C = theme.colors
local fit, measure = typeset.fit, typeset.measure
local emit, text, target, pill, flaw = pen.emit, pen.text, pen.target, pen.pill, pen.flaw

local SHAPE = {}
function SHAPE.rect(s, ox, oy) emit({'rect', ox + s.x, oy + s.y, s.w, s.h, s.color or C.ink, s.radius or 0}) return s.x, s.y, s.w, s.h end
function SHAPE.circle(s, ox, oy)
  emit({'circle', ox + s.x, oy + s.y, s.r, s.color or C.ink, s.fill and true or false, s.width or 2})
  return s.x - s.r, s.y - s.r, 2 * s.r, 2 * s.r
end
function SHAPE.arc(s, ox, oy)
  -- Degrees clockwise from 12 o'clock (the kernel counts from 3 o'clock).
  emit({'arc', ox + s.x, oy + s.y, s.r, (s.from or 0) - 90, (s.to or 360) - 90, s.color or C.accent, s.width or 6})
  return s.x - s.r, s.y - s.r, 2 * s.r, 2 * s.r
end
function SHAPE.line(s, ox, oy)
  emit({'line', ox + s.x1, oy + s.y1, ox + s.x2, oy + s.y2, s.color or C.ink, s.width or 2})
  return math.min(s.x1, s.x2), math.min(s.y1, s.y2), math.abs(s.x2 - s.x1) + 1, math.abs(s.y2 - s.y1) + 1
end
function SHAPE.path(s, ox, oy)
  local p, x0, y0, x1, y1 = {}, math.huge, math.huge, -math.huge, -math.huge
  for i = 1, #s.points, 2 do
    local x, y = s.points[i], s.points[i + 1]
    p[i], p[i + 1] = ox + x, oy + y
    x0, y0, x1, y1 = math.min(x0, x), math.min(y0, y), math.max(x1, x), math.max(y1, y)
  end
  if #p >= 4 then emit({'path', p, s.color or C.accent, s.width or 2}) end
  return x0, y0, x1 - x0, y1 - y0
end
-- A filled shape with smooth edges (the kernel's poly): points {x1, y1, ...}; n: polygons of n points
-- each, filled as one shape.
function SHAPE.poly(s, ox, oy)
  local p, out = s.points or s[1], {}
  if type(p) ~= 'table' or #p < 6 or #p % 2 == 1 then error('ui.poly{points = {x1, y1, x2, y2, x3, y3, ...}}: 3 or more points', 0) end
  local x0, y0, x1, y1 = math.huge, math.huge, -math.huge, -math.huge
  for i = 1, #p, 2 do
    local x, y = p[i], p[i + 1]
    out[i], out[i + 1] = ox + x, oy + y
    x0, y0, x1, y1 = math.min(x0, x), math.min(y0, y), math.max(x1, x), math.max(y1, y)
  end
  emit({'poly', out, s.color or C.accent, s.n})
  return x0, y0, x1 - x0, y1 - y0
end
function SHAPE.label(s, ox, oy)
  local size, align = s.size or 16, s.align or 'left'
  local t = tostring(s.text or s[1] or '')
  if s.w then
    local shown, was_cut = fit(t, size, s.w)
    if was_cut then
      -- The app chose this size and width: the writer is told the size that fits, not to shorten the
      -- text (told to shorten the four letters of a logo, it tried twice more before it shrank them).
      local needs = measure(t, size)
      local fits = math.max(8, size * s.w // needs)
      while fits > 8 and measure(t, fits) > s.w do fits = fits - 1 end
      flaw('ux-cut', 'the label %q is %d px wide at size %d and has %d: size %d fits its %d px, or give it more width',
        t, needs, size, s.w, fits, s.w)
    end
    t = shown
  end
  local w = type(s.color) == 'table' and pen.letters(ox + s.x, oy + s.y, t, s.color, size, align, 'label')
    or text(ox + s.x, oy + s.y, t, s.color or C.ink, size, align, 'label')
  local left = align == 'center' and s.x - w // 2 or align == 'right' and s.x - w or s.x
  return left, s.y, w, size
end
function SHAPE.button(s, ox, oy)
  pill(s.id, ox + s.x, oy + s.y, s.w, s.h, s.label or s[1], s.color, s.main and C.accent or s.bg, s.size, s.pad, s.main)
  return s.x, s.y, s.w, s.h
end
-- An area that takes a press, drawn by its neighbours (a row of a list, a tab).
function SHAPE.target(s, ox, oy) target(ox + s.x, oy + s.y, s.w, s.h, s.id, s.pad, {drag = s.drag, ox = ox + s.x, oy = oy + s.y}) end
function SHAPE.image(s, ox, oy)
  local p = s.picture or s[1]
  emit({'pixels', ox + s.x, oy + s.y, p.w, p.h, p.data})
  return s.x, s.y, p.w, p.h
end
function SHAPE.icon(s, ox, oy)
  emit({'image', ox + s.x, oy + s.y, s.w, s.h, s.key, s.radius or 0})     -- (shown with these round corners)
  return s.x, s.y, s.w, s.h
end

return SHAPE
