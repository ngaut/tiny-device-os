-- jarvis-app 0000000000000000000000000000ab11 Stars
-- ux-expect: none
-- A drawing built in a loop and given to its group as one list: the group takes the list's shapes.
local ui = use 'ui'
ui.app{
  init = {n = 5},
  view = function(s)
    local shapes = {}
    for i = 1, s.n do
      shapes[#shapes + 1] = ui.circle{x = 20 + (i - 1) * 40, y = 30, r = 10, fill = true}
    end
    return ui.page{
      ui.title 'Stars',
      ui.group{w = 200, h = 60, shapes},
      ui.buttons{{id = 'more', label = 'More', main = true}},
    }
  end,
  update = function(s, e) if e.tap == 'more' then s.n = s.n % 5 + 1 end end,
}
