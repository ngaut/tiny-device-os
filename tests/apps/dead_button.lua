-- jarvis-app 00000000000000000000000000000dea Counter
-- ux-expect: ux-dead
-- A counter whose Undo button was never wired up: tapping it does nothing.
local ui = use 'ui'
ui.app{
  init = {n = 0},
  view = function(s)
    return ui.page{ui.title 'Counter', ui.big(tostring(s.n)), ui.buttons{{'add', '+1', main = true}, {'undo', 'Undo'}}}
  end,
  update = function(s, e) if e.tap == 'add' then s.n = s.n + 1 end end,
}
