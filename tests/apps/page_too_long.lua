-- jarvis-app 0000000000000000000000000000ab13 Everything
-- ux-expect: ux-layout
-- A page that would take more than three screens is still refused: it tries to hold a whole app.
local ui = use 'ui'
ui.app{
  init = {n = 0},
  view = function(s)
    local rows = {ui.title 'Everything'}
    for i = 1, 30 do rows[#rows + 1] = ui.stat('Row ' .. i, tostring(i + s.n)) end
    rows[#rows + 1] = ui.buttons{{'go', 'Go', main = true}}
    return ui.page(rows)
  end,
  update = function(s, e) if e.tap == 'go' then s.n = s.n + 1 end end,
}
