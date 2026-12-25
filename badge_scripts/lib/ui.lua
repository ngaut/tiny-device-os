-- ui: the library apps and the shell build screens with (badge_scripts/DESIGN.md). A screen is a tree:
-- the builders here make its nodes, layout.lua lays it out (rows.lua's widgets, shapes.lua's shapes,
-- recorded through pen.lua) and the kernel's gfx.scene repaints what changed. ui.app runs an app
-- (appkit.lua); ui.show draws a shell screen.
local _, rt = ...
local theme, typeset, layout, appkit = use 'theme', use 'typeset', use 'layout', use 'appkit'
local ui = {}

ui.colors, ui.zones = theme.colors, theme.zones
ui.fit, ui.readout, ui.lines = typeset.fit, typeset.readout, typeset.lines
ui.app = appkit.app

-- ------------------------------------------------------------------ builders
-- A node is a table with k (its kind). Builders take the main values positionally and options last.
-- A builder called wrong says how it is called, at the app's line: ui.dots(5) failed deep in the
-- library ("attempt to get length of a number value"), and ui.checks(items, done) or
-- ui.segments(items, 'id') were silently ignored, the ticks and the selection never shown.
local HOW = {
  title = 'ui.title(text)', text = 'ui.text(text, {size =, lines =})', note = 'ui.note(text)',
  big = 'ui.big(value, {color =})', stat = 'ui.stat(label, value)', bar = 'ui.bar(fraction)',
  buttons = 'ui.buttons{{id, label, main = true}, ...}', choices = 'ui.choices({{id, label}, ...}, {cols =} or the chosen id)',
  checks = 'ui.checks{{id, label, done = true}, ...}: an item is done in its own table',
  segments = 'ui.segments({{id, label}, ...}, selected): selected is the place or the id of the one chosen',
  dots = 'ui.dots({true, false, ...})', ring = 'ui.ring(fraction, text, {note =})', image = 'ui.image(picture)',
}
local LIST = {buttons = true, choices = true, checks = true, segments = true, dots = true, image = true}
local function node(k, t, ...)
  local args = table.pack(...)
  -- Options are {key = value} (or nothing: nil, false, as in cond and {size = 28}).
  local wrong = t ~= nil and t ~= false and (type(t) ~= 'table' or t[1] ~= nil)
  for i = 1, args.n do
    local v = args[i]
    if LIST[k] and i == 1 then wrong = wrong or (v ~= nil and v ~= false and type(v) ~= 'table')
    elseif type(v) == 'table' then wrong = true end
  end
  if wrong then error(('ui.%s is called %s'):format(k, HOW[k]), 2) end   -- (builders tail-call node)
  local n = {k = k}
  for key, v in pairs(t or {}) do n[key] = v end
  for i = 1, args.n do n[i] = args[i] end
  return n
end
-- A child that is a plain list (no k), as in ui.group{w = 240, h = 240, shapes}, gives its items in its
-- place: a list built in a loop is the natural way to write a drawing.
local LISTS = {page = true, group = true, row = true}
-- Children given under a name (ui.group{w =, h =, shapes = list}) are an error that shows the form:
-- ignored, a game's whole field (its ship, rocks and score) drew nothing and passed the check.
local function children(k, t)
  if type(t) ~= 'table' then error(('ui.%s{...}: give a table of children'):format(k), 2) end   -- (builders tail-call)
  local n, max = {k = k}, 0
  for key, v in pairs(t) do
    if math.type(key) == 'integer' and LISTS[k] then
      if key > max then max = key end
    else
      if LISTS[k] and type(v) == 'table' and type(v[1]) == 'table' and v[1].k then
        error(('ui.%s{...}: its children go in the list itself, not as %s =: ui.%s{w = , h = , %s} (a list built in a loop may be one item)')
          :format(k, tostring(key), k, tostring(key)), 2)
      end
      n[key] = v
    end
  end
  local j = 0
  for i = 1, max do
    local v = t[i]
    if type(v) == 'table' and v.k == nil and (v[1] ~= nil or next(v) == nil) then
      for _, item in ipairs(v) do j = j + 1 n[j] = item end
    elseif v ~= nil then
      j = j + 1 n[j] = v
    end
  end
  return n
end

-- A shape is the table it is given, marked with its kind: nothing is copied. An animation builds
-- dozens of shapes every frame, and copying each one took 13 ms of a frame of 70 on the badge. So one
-- table is one shape: given to two builders it is the same shape twice, which the check refuses.
local function shape(k, t)
  if type(t) ~= 'table' then error(('ui.%s{...}: give a table'):format(k), 2) end   -- (builders tail-call)
  t.k = k
  return t
end

