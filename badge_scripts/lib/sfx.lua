-- sfx: named sounds. sfx.play(name) -> false while Jarvis speaks
local sfx = {}
sfx.sounds = {
  beep = {{880, 120}},
  tick = {{1500, 15, 30}},
  ok = {{660, 90}, {0, 40}, {990, 140}},
  error = {{330, 200}, {0, 60}, {247, 300}},
  chime = {{784, 160}, {0, 40}, {988, 160}, {0, 40}, {1319, 260}},
  alarm = {{1000, 200}, {0, 100}, {1000, 200}, {0, 100}, {1000, 200}, {0, 400},
           {1000, 200}, {0, 100}, {1000, 200}, {0, 100}, {1000, 200}},
  win = {{523, 120}, {659, 120}, {784, 120}, {1047, 300}},
  lose = {{392, 200}, {330, 200}, {262, 400}},
}
function sfx.play(name)
  local m = sfx.sounds[name]
  if not m then error('sfx: no sound ' .. tostring(name), 2) end
  return melody(m)
end
return sfx
