-- jarvis-app 0000000000000000000000000000c0e3 Habits
-- ux-expect: none
-- Four habits with a title, a note and two buttons: the checklist pages itself as a list, so the
-- screen keeps its title, note and buttons (it once spread over three screens, the first with no habit).
-- A chart below the fold has negative values and twelve labels: they thin out instead of being cut.
local ui = use 'ui'
ui.app{
  init = {screen = 'home', habits = {
    {name = 'Water 喝水', done = false}, {name = 'Walk', done = true},
    {name = 'Read 阅读', done = false}, {name = 'Stretch', done = false}}},
  view = function(s)
    if s.screen == 'week' then
      return ui.page{
        ui.title('Low °C, 12 months'),
        ui.chart{kind = 'bar', values = {-6, -4, 2, 9, 15, 20, 23, 22, 16, 9, 1, -4},
          labels = {'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'}},
        ui.buttons{{'back', 'Back', main = true}},
      }
    end
    local items, met = {}, 0
    for i, h in ipairs(s.habits) do
      items[i] = {i, h.name, done = h.done}
      if h.done then met = met + 1 end
    end
    return ui.page{
      ui.title('Habits 习惯'),
      ui.note(('%d of %d done today'):format(met, #s.habits)),
      ui.checks(items),
      ui.buttons{{'week', 'Week'}, {'reset', 'Reset', main = true}},
    }
  end,
  update = function(s, e)
    if type(e.tap) == 'number' then s.habits[e.tap].done = not s.habits[e.tap].done
    elseif e.tap == 'week' then s.screen = 'week'
    elseif e.tap == 'back' then s.screen = 'home'
    elseif e.tap == 'reset' then for _, h in ipairs(s.habits) do h.done = false end end
  end,
}
