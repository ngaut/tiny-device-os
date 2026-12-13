-- prefs: the wearer's settings, kept in the shell's store. The kernel holds only the live values
-- (on a new badge, or in safe mode, its defaults), so the shell sets them again when it starts.
-- settings.lua changes them; shell.lua restores them and lights the screen at `light`.
local _, rt = ...
local P = {}
local light, unmute = 60, 30                     -- the screen's level when it is on; what Mute gives back
local app_light                                  -- an app's brightness() while it holds one (app_light)
local APP_LIGHT_MIN = 5                          -- an app never takes the screen quite dark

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

-- The level the lit screen shows: the app's while it holds one, else the wearer's.
function P.light() return app_light or light end
function P.unmute() return unmute end

-- An app's wish (nil: given back). Never kept: it ends with the app. The shell lights the screen at
-- P.light() when it is not resting.
function P.app_light(v) app_light = v and math.max(APP_LIGHT_MIN, math.min(100, v)) end

-- The wearer's choice wins over an app's until the app asks again.
function P.set_light(v)
  light, app_light = v, nil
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
