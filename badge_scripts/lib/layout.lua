-- layout: a screen tree laid out into scene nodes and hit targets (badge_scripts/DESIGN.md, "Layout").
-- A page stacks rows (rows.lua) in the round 240 square; a group places shapes (shapes.lua) where it
-- says; a canvas draws itself. Everything is recorded through pen. layout.place lays out a tree;
-- layout.hit names the control under a finger.
local pen, shapes, rows, theme, typeset = use 'pen', use 'shapes', use 'rows', use 'theme', use 'typeset'
local C, Z = theme.colors, theme.zones
local emit, target, flaw = pen.emit, pen.target, pen.flaw
local layout = {}

-- Reuse: what a layout made, kept per surface (an app, the shell). A row, or a shape that measures
-- text, the same as last time at the same place gives the same scene nodes and targets again without
-- being laid out; on the badge laying out is most of an update's time. Rows are compared with a
-- snapshot taken when they were laid out, so a table the app changed in place is never mistaken for
-- the same. A plain shape (PLAIN below) is laid out afresh each time: that is one call, and comparing
-- and snapshotting it cost three times as much, moving or still (70 shapes: 20 000 instructions with
-- reuse against 6 400 without; a frame of them on the badge 113 ms against 71 when all move, 53
-- against 46 when all but one are still).
local function snapshot(v, depth)
  if type(v) ~= 'table' or depth > 4 then return v end
  local c = {}
  for k, x in pairs(v) do c[k] = snapshot(x, depth + 1) end
  return c
end
local function same(a, b, depth)
  if type(a) ~= 'table' or type(b) ~= 'table' then return a == b end
  if depth > 4 then return false end
  for k, v in pairs(a) do if not same(v, rawget(b, k), depth + 1) then return false end end
  for k in pairs(b) do if rawget(a, k) == nil then return false end end
  return true
end

local place_group, place_canvas, page
-- The shapes that only record what they are given: nothing to measure, so nothing worth remembering.
local PLAIN = {rect = true, circle = true, arc = true, line = true, path = true, poly = true, image = true, icon = true,
  target = true}

