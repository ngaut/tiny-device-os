-- jarvis-app 0000000000000000000000000000ab17 Status
-- ux-expect: ux-stale
-- A status screen that reads the battery and asks the clock once, at start, and asks for no ticks:
-- a minute later it still shows the old time and level (a Sensor Lab's Status screen did this).
local ui = use 'ui'
ui.app{
  init = {time = '--:--', battery = 0},
  view = function(s)
    return ui.page{
      ui.title 'Status',
      ui.stat('Time', s.time),
      ui.stat('Battery', ('%d%%'):format(s.battery)),
    }
  end,
  update = function(s, e, fx)
    if e.type == 'start' then
      s.battery = battery() or 0
      fx.clock('clock_result')
    elseif e.type == 'clock_result' and e.ok then
      s.time = ('%02d:%02d'):format(e.value.hour, e.value.min)
    end
  end,
}
