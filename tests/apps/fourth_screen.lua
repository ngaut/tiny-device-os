-- jarvis-app 0000000000000000000000000000ab15 Lab
-- ux-expect: ux-cut
-- Four screens behind Prev and Next, Prev first: a fixed tapping order never got past the second
-- (Prev undid Next), so the cut label on the third went unjudged (Sensor Lab, 2026-12-13).
local ui = use 'ui'
ui.app{
  init = {screen = 1},
  view = function(s)
    local nav = ui.buttons{{'prev', 'Prev'}, {'next', 'Next'}}
    if s.screen == 3 then
      return ui.page{ui.title 'Moves', ui.stat('Tip forward and back together', '0 / 0'), nav}
    end
    return ui.page{ui.title('Screen ' .. s.screen), ui.stat('Value', tostring(s.screen)), nav}
  end,
  update = function(s, e)
    if e.tap == 'next' then s.screen = s.screen % 4 + 1
    elseif e.tap == 'prev' then s.screen = (s.screen + 2) % 4 + 1 end
  end,
}
