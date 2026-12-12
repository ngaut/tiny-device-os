-- jarvis-app 0000000000000000000000000000beef 喝水
-- ux-expect: ux-main
-- Two buttons marked main: neither reads as the one to press.
local ui = use 'ui'
ui.app{
  init = {n = 0},
  view = function(s)
    return ui.page{
      ui.title '喝水',
      ui.big(tostring(s.n)),
      ui.buttons{{'drink', '喝了', main = true}, {'reset', '重来', main = true}},
    }
  end,
  update = function(s, e)
    if e.tap == 'drink' then s.n = s.n + 1 elseif e.tap == 'reset' then s.n = 0 end
  end,
}
