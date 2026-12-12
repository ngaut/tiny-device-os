-- jarvis-app 73a83a555d0d6b45b381d281e47cdd92 喝水提醒
-- ux-expect: ux-glyph
-- A water reminder whose title begins with a drop emoji the font cannot draw.
local ui = use 'ui'
ui.app{
  init = {n = 0},
  view = function(s)
    return ui.page{ui.title '💧 喝水提醒', ui.big(s.n .. ' 杯'), ui.buttons{{'drink', '喝了一杯', main = true}}}
  end,
  update = function(s, e) if e.tap == 'drink' then s.n = s.n + 1 end end,
}
