-- jarvis-app 0000000000000000000000000000c10c 吃药提醒
-- ux-expect: ux-error
-- A medicine reminder that reads the clock's answer as separate numbers: it fails when the answer comes.
local ui = use 'ui'
ui.app{
  init = {time = '--:--'},
  view = function(s) return ui.page{ui.title '吃药提醒', ui.big(s.time), ui.buttons{{'taken', '已吃药', main = true}}} end,
  update = function(s, e, fx)
    if e.type == 'start' or e.tap == 'taken' then fx.clock('time')
    elseif e.type == 'time' then
      local h, m = e.value, e.value + 1
      s.time = ('%02d:%02d'):format(h, m)
    end
  end,
}
