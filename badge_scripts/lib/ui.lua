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
local function opts(t) return type(t) == 'table' and t or {} end
local function node(k, t, ...)
  local n = {k = k}
  for key, v in pairs(opts(t)) do n[key] = v end
  local args = table.pack(...)
  for i = 1, args.n do n[i] = args[i] end
  return n
end
local function children(k, t)
  if type(t) ~= 'table' then error(('ui.%s{...}: give a table of children'):format(k), 3) end
  local n = {k = k}
  for key, v in pairs(t) do n[key] = v end
  return n
end

function ui.page(t) return children('page', t) end
function ui.row(t) return children('row', t) end
function ui.group(t) return children('group', t) end
function ui.title(text, o) return node('title', o, text) end
function ui.text(text, o) return node('text', o, text) end
function ui.note(text, o) return node('note', o, text) end
function ui.big(value, o) return node('big', o, value) end
function ui.stat(label, value, o) return node('stat', o, label, value) end
function ui.buttons(items, o) return node('buttons', o, items) end
function ui.choices(items, o) return node('choices', o, items) end
function ui.checks(items, o) return node('checks', o, items) end
function ui.segments(items, selected, o) return node('segments', o, items, selected) end
function ui.dots(marks, o) return node('dots', o, marks) end
function ui.ring(fraction, text, o) return node('ring', o, fraction, text) end
function ui.bar(fraction, o) return node('bar', o, fraction) end
function ui.gap(px) return {k = 'gap', px} end
function ui.chart(t) return children('chart', t) end
function ui.image(picture, o) return node('image', o, picture) end
function ui.canvas(t) return children('canvas', t) end
-- Shapes, in a group's own coordinates.
function ui.rect(t) return children('rect', t) end
function ui.circle(t) return children('circle', t) end
function ui.arc(t) return children('arc', t) end
function ui.line(t) return children('line', t) end
function ui.path(t) return children('path', t) end
function ui.label(t) return children('label', t) end
function ui.button(t) return children('button', t) end
function ui.target(t) return children('target', t) end
-- A picture the firmware keeps (the shell's tile icons and app previews), by its key.
function ui.icon(t) return children('icon', t) end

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
