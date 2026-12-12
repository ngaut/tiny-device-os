-- jarvis-app 000000000000000000000000000005lo Sparkle
-- ux-expect: ux-slow
-- Works a big loop on every tick, twenty times a second: far over a quarter of the badge.
local ui = use 'ui'
ui.app{
  init = {n = 0},
  view = function(s) return ui.page{ui.title 'Sparkle', ui.big(tostring(s.n % 1000))} end,
  update = function(s, e)
    if e.type == 'tick' then
      local x = 0
      for i = 1, 40000 do x = x + i % 7 end
      s.n = s.n + 1 + x % 2
    end
  end,
  tick = function() return 50 end,
}
