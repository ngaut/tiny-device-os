-- A deterministic interactive app for the journey runner. No services or storage.
local ui = use 'ui'
ui.app{
  init = {count = 0, ticks = 0, direction = 'Level', second = 0},
  view = function(s)
    return ui.page{
      ui.title('Journey test', {color = ui.colors.dim}),
      ui.text('Score ' .. s.count .. '!', {size = 22}),
      ui.note('Tick ' .. s.ticks .. '!'),
      ui.note(s.direction),
      ui.buttons{{'add', 'Add', main = true}},
    }
  end,
  update = function(s, e)
    if e.tap == 'add' then s.count = s.count + 1
    elseif e.type == 'tick' then
      if e.now - s.second >= 1000 then s.ticks, s.second = (s.ticks + 1) % 100, e.now end
      local _, roll = imu()
      s.direction = roll and (roll > 10 and 'Right' or roll < -10 and 'Left') or 'Level'
    end
  end,
  tick = function() return 100 end,
}
