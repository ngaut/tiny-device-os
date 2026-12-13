-- jarvis-app 0000000000000000000000000000ab12 Trip
-- ux-expect: none
-- More rows than one screen holds: the page pages itself into two screens (a "1/2 ›" pill), and the
-- main action, on the second screen, is a button on the first too. A tip calculator failed three
-- times as one too-tall page (2026-12-13).
local ui = use 'ui'
ui.app{
  init = {tip = 15, people = 2, bill = 42},
  view = function(s)
    return ui.page{
      ui.title 'Split the bill',
      ui.stat('Bill', ('$%d'):format(s.bill)),
      ui.segments({{10, '10%'}, {15, '15%'}, {20, '20%'}}, s.tip == 10 and 1 or s.tip == 15 and 2 or 3),
      ui.stat('People', tostring(s.people)),
      ui.buttons{{'fewer', '−'}, {'more', '+'}},
      ui.stat('Tip', ('$%.2f'):format(s.bill * s.tip / 100)),
      ui.big(('$%.2f'):format(s.bill * (1 + s.tip / 100) / s.people)),
      ui.buttons{{'reset', 'Reset', main = true}},
    }
  end,
  update = function(s, e)
    if type(e.tap) == 'number' then s.tip = e.tap
    elseif e.tap == 'more' then s.people = s.people + 1
    elseif e.tap == 'fewer' then s.people = math.max(1, s.people - 1)
    elseif e.tap == 'reset' then s.tip, s.people = 15, 2 end
  end,
}
