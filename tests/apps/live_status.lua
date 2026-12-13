-- jarvis-app 0000000000000000000000000000ab18 Status
-- ux-expect: none
-- The same status screen done right: it ticks every 30 s, reads the battery and asks the clock again.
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
    if e.type == 'start' or e.type == 'tick' then
      s.battery = battery() or 0
      fx.clock('clock_result')
    elseif e.type == 'clock_result' and e.ok then
      s.time = ('%02d:%02d'):format(e.value.hour, e.value.min)
    end
  end,
  tick = function() return 30000 end,
}
