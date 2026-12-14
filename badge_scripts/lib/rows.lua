-- rows: the widgets that stack in a ui.page (badge_scripts/DESIGN.md, "Libraries"). Each kind has
--   measure(r, shrink, width) -> {h = px} or {flex = true, nat = px, min = px} (and what draw needs),
--   draw(r, m, x, y, w, h, primary, key), through pen.
-- shrink is what the page asks while it is too tall (text, big, cols); primary: the first buttons of a
-- page are its main action; key names the row for paging a long list. The containers (row, group,
-- canvas) are layout.lua's.
local theme, typeset, pen = use 'theme', use 'typeset', use 'pen'
local C, Z = theme.colors, theme.zones
local measure, fit, readout, lines = typeset.measure, typeset.fit, typeset.readout, typeset.lines
local emit, text, value, target, pill, cut, flaw = pen.emit, pen.text, pen.value, pen.target, pen.pill, pen.cut, pen.flaw

-- A list item: {id, label}, {id = , label = } or a bare label (its id is its place in the list).
local function item(it, i)
  if type(it) ~= 'table' then return i, it end
  local id, label = it.id, it.label
  if id == nil then id = it[1] end
  if label == nil then label = it[2] end
  return id == nil and i or id, label
end

-- Choices: finger-sized pills in cols columns filling top..bottom; a list longer than the space pages
-- by itself (a last control "2/3 ›" steps on). Returns nothing.
local function choices(items, x, y, w, h, size, cols, key)
  local n = #items
  if n == 0 then return end
  cols = math.max(1, math.min(cols or 1, n))
  local cw = (w - (cols - 1) * Z.gap) // cols
  local fit_n = math.max(0, (h + Z.gap) // (Z.tap + Z.gap)) * cols
  local first, last, pages, page = 1, n, 1, 1
  if n > fit_n and fit_n > 1 then
    local per = fit_n - 1
    pages = (n + per - 1) // per
    page = (pen.page(key) or 0) % pages + 1
    first, last = (page - 1) * per + 1, math.min(n, page * per)
  elseif n > fit_n then
    flaw('ux-layout', '%d choices need %d px; there are %d: show fewer on this screen', n,
      ((n + cols - 1) // cols) * (Z.tap + Z.gap) - Z.gap, h)
  end
  local shown = last - first + 1 + (pages > 1 and 1 or 0)
  local rows = (shown + cols - 1) // cols
  local ch = math.max(1, math.min(52, (h - (rows - 1) * Z.gap) // rows))
  local slot = 0
  local function place(id, label, color, bg, extra)
    local r, c = slot // cols, slot % cols
    pill(id, x + c * (cw + Z.gap), y + r * (ch + Z.gap), cw, ch, label, color, bg, size or 20)
    if extra then local t = pen.last_target() for k, v in pairs(extra) do t[k] = v end end
    slot = slot + 1
  end
  for i = first, last do
    local it = items[i]
    local id, label = item(it, i)
    if label == nil then error(('choice %d has no label: give {id, label}'):format(i), 0) end
    place(id, label, type(it) == 'table' and it.color or C.ink, type(it) == 'table' and it.bg or nil)
  end
  if pages > 1 then
    place({more = key}, ('%d/%d ›'):format(page, pages), C.dim, nil, {more = key})
  end
end

local ROW = {}

ROW.title = {
  measure = function(r) local px = r.size or 20 return {px = px, h = px + 2} end,
  draw = function(r, m, x, y, w)
    local t, px, was_cut = readout(r[1], m.px, w, 16)
    if was_cut then cut(r[1], px, w, t) end
    text(x + w // 2, y + (m.px - px), t, r.color or C.ink, px, 'center', 'title')
  end,
}
local function wrapped(kind)
  return {
    measure = function(r, shrink)
      local px = r.size or (kind == 'note' and 16 or 18)
      if shrink.text then px = math.min(px, 16) end
      local ls, was_cut = lines(r[1], px, 196, r.lines or (kind == 'note' and 2 or 3))
      return {px = px, lines = ls, cut = was_cut, h = #ls > 0 and #ls * (px + 4) - 4 or 0}
    end,
    draw = function(r, m, x, y, w)
      if m.cut then flaw('ux-cut', 'the text %q needs more than %d lines: shorten it or show it on a screen of its own', tostring(r[1]), #m.lines) end
      for j, line in ipairs(m.lines) do
        text(x + w // 2, y + (j - 1) * (m.px + 4), line, r.color or (kind == 'note' and C.dim or C.ink), m.px, 'center', kind)
      end
    end,
  }
end
ROW.text, ROW.note = wrapped('text'), wrapped('note')
ROW.big = {
  measure = function(r, shrink) local px = math.max(28, (r.size or 56) - (shrink.big or 0)) return {px = px, h = px} end,
  draw = function(r, m, x, y, w, h)
    local t, px, was_cut = readout(r[1], m.px, w, 24)
    if was_cut then cut(r[1], px, w, t) end
    value(x + w // 2, y + (h - px) // 2, t, r.color or C.accent, px, 'big')
  end,
}
ROW.stat = {
  measure = function(r) local px = r.size or 18 return {px = px, h = px + 4} end,
  draw = function(r, m, x, y, w)
    local label, label_cut = fit(r[1], m.px, w // 2 - 4)
    if label_cut then cut(r[1], m.px, w // 2 - 4, label) end
    local lw = text(x, y + 2, label, C.dim, m.px, 'left', 'stat')
    local t, px, was_cut = readout(r[2], m.px, w - lw - 12, 16)
    if was_cut then cut(r[2], px, w - lw - 12, t) end
    text(x + w, y + 2 + (m.px - px), t, r.color or C.ink, px, 'right', 'stat')
  end,
}
ROW.buttons = {
  measure = function(r) return {h = #(r[1] or {}) > 0 and 44 or 0} end,
  draw = function(r, m, x, y, w, h, primary)
    local items = r[1]
    local aw = (w - (#items - 1) * 6) // #items
    local short = true
    for j, it in ipairs(items) do local _, label = item(it, j) if utf8.len(tostring(label or '')) ~= 1 then short = false end end
    for j, it in ipairs(items) do
      local id, label = item(it, j)
      local left, size = x + (j - 1) * (aw + 6), r.size or (short and 28 or 18)
      local t = type(it) == 'table' and it or {}
      if t.disabled then
        local s, px = readout(label, size, aw - 8, 16)
        emit({'rect', left, y, aw, h, C.surface, h // 2})
        text(left + aw // 2, y + (h - px) // 2, s, C.muted, px, 'center', 'control')
      else
        local main = t.main or (primary and j == 1)
        local bg = t.bg or (main and C.accent) or C.surface
        pill(id, left, y, aw, h, label, t.color or (bg == C.accent and C.bg or C.ink), bg, size, nil, main)
      end
    end
  end,
}
ROW.choices = {
  measure = function(r, shrink, width)
    local n, cols = #(r[1] or {}), math.max(1, math.min(4, r.cols or 1))
    if (r.cols or 1) == 1 and shrink.cols and n > 1 and not r.list then cols = 2 end
    local widest = 0
    for i, it in ipairs(r[1] or {}) do
      local _, label = item(it, i)
      widest = math.max(widest, measure(tostring(label), math.min(16, r.size or 16)))
    end
    while cols > 1 and widest > (width - (cols - 1) * 6) // cols - 10 do cols = cols - 1 end
    local rows = (n + cols - 1) // cols
    if n == 0 then return {h = 0, cols = cols} end
    local pad = cols >= 3 and n <= cols * 4                  -- a key pad never pages: hidden keys are lost
    -- Nor do up to four answers: one at a time behind "1/4 ›", a quiz hides the choice it asks for.
    -- A checklist is a list and pages as one, two items a screen at least (one and its pager was a
    -- habit at a time): four habits held the title, the note and the buttons off its screen, and the
    -- page spread over three screens, the first with no habit on it.
    local least = (pad or (n <= 4 and not r.list)) and rows or math.min(rows, r.list and 3 or cols > 1 and 1 or 2)
    return {cols = cols, flex = true, nat = rows * 48 + (rows - 1) * 6, min = least * 40 + (least - 1) * 6, pad = pad}
  end,
  draw = function(r, m, x, y, w, h, primary, key)
    local items = r[1]
    if r.selected ~= nil then                      -- the chosen one lit (ui.choices(items, id))
      items = {}
      for j, it in ipairs(r[1]) do
        local id, label = item(it, j)
        local chosen = id == r.selected
        items[j] = {id = id, label = label, bg = chosen and C.accent or type(it) == 'table' and it.bg or nil,
          color = chosen and C.bg or type(it) == 'table' and it.color or nil}
      end
    end
    choices(items, x, y, w, h, r.size, m.cols, key)
  end,
}
ROW.checks = {
  measure = function(r, shrink, width) return ROW.choices.measure({r[1], cols = 1, list = true}, shrink, width) end,
  draw = function(r, m, x, y, w, h, primary, key)
    local items = {}
    for j, it in ipairs(r[1]) do
      local id, label = item(it, j)
      local done = type(it) == 'table' and it.done
      items[j] = {id = id, label = (done and '✓ ' or '○ ') .. tostring(label), bg = done and C.accent or nil, color = done and C.bg or nil}
    end
    choices(items, x, y, w, h, r.size, 1, key)
  end,
}
ROW.segments = {
  measure = function(r) return {h = #(r[1] or {}) > 0 and 44 or 0} end,
  draw = function(r, m, x, y, w, h)
    local items, n, widest = r[1], #r[1], 0
    for j, it in ipairs(items) do local _, label = item(it, j) widest = math.max(widest, measure(tostring(label), 16)) end
    local at = tonumber(r[2])                  -- the selected one: its place, or its id
    for j, it in ipairs(items) do if not at and r[2] ~= nil and item(it, j) == r[2] then at = j end end
    if r[2] ~= nil and not at then error(('ui.segments(items, selected): selected is a place 1..%d or an item\'s id, not %s'):format(n, tostring(r[2])), 0) end
    at = math.max(1, math.min(n, at or 1))
    if widest > w // n - 10 then                         -- too narrow: one button that steps through them
      local _, label = item(items[at], at)
      local next_id = item(items[at % n + 1], at % n + 1)
      pill(next_id, x, y, w, h, tostring(label) .. '  ›', C.ink, C.surface, 18)
      return
    end
    emit({'rect', x, y, w, h, C.surface, h // 2})
    for j, it in ipairs(items) do
      local id, label = item(it, j)
      local left = x + (j - 1) * w // n
      local sw = x + j * w // n - left
      if j == at then emit({'rect', left + 2, y + 2, sw - 4, h - 4, C.accent, (h - 4) // 2}) end
      local s, px = readout(label, 18, sw - 6, 14)
      text(left + sw // 2, y + (h - px) // 2, s, j == at and C.bg or C.ink, px, 'center', 'control')
      target(left, y, sw, h, id, 0, {label = tostring(label)})
    end
  end,
}
ROW.dots = {
  measure = function(r) return {h = #(r[1] or {}) > 0 and 20 or 0} end,
  draw = function(r, m, x, y, w, h)
    local n = #r[1]
    local step = w / n
    local rad = math.max(3, math.min(8, step // 2 - 3))
    for j, on in ipairs(r[1]) do
      local cx = x + math.floor(step * (j - 0.5))
      if on and on ~= 0 then emit({'circle', cx, y + h // 2, rad, r.color or C.accent, true, 2})
      else emit({'circle', cx, y + h // 2, rad, C.edge, false, 2}) end
    end
  end,
}
ROW.ring = {
  measure = function(r) if r.size then return {h = r.size} end return {flex = true, nat = 140, min = 84} end,
  draw = function(r, m, x, y, w, h)
    local rad = math.min(h, w) // 2 - 4
    local cx, cy, color = x + w // 2, y + h // 2, r.color or C.accent
    local frac = math.max(0, math.min(1, tonumber(r[1]) or 0))
    emit({'arc', cx, cy, rad, 0, 360, C.surface, 8})
    if frac > 0 then emit({'arc', cx, cy, rad, 270, 270 + math.max(1, math.floor(360 * frac + .5)), color, 8}) end
    local inner = rad - 10
    local t, px, was_cut = readout(r[2] or '', math.min(48, inner * 7 // 10), inner * 7 // 5, 16)
    if was_cut then cut(r[2], px, inner * 7 // 5, t) end
    local note = r.note and inner >= 44
    local vy = cy - (note and (px + 20) // 2 or px // 2)
    value(cx, vy, t, C.ink, px, 'ring')
    if note then
      local n, n_cut = fit(r.note, 16, inner * 3 // 2)
      if n_cut then cut(r.note, 16, inner * 3 // 2, n) end
      text(cx, vy + px + 4, n, C.dim, 16, 'center', 'ring')
    end
  end,
}
ROW.bar = {
  measure = function() return {h = 10} end,
  draw = function(r, m, x, y, w, h)
    local frac = math.max(0, math.min(1, tonumber(r[1]) or 0))
    emit({'rect', x + 8, y, w - 16, h, C.surface, h // 2})
    if frac > 0 then emit({'rect', x + 8, y, math.max(h, (w - 16) * frac // 1), h, r.color or C.accent, h // 2}) end
  end,
}
ROW.gap = {measure = function(r) return {h = math.max(0, tonumber(r[1]) or 8)} end, draw = function() end}
local function abs_ok(v) return math.abs(v) >= 100 or v == math.floor(v) end   -- (big or whole: no decimals)
ROW.chart = {
  measure = function(r) if r.h then return {h = r.h} end return {flex = true, nat = 130, min = 70} end,
  draw = function(r, m, x, y, w, h)
    local values, labels, n = r.values or r[1] or {}, r.labels, #(r.values or r[1] or {})
    if type(values) ~= 'table' then error('ui.chart{values = {...}}: values is a list of numbers', 0) end
    if n == 0 then return end
    -- The scale runs from 0 (or below, for negative values: a temperature) to the top; 0 is the axis,
    -- bars stand on it or hang from it. (Negatives once drew as 0: a winter week was a flat line.)
    local top, low = tonumber(r.max) or 0, math.min(0, tonumber(r.min) or 0)
    for _, v in ipairs(values) do v = tonumber(v) or 0 top, low = math.max(top, v), math.min(low, v) end
    if top <= low then top = low + 1 end
    local lh = labels and 16 or 0
    -- The peak's value above it, small: with no axis a chart said how things compare but not how much.
    -- (peak = false leaves it out.)
    local peak_i, peak_v = nil, nil
    if r.peak ~= false and h - lh >= 60 then
      for j, v in ipairs(values) do v = tonumber(v) if v and (not peak_v or v > peak_v) then peak_i, peak_v = j, v end end
    end
    local head = peak_i and 15 or 0
    local ch, foot = h - lh - 2 - head, y + h - lh - 2
    local function at(v) return foot - math.floor(ch * ((tonumber(v) or 0) - low) / (top - low)) end
    local base = at(0)
    local color = r.color or C.accent
    emit({'line', x + 4, base, x + w - 4, base, C.edge, 1})
    local step = (w - 8) / n
    if (r.kind or 'bar') == 'line' then
      local p = {}
      for j, v in ipairs(values) do
        p[#p + 1], p[#p + 2] = x + 4 + math.floor(step * (j - 0.5)), at(v)
      end
      if #p >= 4 then emit({'path', p, color, 3}) end
      for j = 1, #p, 2 do emit({'circle', p[j], p[j + 1], 3, color, true, 2}) end
    else
      local bw = math.max(2, math.floor(step) - 4)
      for j, v in ipairs(values) do
        local vy = at(v)
        local bx = x + 4 + math.floor(step * (j - 1)) + (math.floor(step) - bw) // 2
        local top_y, bh = math.min(vy, base), math.abs(vy - base)
        if bh > 0 then emit({'rect', bx, top_y, bw, bh, color, math.min(4, bw // 2)}) end
      end
    end
    if peak_i then
      local v = peak_v
      local s = math.type(v) == 'integer' and tostring(v) or (abs_ok(v) and ('%.0f'):format(v) or ('%.1f'):format(v))
      if v >= 10000 or v <= -10000 then s = ('%.1fk'):format(v / 1000):gsub('%.0k', 'k') end
      local px = x + 4 + math.floor(step * (peak_i - 0.5))
      local sw = (measure(s, 12))
      px = math.max(x + sw // 2, math.min(x + w - sw // 2, px))
      text(px, at(v) - 14, s, C.dim, 12, 'center', 'chart')
    end
    if labels then
      -- Every k-th label, k the fewest bars the widest label needs, so they thin out instead of being
      -- cut (past about seven bars every label was cut, and the check refused the app).
      local widest = 0
      for _, label in ipairs(labels) do widest = math.max(widest, (measure(tostring(label), 14))) end
      local k = math.max(1, math.ceil((widest + 4) / step))
      local room, right = math.max(8, math.floor(step * k) - 4), x
      for j = 1, #labels, k do
        local s, was_cut = fit(labels[j], 14, room)
        if was_cut then cut(labels[j], 14, room, s) end
        local lw = (measure(s, 14))
        local cx = math.max(x + lw // 2, math.min(x + w - lw // 2, x + 4 + math.floor(step * (j - 0.5))))
        if cx - lw // 2 >= right then           -- (a label pushed in from the edge may meet the next)
          text(cx, foot + 2, s, C.dim, 14, 'center', 'chart')
          right = cx - lw // 2 + lw + 4
        end
      end
    end
  end,
}
ROW.image = {
  measure = function(r) local p = r[1] return {h = type(p) == 'table' and p.h or 0} end,
  draw = function(r, m, x, y, w, h)
    local p = r[1]
    if type(p) ~= 'table' or type(p.data) ~= 'string' then error('ui.image(picture): a picture {w, h, data}', 0) end
    local left = x + (w - p.w) // 2
    emit({'pixels', left, y, p.w, p.h, p.data})
    if r.id ~= nil then target(left, y, p.w, p.h, r.id) end
  end,
}

return ROW