function ui.page(t) return children('page', t) end
function ui.row(t) return children('row', t) end
function ui.group(t) return children('group', t) end
--@ row ui.title(text)                 size 20
function ui.title(text, o) return node('title', o, text) end
--@ row ui.text(text, {size =, lines =, color =})   wraps, size 18, up to 3 lines (about 20 letters or 10 Chinese characters a line)
function ui.text(text, o) return node('text', o, text) end
--@ row ui.note(text)                  small and dim, up to 2 lines (about 24 letters or 12 Chinese characters a line)
function ui.note(text, o) return node('note', o, text) end
--@ row ui.big(value, {color =, size =})   a large value (56 px, smaller when wide)
function ui.big(value, o) return node('big', o, value) end
--@ row ui.stat(label, value)          a label on the left, its value on the right
function ui.stat(label, value, o) return node('stat', o, label, value) end
--@ row ui.buttons{{id, label, main = true, disabled = true, bg =, color =}, ...}   one row of up to 3 buttons
function ui.buttons(items, o) return node('buttons', o, items) end
--@ row ui.choices(items, {cols =})    answers, menus, lists, keypads: items {id, label, bg =} or plain labels
--@ row+                                (ids 1, 2, 3...); ui.choices(items, id) lights the chosen one. A long list pages by itself.
-- (A chosen id as the second argument is the natural call, e.g. a city picker's ui.choices(cities, s.city):
-- it lights that choice.)
function ui.choices(items, o)
  if o ~= nil and o ~= false and type(o) ~= 'table' then o = {selected = o} end
  return node('choices', o, items)
end
--@ row ui.checks{{id, label, done = true}, ...}    a checklist; flip done on its tap (a long one pages)
function ui.checks(items, o) return node('checks', o, items) end
--@ row ui.segments({{id, label}, ...}, selected)   one mode of a few; selected: its place or its id
function ui.segments(items, selected, o) return node('segments', o, items, selected) end
--@ row ui.dots({true, false, ...})    marks (days done); not tappable
function ui.dots(marks, o) return node('dots', o, marks) end
--@ row ui.ring(fraction, text, {note =, color =})   a progress ring, its value inside
function ui.ring(fraction, text, o) return node('ring', o, fraction, text) end
--@ row ui.bar(fraction)               a progress bar
function ui.bar(fraction, o) return node('bar', o, fraction) end
--@ row ui.chart{values = {...}, labels = {...}, kind = 'bar' or 'line', max =, min =}   a chart (negatives hang below 0)
function ui.chart(t) return children('chart', t) end
--@ row ui.image(picture)              a picture from fx.picture
function ui.image(picture, o) return node('image', o, picture) end
--@ row ui.group{...} and ui.canvas{...} as rows (give their h); ui.row{a, b} puts rows side by side
--@ row+                                A list built in a loop may be one child: ui.group{w = 240, h = 240, shapes}
function ui.canvas(t) return children('canvas', t) end
--@ row ui.gap(px)
function ui.gap(px) return {k = 'gap', px} end
-- Shapes, in a group's own coordinates.
--@ shape ui.rect{x, y, w, h, color =, radius =}   ui.circle{x, y, r, color =, fill = true, width =}
function ui.rect(t) return shape('rect', t) end
function ui.circle(t) return shape('circle', t) end
--@ shape ui.arc{x, y, r, from = 0, to = 360, color =, width =}   degrees clockwise from 12 o'clock
function ui.arc(t) return shape('arc', t) end
--@ shape ui.line{x1, y1, x2, y2, color =, width =}   ui.path{points = {x1, y1, x2, y2, ...}, color =, width =}
function ui.line(t) return shape('line', t) end
function ui.path(t) return shape('path', t) end
--@ shape ui.poly{points = {x1, y1, x2, y2, x3, y3, ...}, color =}   a filled shape with smooth edges
function ui.poly(t) return shape('poly', t) end
--@ shape ui.label{x, y, text =, size =, align = 'left'|'center'|'right', color =, w =}   y: its top, it is size tall (centred on cy: y = cy - size // 2); color: one, or a list taken a letter in turn; w: cut to fit
function ui.label(t)
  if type(t) == 'table' and type(t.color) == 'table' and #t.color == 0 then
    error("ui.label{color = {'#ff3d71', '#ffe600', ...}}: a list of colours needs at least one", 2)
  end
  return shape('label', t)
end
--@ shape ui.button{x, y, w, h, id =, label =, main = true}   a pill button
function ui.button(t) return shape('button', t) end
function ui.target(t) return shape('target', t) end
-- A picture the firmware keeps (the shell's tile icons and app previews), by its key.
-- ui.icon{x, y, w, h, key, radius =}: radius rounds its corners as a rect's (the shell's tiles).
function ui.icon(t) return shape('icon', t) end

-- ------------------------------------------------------------------ showing a tree (the shell)
-- ui.show(tree [, bg]): lay out and draw a screen; ui.hit(x, y) then names the control there.
local C = theme.colors
local shown = {targets = {}, pages = {}, mem = {}}
function ui.show(tree, bg)
  local out = layout.place(tree, gfx.canvas(), shown.pages, nil, shown.mem)
  shown.targets = out.targets
  rt.targets(out.targets)
  return gfx.scene(out.nodes, bg or tree.bg or C.bg)
end
function ui.hit(x, y)
  local t = layout.hit(shown.targets, x, y)
  if t and t.more then shown.pages[t.more] = (shown.pages[t.more] or 0) + 1 return 'more' end
  return t and t[5], t
end
-- The box of the control id last shown, or nil.
function ui.box(id)
  for _, t in ipairs(shown.targets) do if t[5] == id then return t end end
end
-- The shell's screens change: forget their paging.
function ui.forget() shown.pages = {} end

return ui
