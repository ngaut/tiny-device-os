-- screen: a screen or a data app as Jarvis describes it, data in ui.lua's words, never code
-- (server/jarvis/scripts/screens.py checks every field first). A page of rows or a picture of shapes;
-- a data app adds state, {expressions} in its texts, and taps that change its state. The shell shows
-- Jarvis's screens with it (widgets.lua) and every data app carries a copy of it (Jarvis writes it into
-- the app), so a screen kept as an app looks the same, and an app is changed by changing its data.
local ui = use 'ui'
local S = {}

-- ------------------------------------------------------------------ expressions
-- Numbers and true/false: + - * / %, comparisons (== != < <= > >=), and or not, ( ), and min, max,
-- floor, round, abs. A name is the app's state. Compiled once per text.
local FN = {
  min = math.min, max = math.max, floor = math.floor, abs = math.abs,
  round = function(x) return math.floor(x + 0.5) end,
}
local function lex(src)
  local out, i = {}, 1
  while i <= #src do
    local c = src:sub(i, i)
    if c:match('%s') then i = i + 1
    else
      local num = src:match('^%d+%.?%d*', i)
      local name = not num and src:match('^[%a_][%w_]*', i)
      local op = not num and not name and (src:match('^[<>=!]=', i) or src:match('^[%+%-%*/%%<>%(%),]', i))
      local t = num or name or op
      if not t then error('screen: cannot read ' .. src, 0) end
      out[#out + 1] = num and tonumber(num) or t
      i = i + #t
    end
  end
  return out
end
local function num(v) return type(v) == 'number' and v or (v and 1 or 0) end
local function compile(src)
  local toks, p = lex(src), 1
  local function peek() return toks[p] end
  local function take(t) if toks[p] == t then p = p + 1 return true end end
  local expr
  local function atom()
    local t = toks[p]
    p = p + 1
    if type(t) == 'number' then return function() return t end end
    if t == '(' then local e = expr() if not take(')') then error('screen: cannot read ' .. src, 0) end return e end
    if t == 'true' or t == 'false' then local v = t == 'true' return function() return v end end
    if FN[t] and take('(') then
      local args = {expr()}
      while take(',') do args[#args + 1] = expr() end
      if not take(')') then error('screen: cannot read ' .. src, 0) end
      local f = FN[t]
      return function(st)
        local v = {}
        for i, a in ipairs(args) do v[i] = num(a(st)) end
        return f(table.unpack(v))
      end
    end
    if type(t) ~= 'string' or not t:match('^[%a_][%w_]*$') or t == 'and' or t == 'or' or t == 'not' then
      error('screen: cannot read ' .. src, 0)
    end
    return function(st) local v = st[t] if v == nil then return 0 end return v end
  end
  local function unary()
    if take('-') then local a = unary() return function(st) return -num(a(st)) end end
    if take('not') then local a = unary() return function(st) return not a(st) end end
    return atom()
  end
  local ARITH = {
    ['*'] = function(a, b) return a * b end,
    ['/'] = function(a, b) return b == 0 and 0 or a / b end,
    ['%'] = function(a, b) return b == 0 and 0 or a % b end,
    ['+'] = function(a, b) return a + b end, ['-'] = function(a, b) return a - b end,
  }
  local function level(next_level, ops)
    return function()
      local a = next_level()
      while ops[peek()] do
        local f, b, l = ARITH[toks[p]], nil, a
        p = p + 1
        b = next_level()
        a = function(st) return f(num(l(st)), num(b(st))) end
      end
      return a
    end
  end
  local prod = level(unary, {['*'] = true, ['/'] = true, ['%'] = true})
  local sum = level(prod, {['+'] = true, ['-'] = true})
  local CMP = {
    ['=='] = function(a, b) return a == b end, ['!='] = function(a, b) return a ~= b end,
    ['<'] = function(a, b) return num(a) < num(b) end, ['<='] = function(a, b) return num(a) <= num(b) end,
    ['>'] = function(a, b) return num(a) > num(b) end, ['>='] = function(a, b) return num(a) >= num(b) end,
  }
  local function cmp()
    local a = sum()
    local f = CMP[peek()]
    if not f then return a end
    p = p + 1
    local b = sum()
    return function(st) return f(a(st), b(st)) end
  end
  local function both(next_level, word, join)
    return function()
      local a = next_level()
      while take(word) do local l, b = a, next_level() a = function(st) return join(l(st), b(st)) end end
      return a
    end
  end
  local conj = both(cmp, 'and', function(a, b) return a and b end)
  expr = both(conj, 'or', function(a, b) return a or b end)
  local e = expr()
  if p <= #toks then error('screen: cannot read ' .. src, 0) end
  return e
end
local compiled = {}
-- The value of an expression (a number stays itself) in state st.
function S.eval(src, st)
  if type(src) ~= 'string' then return src end
  local e = compiled[src]
  if not e then e = compile(src) compiled[src] = e end
  return e(st)
end
-- A value as text: whole numbers without a point, others to two places.
function S.text(v)
  if type(v) == 'boolean' then return v and 'yes' or 'no' end
  if type(v) ~= 'number' then return tostring(v) end
  if v == math.floor(v) and math.abs(v) < 1e15 then return ('%d'):format(v) end
  return (('%.2f'):format(v):gsub('0+$', ''):gsub('%.$', ''))
end
-- text with each {expression} replaced by its value; st nil: text as it is (a screen has no state).
function S.fmt(text, st)
  if not st or not text:find('{', 1, true) then return text end
  return (text:gsub('{(.-)}', function(src) return S.text(S.eval(src, st)) end))
end

-- ------------------------------------------------------------------ pages and pictures
local MAKE = {circle = ui.circle, rect = ui.rect, line = ui.line, arc = ui.arc, poly = ui.poly, path = ui.path,
              label = ui.label}
local FIELDS = {'x', 'y', 'r', 'w', 'h', 'x1', 'y1', 'x2', 'y2', 'from', 'to', 'width', 'radius', 'points', 'text',
                'size', 'align', 'color', 'fill'}
-- A picture: its shapes on the whole round screen (360 x 360) over bg.
function S.picture(def, bg)
  local out = {w = 360, h = 360, ui.circle{x = 180, y = 180, r = 180, color = def.bg or bg or ui.colors.bg, fill = true}}
  for _, s in ipairs(def.picture) do
    local t = {}
    for _, k in ipairs(FIELDS) do t[k] = s[k] end
    out[#out + 1] = MAKE[s.type](t)
  end
  return ui.group(out)
end

-- The page of def's rows in state st (nil for a screen), and what each tap there does: {id = {row, i}}.
-- countdown(r): the shell's ring for a countdown row (a screen's only).
function S.page(def, st, countdown)
  local out, taps = {}, {}
  if def.title and def.title ~= '' then out[1] = ui.title(S.fmt(def.title, st), {color = def.color or ui.colors.accent}) end
  for n, r in ipairs(def.rows or {}) do
    if r['if'] == nil or (st and S.eval(r['if'], st)) then
      local k = r.k
      if k == 'text' or k == 'note' then out[#out + 1] = ui[k](S.fmt(r.text, st), {lines = r.lines, color = r.color})
      elseif k == 'big' then out[#out + 1] = ui.big(S.fmt(r.text, st), {color = r.color})
      elseif k == 'stat' then out[#out + 1] = ui.stat(S.fmt(r.label, st), S.fmt(r.value, st))
      elseif k == 'list' then for _, item in ipairs(r.items) do out[#out + 1] = ui.text('• ' .. S.fmt(item, st), {lines = 1}) end
      elseif k == 'ring' then
        out[#out + 1] = ui.ring(math.max(0, math.min(1, num(S.eval(r.fraction, st or {})))), S.fmt(r.text or '', st),
          {color = r.color})
      elseif k == 'bar' then out[#out + 1] = ui.bar(math.max(0, math.min(1, num(S.eval(r.fraction, st or {})))), {color = r.color})
      elseif k == 'chart' then out[#out + 1] = ui.chart{values = r.values, labels = r.labels, kind = r.kind}
      elseif k == 'dots' then out[#out + 1] = ui.dots(r.marks)
      elseif k == 'countdown' then out[#out + 1] = countdown(r)
      elseif k == 'buttons' then
        local items = {}
        for i, b in ipairs(r.items) do
          local id = 'b' .. n .. '.' .. i
          taps[id] = {r, i}
          items[i] = {id, S.fmt(b.label, st), main = b.main or nil}
        end
        out[#out + 1] = ui.buttons(items)
      elseif k == 'checks' then
        local items, done = {}, st and st[r.key] or {}
        for i, label in ipairs(r.items) do
          local id = 'c' .. n .. '.' .. i
          taps[id] = {r, i}
          items[i] = {id, label, done = done[label] or nil}
        end
        out[#out + 1] = ui.checks(items)
      elseif k == 'choices' then
        local items, chosen = {}, nil
        for i, label in ipairs(r.items) do
          local id = 'h' .. n .. '.' .. i
          taps[id] = {r, i}
          items[i] = {id, label}
          if st and st[r.set] == r.values[i] then chosen = id end
        end
        out[#out + 1] = ui.choices(items, chosen)
      end
    end
  end
  return ui.page(out), taps
end

-- ------------------------------------------------------------------ data apps: state and taps
-- State: the app's names (numbers and true/false) and, per checklist key, the set of items done. All of
-- it lives in the app's store ("." keys are the runner's own), so Jarvis reads it (app_data) and a new
-- version of the app keeps it.
local function decode(v, initial)
  if v == 'true' then return true elseif v == 'false' then return false end
  return tonumber(v) or initial
end
local function derive(def, st)
  for _, r in ipairs(def.rows or {}) do
    if r.k == 'checks' then
      local n = 0
      for _, label in ipairs(r.items) do if st[r.key][label] then n = n + 1 end end
      st[r.key .. '_done'], st[r.key .. '_total'] = n, #r.items
    end
  end
end
local function checklists(def)
  local out = {}
  for _, r in ipairs(def.rows or {}) do if r.k == 'checks' then out[r.key] = r end end
  return out
end
-- since: this version of the app (version) and the names it starts afresh (fresh: their first value
-- changed in it), once: a change "make the goal 10" means 10, whatever was saved.
function S.load(def, since)
  local st = {}
  if since and since.version and store.get('.v') ~= since.version then
    for _, name in ipairs(since.fresh or {}) do store.set(name, tostring(def.state[name])) end
    store.set('.v', since.version)
  end
  for name, initial in pairs(def.state or {}) do st[name] = decode(store.get(name), initial) end
  for key in pairs(checklists(def)) do
    local done = {}
    for label in (store.get(key) or ''):gmatch('[^\n]+') do done[label] = true end
    st[key] = done
  end
  derive(def, st)
  return st
end
local function save(def, st, name)
  local lists = checklists(def)
  if lists[name] then
    local done = {}
    for _, label in ipairs(lists[name].items) do if st[name][label] then done[#done + 1] = label end end
    store.set(name, table.concat(done, '\n'))
  else store.set(name, tostring(st[name])) end
end
-- Back to how the app starts: a name to its first value, a checklist to nothing done.
local function reset(def, st, name)
  if checklists(def)[name] then st[name] = {} else st[name] = def.state[name] end
  save(def, st, name)
end
-- The ops of a button: add (by, min, max), set (to), toggle, reset, sound. Returns the sound to play.
-- changed: what moved since the day was last asked (a new day keeps those changes).
function S.run(def, st, ops, changed)
  local sound
  for _, op in ipairs(ops) do
    if op.add then
      local v = num(st[op.add]) + num(S.eval(op.by or 1, st))
      if op.min then v = math.max(op.min, v) end
      if op.max then v = math.min(op.max, v) end
      if changed[op.add] ~= true then changed[op.add] = (changed[op.add] or 0) + v - num(st[op.add]) end
      st[op.add] = v
      save(def, st, op.add)
    elseif op.set then
      st[op.set] = S.eval(op.to, st)
      changed[op.set] = true
      save(def, st, op.set)
    elseif op.toggle then
      st[op.toggle] = not st[op.toggle]
      changed[op.toggle] = true
      save(def, st, op.toggle)
    elseif op.reset then
      for _, name in ipairs(op.reset) do reset(def, st, name) changed[name] = nil end
    elseif op.sound then sound = op.sound end
  end
  derive(def, st)
  return sound
end
-- A new day: each daily name back to its start, plus what changed since the day was asked.
function S.new_day(def, st, changed)
  for _, name in ipairs(def.daily or {}) do
    local moved = changed[name]
    if moved == true then save(def, st, name)               -- set since: it stays as set
    elseif checklists(def)[name] then reset(def, st, name)
    else                                                     -- (never below where it starts, or 0)
      local start = def.state[name]
      st[name] = math.max(math.min(start, 0), start + (moved or 0))
      save(def, st, name)
    end
  end
  derive(def, st)
end

-- A data app: ui.app over def (screens.py's), its state kept in the store; since: S.load's.
function S.app(def, since)
  local changed, taps = {}, {}
  local function ask_day(fx) if def.daily then fx.clock('day') end end      -- (changed: since the last answer)
  ui.app{
    full = def.picture ~= nil,
    init = function() return S.load(def, since) end,
    view = function(st)
      if def.picture then return S.picture(def) end
      local tree
      tree, taps = S.page(def, st)
      return tree
    end,
    update = function(st, e, fx)
      if e.type == 'start' then ask_day(fx) return end
      if e.type == 'day' then
        if not e.ok then return end
        local today = ('%04d-%02d-%02d'):format(e.value.year, e.value.month, e.value.day)
        if store.get('.day') ~= today then
          if store.get('.day') then S.new_day(def, st, changed) end
          store.set('.day', today)
        end
        changed = {}
        return
      end
      local t = e.tap and taps[e.tap]
      if not t then return end
      local r, i = t[1], t[2]
      local sound
      if r.k == 'buttons' then sound = S.run(def, st, r.items[i]['do'] or {}, changed)
      elseif r.k == 'checks' then
        local label = r.items[i]
        st[r.key][label] = not st[r.key][label] or nil
        changed[r.key] = true
        save(def, st, r.key)
        derive(def, st)
        sound = 'tick'
      elseif r.k == 'choices' then
        st[r.set] = r.values[i]
        changed[r.set] = true
        save(def, st, r.set)
        derive(def, st)
      end
      if sound then fx.sound(sound) end
      ask_day(fx)
    end,
  }
end

return S
