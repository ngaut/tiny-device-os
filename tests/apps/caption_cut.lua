-- jarvis-app 0000000000000000000000000000c0de 连环画说明
-- ux-expect: ux-cut
-- A caption on a button far too long for it: it would end in "...".
local ui = use 'ui'
ui.app{
  init = {page = 1},
  view = function(s)
    return ui.page{
      ui.title('第' .. s.page .. '页'),
      ui.buttons{{'next', '孙悟空一个筋斗翻了十万八千里来到天宫门前', main = true}},
    }
  end,
  update = function(s, e) if e.tap == 'next' then s.page = s.page % 3 + 1 end end,
}
