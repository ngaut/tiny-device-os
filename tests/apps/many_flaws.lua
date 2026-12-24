-- jarvis-app 000000000000000000000000000ab0f1 Scores
-- ux-expect: ux-main
-- Three flaws on one screen (two main buttons, a control too small, two labels over each other): the
-- check names them all at once, with where everything on the screen is, so one more try can fix it.
local ui = use 'ui'
ui.app{
  init = {a = 0},
  view = function(s)
    return ui.page{
      ui.title('Scores ' .. s.a),
      ui.group{w = 200, h = 60,
        ui.label{x = 10, y = 10, text = 'Home team', size = 16},
        ui.label{x = 40, y = 14, text = 'Away team', size = 16},
        ui.rect{x = 170, y = 10, w = 20, h = 20, color = 0x1d3047, id = 'tiny'},
      },
      ui.buttons{{'plus', '+1', main = true}, {'reset', 'Reset', main = true}},
    }
  end,
  update = function(s, e)
    if e.tap == 'plus' then s.a = s.a + 1 elseif e.tap == 'reset' then s.a = 0 elseif e.tap == 'tiny' then s.a = s.a + 2 end
  end,
}
