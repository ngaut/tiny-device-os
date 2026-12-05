-- core: more than one handler per event (libraries listen too: motion)
local core = {}
local raw_on = on
local libs, app, installed = {}, {}, {}

local function install(ev)
  if installed[ev] then return end
  installed[ev] = true
  libs[ev] = libs[ev] or {}
  raw_on(ev, function(...)
    local err
    for _, f in ipairs(libs[ev]) do                  -- a library's error does not stop the others
      local ok, e = pcall(f, ...)
      if not ok and not err then err = e end
    end
    local a = app[ev]
    if a then a(...) end
    if err then error(err, 0) end
  end)
end

-- for libraries: f(...) on every `ev`, before the program's own handler
function core.listen(ev, f)
  install(ev)
  table.insert(libs[ev], f)
end

-- the program's on(event, fn): one handler per event, as before
function on(ev, f)
  if type(ev) ~= 'string' or (f ~= nil and type(f) ~= 'function') then error('on(event, function)', 2) end
  install(ev)
  app[ev] = f
end

return core
