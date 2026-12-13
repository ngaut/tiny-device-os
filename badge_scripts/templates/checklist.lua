-- Checklist: items to tick off, kept on the badge (a template: Jarvis fills P)
local ui = use 'ui'
local P = {} -- PARAMS: title, items = {text, ...}, language
local L = P.language == 'zh' and {again = '重新开始'} or {again = 'Start over'}

local function load()
  local saved, done = store.get('done') or '', {}
  for i = 1, #P.items do done[i] = saved:sub(i, i) == '1' end
  return done
end

ui.app{
  init = function() return {done = load()} end,
  view = function(s)
    local items, n = {}, 0
    for i, text in ipairs(P.items) do
      items[i] = {i, text, done = s.done[i]}
      if s.done[i] then n = n + 1 end
    end
    return ui.page{
      ui.title(('%s  %d/%d'):format(P.title, n, #P.items)),
      ui.checks(items),
      n == #P.items and ui.buttons{{'reset', L.again, main = true}} or false,   -- once all are ticked
    }
  end,
  update = function(s, e, fx)
    if type(e.tap) == 'number' and P.items[e.tap] then
      s.done[e.tap] = not s.done[e.tap]
      fx.sound(s.done[e.tap] and 'ok' or 'tick')
    elseif e.tap == 'reset' then
      s.done = {}
    else
      return
    end
    local bits = {}
    for i = 1, #P.items do bits[i] = s.done[i] and '1' or '0' end
    store.set('done', table.concat(bits))
  end,
}