-- mem: what this group's children made last time (reuse, above), or nil. row: the group is a page row,
-- so a shape outside its box would land on the other rows (the check refuses that).
function place_group(g, x, y, w, h, mem, row)
  local old, kids = mem and mem.x == x and mem.y == y and mem.kids, mem and {}
  local judging = pen.judging()
  for i, s in ipairs(g) do
    local k = type(s) == 'table' and s.k
    if judging and k and pen.again(s) then
      flaw('ux-layout', 'one table is given as two shapes (child %d of a group, a %s): each shape needs a table of its own, as in ui.%s{...} written where it is used',
        i, k, k)
    end
    local keep = kids and not PLAIN[k]
    local o = keep and old and old[i]
    if o and k ~= 'group' and k ~= 'page' and same(s, o.snap, 0) then
      pen.replay(o.nodes, o.targets)
      kids[i] = o
    else
      local n0, t0
      if keep then n0, t0 = pen.mark() end
      local sub = keep and (o and o.sub or {}) or nil
      if k == 'group' then place_group(s, x + (s.x or 0), y + (s.y or 0), s.w or w, s.h or h, sub)
      elseif k == 'canvas' then place_canvas(s, x + (s.x or 0), y + (s.y or 0), s.w or w, s.h or h)
      elseif k == 'page' then page(s, x + (s.x or 0), y + (s.y or 0), sub)   -- a page in a 240 square at its x, y
      elseif s then
        local f = shapes[k]
        if not f then
          error(('ui.group: child %d is a shape (rect, circle, arc, line, path, poly, label, button, image, icon, target), a group, '..
            'a canvas or a page'):format(i), 0)
        end
        local bx, by, bw, bh = f(s, x, y)
        if row and (bx < -3 or by < -3 or bx + bw > w + 3 or by + bh > h + 3) then
          -- Say which edge and by how much: told only "draw inside it", a model kept a label at the
          -- group's bottom and shrank the group three times. A game field far outside wants a canvas.
          local over = {{'top', -by}, {'bottom', by + bh - h}, {'left', -bx}, {'right', bx + bw - w}}
          table.sort(over, function(a, b) return a[2] > b[2] end)
          local far = over[1][2] > math.max(40, h // 2)
          flaw('ux-layout', 'a %s (x %d..%d, y %d..%d) is %d px past the %s of its %d x %d group: %s',
            k, bx // 1, (bx + bw) // 1, by // 1, (by + bh) // 1, over[1][2] // 1, over[1][1], w // 1, h // 1,
            far and 'a game field fits as a ui.canvas without h, which takes the room left'
              or ('move it in, or make the group bigger' .. (k == 'label' and ' (a label is as tall as its size)' or '')))
        end
        if s.id ~= nil and k ~= 'button' and k ~= 'target' then target(x + bx, y + by, bw, bh, s.id, s.pad, {drag = s.drag, ox = x, oy = y}) end
      end
      if keep then
        local nodes, targets = pen.since(n0, t0)
        kids[i] = {snap = snapshot(s, 0), nodes = nodes, targets = targets, sub = sub}
      end
    end
  end
  if mem then mem.x, mem.y, mem.kids = x, y, kids end
  if g.id ~= nil then target(x, y, w, h, g.id, 0, {drag = g.drag, ox = x, oy = y, area = true}) end
end

function place_canvas(c, x, y, w, h)
  local draw = c.draw
  if type(draw) ~= 'function' then error('ui.canvas{draw = function(w, h) ... end}: draw is a function', 0) end
  emit({'canvas', x, y, w, h, draw, c.rev or 0})
  if c.id ~= nil then target(x, y, w, h, c.id, 0, {drag = c.drag, ox = x, oy = y, area = true}) end
end

-- The kinds a page row may be: the widgets, and the containers below.
local ROW = {}
for k, v in pairs(rows) do ROW[k] = v end
local KINDS = 'title, text, note, big, stat, buttons, choices, checks, segments, dots, ring, bar, chart, image, group, canvas, row or gap'

ROW.group = {
  measure = function(r) if not (r.w and r.h) then error('ui.group{w = , h = , ...}: give its w and h', 0) end return {h = r.h} end,
  draw = function(r, m, x, y, w, h)
    -- (A group that takes a row and draws nothing is a blank on the screen: the check says so.)
    if #r == 0 and r.w >= Z.tap and r.h >= Z.tap then
      flaw('ux-empty', 'a %d x %d group draws nothing, a blank on the screen: give it shapes in its list (a background rect shows where it is): ui.group{w = , h = , shapes}', r.w // 1, r.h // 1)
    end
    place_group(r, x + (w - r.w) // 2, y, r.w, r.h, nil, true)
  end,
}
ROW.canvas = {
  measure = function(r) if r.h then return {h = r.h} end return {flex = true, nat = 240, min = 40} end,
  draw = function(r, m, x, y, w, h) local cw = math.min(r.w or w, w) place_canvas(r, x + (w - cw) // 2, y, cw, h) end,
}
ROW.row = {
  measure = function(r, shrink, width)
    local n, hh, cw = #r, 0, (width - (#r - 1) * 6) // math.max(1, #r)
    for _, c in ipairs(r) do
      local k = ROW[c.k]
      if not k or c.k == 'row' then error('ui.row: a child is a row kind (not a row)', 0) end
      local cm = k.measure(c, shrink, cw)
      hh = math.max(hh, cm.h or cm.nat or 0)
    end
    return {h = n > 0 and hh or 0}
  end,
  draw = function(r, m, x, y, w, h, primary, key)
    local n = #r
    local cw = (w - (n - 1) * 6) // n
    for j, c in ipairs(r) do
      local cm = ROW[c.k].measure(c, {}, cw)
      cm.h = cm.h or h
      ROW[c.k].draw(c, cm, x + (j - 1) * (cw + 6), y, cw, h, primary and j == 1, key .. '.' .. j)
    end
  end,
}

-- The width of the round glass at rows y0..y1 of the square (the breathing rim covers r > 150).
local RIM = 152
local function half(y0, y1)
  local dy = math.max(math.abs(y0 - 120), math.abs(y1 - 120))
  if dy >= RIM then return 0 end
  return math.min(108, math.floor(math.sqrt(RIM * RIM - dy * dy)))
end

-- The rows of a page placed in top..bottom: {rows = {{y, h, i}}, ms, g}. Too tall: tighter gaps, two
-- columns of choices, smaller big values, then smaller text; still too tall, split(live, ms) may page
-- it (page, below), else it is a flaw.
local function plan(list, top, bottom, measured, split)
  local shrink, ms, live, g = {}, {}, {}, 8
  local fixed, least
  local function total()
    fixed, least, live = 0, 0, {}
    for i, r in ipairs(list) do
      local m = measured(i, r, shrink)
      ms[i] = m
      if m.flex then least = least + m.min live[#live + 1] = i
      elseif m.h > 0 then fixed = fixed + m.h live[#live + 1] = i end
    end
    return fixed + least + math.max(0, #live - 1) * g - (bottom - top)
  end
  local over = total()
  if over > 0 then g = 4 over = total() end
  if over > 0 then shrink.cols = true over = total() end
  if over > 0 then shrink.big = over over = total() end
  if over > 0 then shrink.text = true over = total() end
  if over > 0 and split then
    local paged = split(live, ms)
    if paged then return paged end
  end
  if over > 0 then
    local parts, tall = {}, nil
    for _, i in ipairs(live) do
      local h = ms[i].h or ms[i].min
      parts[#parts + 1] = ('%s %d'):format(list[i].k, h)
      if (list[i].k == 'group' or list[i].k == 'canvas') and (not tall or h > tall.h) then tall = {k = list[i].k, h = h} end
    end
    -- A drawing taller than its room is the usual cause: say how tall it may be here, or, when that
    -- would squeeze it to a strip (a game field), how it takes the room left without dropping the
    -- page's other rows ("its own screen" made a model return the field alone, with no Start button).
    -- (Short: a refusal's room is shared with the screen's other flaws and its picture: check.lua ROOM.)
    local room = tall and tall.h - over
    local hint = ': show less on this screen, or split it into screens'
    if room and room >= 100 then
      hint = ('; here a %s may be at most %d px tall, or split the screen'):format(tall.k, room)
    elseif tall then
      hint = ': a ui.canvas without h takes the room left (or full = true, score and buttons drawn inside)'
    end
    if #parts > 8 then parts = {parts[1], parts[2], parts[3], parts[4], parts[5], parts[6], parts[7], ('%d more'):format(#parts - 7)} end
    flaw('ux-layout', 'the page needs %d px and the screen has %d (%s)%s',
      bottom - top + over, bottom - top, table.concat(parts, ', '), hint)
    for _, i in ipairs(live) do
      local m = ms[i]
      if m.flex and over > 0 then
        local c = math.max(0, math.min(over, m.min - 24))
        m.min, least, over = m.min - c, least - c, over - c
      end
    end
  end
  local spare = math.max(0, (bottom - top) - fixed - least - math.max(0, #live - 1) * g)
  for _, i in ipairs(live) do
    local m = ms[i]
    if m.flex then
      local more = math.min(spare, m.nat - m.min)
      m.h, spare = m.min + more, spare - more
    end
  end
  if #live > 1 then
    local add = math.min(8, spare // (#live + 1))
    g, spare = g + add, spare - add * (#live - 1)
  end
  local placed, y = {}, top + spare // 2
  for _, i in ipairs(live) do
    local h = ms[i].h
    if y + h > bottom + 2 then break end
    placed[#placed + 1] = {y = y, h = h, i = i}
    y = y + h + g
  end
  return {rows = placed, ms = ms}
end

-- Lay out page p in a 240 square whose corner is at ox, oy; mem: what it made last time, or nil.
function page(p, ox, oy, mem)
  local list = {}
  local n = 0
  for k in pairs(p) do if math.type(k) == 'integer' and k > n then n = k end end
  for i = 1, n do
    local r = p[i]
    if r then
      if type(r) ~= 'table' or not ROW[r.k] then error(('ui.page: row %d is a ui row: %s'):format(i, KINDS), 0) end
      list[#list + 1] = r
    end
  end
  local main = true
  for _, r in ipairs(list) do
    if r.k == 'buttons' then
      for _, it in ipairs(r[1] or {}) do if type(it) == 'table' and (it.main or it.bg) then main = false end end
    end
  end
  local top, bottom = p.top or 2, p.bottom or 238
  local old = mem and mem.top == top and mem.bottom == bottom and mem.ox == ox and mem.oy == oy and mem.rows
  local keep = {}
  for i, r in ipairs(list) do
    local o = old and old[i]
    keep[i] = o and same(r, o.snap, 0) and o or false
  end
  local function measure(i, r, shrink)
    if keep[i] and next(shrink) == nil then return keep[i].m end
    return ROW[r.k].measure(r, shrink, 196)
  end
  -- Too tall even shrunk: the rows page by themselves, as a long list does, up to 3 screens with a
  -- "1/2 ›" pill at the bottom (the runtime's, never the app's); a leading title stays on each. A row
  -- taller than a screen, or more than 3 screens, is still a flaw: paging cannot help it, or the page
  -- tries to hold a whole app. (Page overflow was the writer's most common refusal by far.)
  local room = bottom - top - Z.tap - Z.gap
  -- A row too tall to share a screen with the title gets a screen of its own without it (bare); the
  -- title stays on the others (it once left every screen for one such row).
  local function parts_of(live, ms, pin)
    local pin_h = pin and (ms[pin].h or ms[pin].min) + 4 or 0
    local parts, cur, used = {}, {}, 0
    local function close() if #cur > 0 then parts[#parts + 1] = cur end cur, used = {}, 0 end
    for _, i in ipairs(live) do
      if i ~= pin then
        local h = ms[i].h or ms[i].min
        if h > room then return nil end
        if h + pin_h > room then
          close()
          cur = {i, bare = true}
          close()
        else
          local need = (#cur > 0 and used + 4 or 0) + h
          if #cur > 0 and need + pin_h > room then close() need = h end
          cur[#cur + 1], used = i, need
        end
      end
    end
    close()
    if #parts < 2 or #parts > 3 then return nil end
    return parts
  end
  local function split(live, ms)
    local pin = list[live[1]].k == 'title' and live[1] or nil
    local parts = pin and parts_of(live, ms, pin)
    if not parts then pin, parts = nil, parts_of(live, ms, nil) end
    if not parts then return nil end
    local key = ('page %d,%d'):format(ox, oy)
    local at = (pen.page(key) or 0) % #parts + 1
    local sub = {}
    if pin and not parts[at].bare then sub[1] = pin end
    for _, i in ipairs(parts[at]) do sub[#sub + 1] = i end
    local rows_at = {}
    for j, i in ipairs(sub) do rows_at[j] = list[i] end
    local paged = plan(rows_at, top, bottom - Z.tap - Z.gap, function(j, r, shrink) return measure(sub[j], r, shrink) end)
    local ms_at = {}
    for j, m in pairs(paged.ms) do ms_at[sub[j]] = m end
    for _, row in ipairs(paged.rows) do row.i = sub[row.i] end
    -- The screen's main action on another screen stays at hand: the bottom row is that button (it
    -- acts) and a small "›" to the rest. A quiz's Next behind a plain "1/2 ›" was lost, and a Pause
    -- the wearer asked to keep in sight was a pager labelled Pause.
    local action
    for j, part in ipairs(parts) do
      for _, i in ipairs(j == at and {} or part) do
        if list[i].k == 'buttons' then
          for _, it in ipairs(list[i][1] or {}) do
            if type(it) == 'table' and it.main and not it.disabled and not action then
              local id = it.id
              if id == nil then id = it[1] end
              action = {id = id, label = tostring(it.label or it[2] or '')}
            end
          end
        end
      end
    end
    for _, i in ipairs(parts[at]) do
      if list[i].k == 'buttons' then
        for _, it in ipairs(list[i][1] or {}) do if type(it) == 'table' and it.main then action = nil end end
      end
    end
    paged.ms, paged.pager = ms_at, {key = key, at = at, n = #parts, action = action and action.id ~= nil and action or nil}
    return paged
  end
  local placed = plan(list, top, bottom, measure, split)
  local made = {}
  for _, row in ipairs(placed.rows) do
    local r, o, key = list[row.i], keep[row.i], tostring(row.i)
    local primary = main and r.k == 'buttons'
    if o and o.y == row.y and o.h == row.h and o.primary == primary and o.page == pen.page(key) then
      pen.replay(o.nodes, o.targets)
      made[row.i] = o
    else
      local n0, t0 = pen.mark()
      local w = 2 * half(row.y, row.y + row.h)
      ROW[r.k].draw(r, placed.ms[row.i], ox + 120 - w // 2, oy + row.y, w, row.h, primary, key)
      local nodes, targets = pen.since(n0, t0)
      made[row.i] = {snap = snapshot(r, 0), m = placed.ms[row.i], y = row.y, h = row.h, primary = primary,
                     page = pen.page(key), nodes = nodes, targets = targets}
    end
    if r.k == 'buttons' then main = false end
  end
  local pg = placed.pager
  if not pg then pen.unpage(('page %d,%d'):format(ox, oy)) end
  if pg then
    local y = oy + bottom - Z.tap
    if pg.action then
      local x = ox + 120 - 94
      pen.pill(pg.action.id, x, y, 126, Z.tap, typeset.fit(pg.action.label, 18, 118), nil, C.accent, 18, nil, true)
      pen.pill({more = pg.key}, x + 132, y, 56, Z.tap, '›', C.dim, nil, 20)
    else
      pen.pill({more = pg.key}, ox + 120 - 55, y, 110, Z.tap, ('%d/%d ›'):format(pg.at, pg.n), C.dim, nil, 18)
    end
    pen.last_target().more = pg.key
  end
  if mem then mem.top, mem.bottom, mem.ox, mem.oy, mem.rows = top, bottom, ox, oy, made end
end

-- Lay out a tree, in canvas coordinates: {nodes (scene nodes), targets, texts, mains} (pen.finish).
-- size: the canvas (240 or 360); pages: the paging of long lists, kept by the caller; facts: the check's
-- flaw list, or nil; mem: a table kept for this surface between layouts (reuse, above), or nil. The
-- check passes facts and no mem: it judges everything it lays out.
local function place(tree, size, pages, facts, mem)
  if type(tree) ~= 'table' then error('a view returns ui.page{...}, ui.group{...} or ui.canvas{...}', 0) end
  pen.begin(pages, facts)
  local offset = (size or 240) == 360 and 60 or 0
  if mem and mem.k ~= tree.k then for k in pairs(mem) do mem[k] = nil end end
  if mem then mem.k = tree.k end
  if tree.k == 'page' then page(tree, offset, offset, mem)
  elseif tree.k == 'group' then place_group(tree, 0, 0, tree.w or size, tree.h or size, mem)
  elseif tree.k == 'canvas' then place_canvas(tree, 0, 0, tree.w or size, tree.h or size)
  else error(('a view returns ui.page{...}, ui.group{...} or ui.canvas{...}, not %s'):format(tostring(tree.k)), 0) end
  return pen.finish()
end
layout.place = place

-- ------------------------------------------------------------------ hits
-- The control at (x, y): a visible box wins; else the one whose padding alone holds it. A press
-- between two paddings, or on a disabled control's, is nobody's.
local function hit(targets, x, y)
  for i = #targets, 1, -1 do
    local t = targets[i]
    if x >= t[1] and x < t[1] + t[3] and y >= t[2] and y < t[2] + t[4] then return t end
  end
  local match
  for _, t in ipairs(targets) do
    local p = t[6] or 0
    local l, top, r, b = p, p, p, p
    if t.pad4 then l, top, r, b = t.pad4[1], t.pad4[2], t.pad4[3], t.pad4[4] end
    if p > 0 and x >= t[1] - l and x < t[1] + t[3] + r and y >= t[2] - top and y < t[2] + t[4] + b then
      if match and match[5] ~= t[5] then return nil end
      match = t
    end
  end
  return match
end
layout.hit = hit

return layout
