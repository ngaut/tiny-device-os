-- jarvis-app 0000000000000000000000000000c0e2 Week dots
-- ux-expect: ux-error
-- ui.dots given a count, not its marks: it failed deep in the library ("attempt to get length of a
-- number value"); now the error says how ui.dots is called.
local ui = use 'ui'
ui.app{
  init = {done = 3},
  view = function(s)
    return ui.page{ui.title('This week'), ui.dots(s.done), ui.buttons{{'add', 'Done today', main = true}}}
  end,
  update = function(s, e) if e.tap == 'add' then s.done = s.done + 1 end end,
}
