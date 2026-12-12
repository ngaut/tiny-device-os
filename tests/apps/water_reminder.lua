-- jarvis-app 73a83a555d0d6b45b381d281e47cdd92 喝水提醒
-- ux-expect: none
-- A water reminder kept in the app's store: a count, a bar and one main button.
local ui = use 'ui'
local GOAL = 8

ui.app{
  init = function()
    local n = tonumber(store.get('water_count') or '') or 0
    return {count = math.max(0, math.min(999, math.floor(n))), logged = false}
  end,

  view = function(s)
    local done = s.count >= GOAL
    return ui.page{
      ui.title '喝水提醒',
      ui.text('该喝水啦', {size = 22}),
      ui.stat('今日喝水', s.count .. ' / ' .. GOAL .. ' 杯'),
      ui.bar(math.min(1, s.count / GOAL)),
      ui.note(s.logged and '已记录，继续保持' or '轻触按钮，记录一杯水'),
      ui.buttons{{done and 'again' or 'drink', done and '新的一天' or '我喝好了', main = true}},
      ui.buttons{{'reset', '重新计数'}},
    }
  end,

  update = function(s, e, fx)
    if e.tap == 'drink' then
      s.count, s.logged = s.count + 1, true
      fx.sound('chime')
    elseif e.tap == 'again' or e.tap == 'reset' then
      s.count, s.logged = 0, false
      fx.sound('ok')
    else
      return
    end
    store.set('water_count', tostring(s.count))
  end,
}
