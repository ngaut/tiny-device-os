-- prefs: the wearer's settings, kept in the shell's store. The kernel holds only the live values
-- (on a new badge, or in safe mode, its defaults), so the shell sets them again when it starts.
-- settings.lua changes them; shell.lua restores them and lights the screen at `light`.
local _, rt = ...
local P = {}
local light, unmute = 60, 30                     -- the screen's level when it is on; what Mute gives back

local function saved(k, lo, hi)
  local v = math.tointeger(tonumber(store.get(k) or ''))
  return v and v >= lo and v <= hi and v or nil
end

-- The shell's start: the kept volume and voice replies back in the kernel, the light remembered.
function P.restore()
  local v = saved('volume', 0, 100)
  if v then rt.sys('volume', v) end
  light = saved('light', 1, 100) or light
  unmute = saved('unmute', 1, 100) or unmute
  local r = store.get('replies')
  if r then rt.sys('voice_replies', r == '1') end
end

function P.light() return light end
function P.unmute() return unmute end

function P.set_light(v)
  light = v
  rt.sys('backlight', v)
  store.set('light', tostring(v))
end

-- 0 mutes; the level before is what Mute gives back.
function P.set_volume(v)
  local before = rt.sys('volume')
  if v == 0 and type(before) == 'number' and before > 0 then
    unmute = before
    store.set('unmute', tostring(before))
  end
  rt.sys('volume', v)
  store.set('volume', tostring(v))
end

function P.set_replies(on)
  rt.sys('voice_replies', on)
  store.set('replies', on and '1' or '0')
end

return P
