-- screen: a screen or a data app as Jarvis describes it, data in ui.lua's words, never code
-- (server/jarvis/scripts/screens/ checks every field first). A page of rows or a picture of shapes;
-- a data app adds state, {expressions} in its texts, and taps that change its state. The shell shows
-- Jarvis's screens with it (widgets.lua) and every data app carries a copy of it (Jarvis writes it into
-- the app), so a screen kept as an app looks the same, and an app is changed by changing its data.
local ui = use 'ui'
local S = {}
S.LIST_MOST = 30                       -- items an open list holds (each up to 28 letters: within the store)
-- A checklist's items: its own, or an open list's as the wearer added them (st['.lists'], kept in the
-- store as "+milk" done and "-eggs" to do, a line each).
function S.items(r, st)
  if r.open and st and st['.lists'] then return st['.lists'][r.key] end
  return r.items
end
-- A log: entries the wearer adds (a button's or Jarvis's {log: key, text}), each stamped with its day and
-- time, kept in the store a line each: "YYYY-MM-DD HH:MM text", oldest first, at most LOG_MOST of them
-- in LOG_BYTES ("? text": one made before the badge knew the time).
S.LOG_MOST, S.LOG_BYTES = 40, 1000

-- ------------------------------------------------------------------ expressions
-- Numbers and true/false: + - * / %, comparisons (== != < <= > >=), and or not, ( ), and min, max,
-- floor, round, abs, and clock (seconds as m:ss, text). A name is the app's state. Compiled once per text.
local FN = {
  min = math.min, max = math.max, floor = math.floor, abs = math.abs,
  round = function(x) return math.floor(x + 0.5) end,
  -- seconds as a clock: "m:ss", or "h:mm:ss" from an hour
  clock = function(x)
    local s = math.max(0, math.ceil(x))
    if s >= 3600 then return ('%d:%02d:%02d'):format(s // 3600, s // 60 % 60, s % 60) end
    return ('%d:%02d'):format(s // 60, s % 60)
  end,
  -- minutes as how long ago: "5 min", "3 h", "2 d"; "-" for none (a log's key_last of -1)
  ago = function(m)
    m = math.floor(m)
    if m < 0 then return '-' end
    if m < 60 then return ('%d min'):format(m) end
    if m < 1440 then return ('%d h'):format(m // 60) end
    return ('%d d'):format(m // 1440)
  end,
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
local function num(v) return type(v) == 'number' and v or (v == true and 1 or 0) end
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
      elseif k == 'chart' and r.history then              -- (the days kept, today last)
        local values, labels = {}, {}
        for _, d in ipairs(st['.h']) do values[#values + 1] = num(d.v[r.history]) labels[#labels + 1] = d.day:sub(9) end
        values[#values + 1], labels[#labels + 1] = num(st[r.history]), (store.get('.day') or ''):sub(9)
        out[#out + 1] = ui.chart{values = values, labels = labels, kind = r.kind}
      elseif k == 'chart' then out[#out + 1] = ui.chart{values = r.values, labels = r.labels, kind = r.kind}
      elseif k == 'dots' and r.when then                  -- (each day kept, and today: does it hold?)
        local marks = {}
        for _, d in ipairs(st['.h']) do
          local day = setmetatable({}, {__index = function(_, name) local v = d.v[name] if v == nil then v = st[name] end return v end})
          local v = S.eval(r.when, day)
          marks[#marks + 1] = v ~= false and v ~= nil
        end
        local v = S.eval(r.when, st)
        marks[#marks + 1] = v ~= false and v ~= nil
        out[#out + 1] = ui.dots(marks)
      elseif k == 'dots' then out[#out + 1] = ui.dots(r.marks)
      elseif k == 'log' then                               -- (the newest first; today's by their time)
        local list, today, n = st['.logs'][r.key], store.get('.day'), 0
        for i = #list, 1, -1 do
          local en = list[i]
          local is_today = en.day == today or en.ms ~= nil
          if n < r.show and (is_today or not r.today) then
            n = n + 1
            local when = not en.day and '--:--' or is_today and en.hm or en.day:sub(6) .. ' ' .. en.hm
            out[#out + 1] = ui.text(when .. '  ' .. en.text, {lines = 1, color = r.color})
          end
        end
      elseif k == 'countdown' then out[#out + 1] = countdown(r)
      elseif k == 'buttons' then
        local items = {}
        for i, b in ipairs(r.items) do
          local id = 'b' .. n .. '.' .. i
          taps[id] = {r, i}
          local off = b.disabled ~= nil and st and S.eval(b.disabled, st)
          if off then taps[id] = nil end
          items[i] = {id, S.fmt(b.label, st), main = b.main or nil, disabled = (off and off ~= 0) or nil}
        end
        out[#out + 1] = ui.buttons(items)
      elseif k == 'checks' then
        local items, done = {}, st and st[r.key] or {}
        for i, label in ipairs(S.items(r, st)) do
          local id = 'c' .. n .. '.' .. i
          taps[id] = {r, i}
          items[i] = {id, label, done = done[label] or nil}
        end
        out[#out + 1] = ui.checks(items)
      elseif k == 'cards' then                             -- (a deck the model wrote: nothing once all known)
        local d = st and st[r.key]
        if d and d.at <= #d.order then
          local card = r.items[d.order[d.at]]
          out[#out + 1] = ui.text(d.shown and card[2] or card[1], {size = 22, lines = 4})
          local function button(act, label, main)
            local id = 'k' .. n .. '.' .. act
            taps[id] = {r, act}
            return {id, label, main = main or nil}
          end
          out[#out + 1] = ui.buttons(d.shown and {button('again', r.again), button('known', r.known, true)}
                                     or {button('show', r.show, true)})
        end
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
-- Every row of a data app: its first page's, then its other pages' (def.pages: {name = {title, rows}}).
local function all_rows(def)
  local out = {}
  for _, r in ipairs(def.rows or {}) do out[#out + 1] = r end
  local names = {}
  for name in pairs(def.pages or {}) do names[#names + 1] = name end
  table.sort(names)
  for _, name in ipairs(names) do for _, r in ipairs(def.pages[name].rows) do out[#out + 1] = r end end
  return out
end
S.all_rows = all_rows
-- State: the app's names (numbers and true/false) and, per checklist key, the set of items done. All of
-- it lives in the app's store ("." keys are the runner's own), so Jarvis reads it (app_data) and a new
-- version of the app keeps it.
local function decode(v, initial)
  if v == 'true' then return true elseif v == 'false' then return false end
  return tonumber(v) or initial
end
-- Days since 1970-01-01 of "YYYY-MM-DD" (the civil calendar), for how long ago a log's entry was.
local function day_number(day)
  local y, m, d = day:match('^(%d+)%-(%d+)%-(%d+)$')
  y, m, d = tonumber(y), tonumber(m), tonumber(d)
  if m <= 2 then y = y - 1 end
  local era = (y >= 0 and y or y - 399) // 400
  local yoe = y - era * 400
  local doy = (153 * (m + (m > 2 and -3 or 9)) + 2) // 5 + d - 1
  return era * 146097 + yoe * 365 + yoe // 4 - yoe // 100 + doy - 719468
end
-- Whole minutes since a log's newest entry, by the clock last answered (st['.clock']); -1: none, or no clock.
local function minutes_since(list, c)
  local en = list[#list]
  if not en then return -1 end
  if en.ms then return math.max(0, (now() - en.ms) // 60000) end
  if not (en.day and c) then return -1 end
  local h, mi = en.hm:match('^(%d+):(%d+)$')
  local at = day_number(en.day) * 1440 + tonumber(h) * 60 + tonumber(mi)
  local nw = day_number(c.day) * 1440 + (c.secs + (now() - c.ms) // 1000) // 60
  return math.max(0, nw - at)
end
-- What expressions read beside the state: key_done, key_total for a checklist; key_at, key_total,
-- key_known, key_done for a deck of cards; name_running for a timer; key_today, key_total, key_last
-- (minutes since the newest) for a log.
local function derive(def, st)
  for _, r in ipairs(all_rows(def)) do
    if r.k == 'checks' then
      local n, items = 0, S.items(r, st)
      for _, label in ipairs(items) do if st[r.key][label] then n = n + 1 end end
      st[r.key .. '_done'], st[r.key .. '_total'] = n, #items
    elseif r.k == 'cards' then
      local d = st[r.key]
      st[r.key .. '_at'], st[r.key .. '_total'] = math.min(d.at, #d.order), #d.order
      st[r.key .. '_known'], st[r.key .. '_done'] = d.known, d.at > #d.order
    end
  end
  for name in pairs(def.timers or {}) do st[name .. '_running'] = st['.run'][name] or false end
  local today = store.get('.day')
  for key, list in pairs(st['.logs'] or {}) do
    local n = 0
    for _, en in ipairs(list) do if en.day == today or en.ms then n = n + 1 end end
    st[key .. '_today'], st[key .. '_total'] = n, #list
    if not (def.state and def.state[key .. '_last'] ~= nil) then   -- (an older app's own name wins)
      st[key .. '_last'] = minutes_since(list, st['.clock'])
    end
  end
  local last = st['.h'] and st['.h'][#st['.h']]
  for name in pairs(def.history or {}) do
    local v = last and last.v[name]
    if v == nil then v = def.state[name] end
    st[name .. '_yesterday'] = v
  end
end
-- The days kept (history: {name = days}): each a line "YYYY-MM-DD v1 v2 ..." in the store's .h, the
-- names in their sorted order, the oldest first, as many as the most days any name keeps.
local function kept_names(def)
  local names = {}
  for name in pairs(def.history or {}) do names[#names + 1] = name end
  table.sort(names)
  return names
end
local function days_of(def, text)
  local names, out = kept_names(def), {}
  for line in (text or ''):gmatch('[^\n]+') do
    local day, rest = line:match('^(%d%d%d%d%-%d%d%-%d%d) ?(.*)$')
    if day then
      local d, i = {day = day, v = {}}, 0
      for x in rest:gmatch('%S+') do i = i + 1 if names[i] then d.v[names[i]] = decode(x, nil) end end
      out[#out + 1] = d
    end
  end
  return out
end
-- The day that ended (`day`, as the store kept it) joins the days kept, before a new day resets them.
function S.record(def, st, day)
  if not def.history or not day then return end
  local names, keep, line = kept_names(def), 0, {day}
  for _, name in ipairs(names) do
    keep = math.max(keep, def.history[name])
    line[#line + 1] = tostring(st[name])
  end
  local days = st['.h']
  if days[#days] and days[#days].day == day then table.remove(days) end
  days[#days + 1] = days_of(def, table.concat(line, ' '))[1]
  while #days > keep do table.remove(days, 1) end
  local lines = {}
  for _, d in ipairs(days) do
    local l = {d.day}
    for _, name in ipairs(names) do l[#l + 1] = tostring(d.v[name]) end
    lines[#lines + 1] = table.concat(l, ' ')
  end
  store.set('.h', table.concat(lines, '\n'))
end
local function keyed(def, kind)
  local out = {}
  for _, r in ipairs(all_rows(def)) do if r.k == kind then out[r.key] = r end end
  return out
end
local function checklists(def) return keyed(def, 'checks') end
local function logs(def) return keyed(def, 'log') end
local function log_of(text)
  local out = {}
  for line in (text or ''):gmatch('[^\n]+') do
    local day, hm, rest = line:match('^(%d%d%d%d%-%d%d%-%d%d) (%d%d:%d%d) ?(.*)$')
    if day then out[#out + 1] = {day = day, hm = hm, text = rest}
    elseif line:sub(1, 1) == '?' then out[#out + 1] = {text = line:sub(3)} end
  end
  return out
end
-- In time order: those whose time is unknown first, those still waiting for the clock last.
local function in_order(list)
  local key = {}
  for i, en in ipairs(list) do
    key[en] = (en.ms and '2' or en.day and '1' .. en.day .. en.hm or '0') .. ('%04d'):format(i)
  end
  table.sort(list, function(a, b) return key[a] < key[b] end)
end
local function save_log(key, list)
  while #list > S.LOG_MOST do table.remove(list, 1) end
  local lines, size = {}, -1
  for i, en in ipairs(list) do
    lines[i] = (en.day and en.day .. ' ' .. en.hm or '?') .. (en.text ~= '' and ' ' .. en.text or '')
    size = size + #lines[i] + 1
  end
  while size > S.LOG_BYTES do size = size - #table.remove(lines, 1) - 1 table.remove(list, 1) end
  store.set(key, table.concat(lines, '\n'))
end
local function hm(secs) return ('%02d:%02d'):format(secs // 3600, secs // 60 % 60) end
-- A new entry, stamped by the clock last answered (st['.clock']: its day, the seconds into it, and when),
-- else stamped when the clock answers; at: "HH:MM" today, as the wearer said it.
local function log_add(st, list, text, at)
  local c, ms, en = st['.clock'], now(), {text = text}
  local secs = c and c.secs + (ms - c.ms) // 1000
  if c and secs < 86400 then en.day, en.hm = c.day, at or hm(secs)
  else en.ms, en.at = ms, at end
  list[#list + 1] = en
  in_order(list)
end
-- The clock answered (day, secs into it, at ms): entries waiting for it are stamped.
local function log_stamp(def, st, day, secs, ms)
  st['.clock'] = {day = day, secs = secs, ms = ms}
  for key, list in pairs(st['.logs']) do
    local any = false
    for _, en in ipairs(list) do
      if en.ms then
        en.day, en.hm = day, en.at or hm(math.max(0, secs - math.max(0, ms - en.ms) // 1000))
        en.ms, en.at, any = nil, nil, true
      end
    end
    if any then in_order(list) save_log(key, list) end
  end
end
-- A deck: its cards' order (shuffled when dealt again), where it is, how many known, the back shown.
local function deal(n, shuffle)
  local order = {}
  for i = 1, n do order[i] = i end
  if shuffle then for i = n, 2, -1 do local j = math.random(i) order[i], order[j] = order[j], order[i] end end
  return {order = order, at = 1, known = 0, shown = false}
end
local function deck_of(text, n)
  local at, known, shown, rest = (text or ''):match('^(%d+),(%d+),([01])|(.*)$')
  local d = {order = {}, at = tonumber(at) or 1, known = tonumber(known) or 0, shown = shown == '1'}
  local seen = {}
  for i in (rest or ''):gmatch('%d+') do
    i = tonumber(i)
    if i < 1 or i > n or seen[i] then return deal(n) end
    seen[i] = true
    d.order[#d.order + 1] = i
  end
  return #d.order == n and d or deal(n)                       -- (the cards changed: dealt afresh)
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
  st['.lists'] = {}
  for key, r in pairs(checklists(def)) do
    local done, raw = {}, store.get(key)
    if r.open then
      local list = {}
      if raw == nil then for i, label in ipairs(r.items) do list[i] = label end end
      for line in (raw or ''):gmatch('[^\n]+') do
        local mark, label = line:sub(1, 1), line:sub(2)
        if label ~= '' and (mark == '+' or mark == '-') and #list < S.LIST_MOST then
          list[#list + 1] = label
          if mark == '+' then done[label] = true end
        end
      end
      st['.lists'][key] = list
    else
      for label in (raw or ''):gmatch('[^\n]+') do done[label] = true end
    end
    st[key] = done
  end
  for key, r in pairs(keyed(def, 'cards')) do st[key] = deck_of(store.get(key), #r.items) end
  st['.logs'] = {}
  for key in pairs(logs(def)) do st['.logs'][key] = log_of(store.get(key)) end
  st['.run'] = {}                                             -- (a timer waits while its app is closed)
  st['.h'] = days_of(def, store.get('.h'))
  derive(def, st)
  return st
end
local function save(def, st, name)
  local lists = checklists(def)
  if lists[name] and lists[name].open then
    local lines = {}
    for _, label in ipairs(S.items(lists[name], st)) do lines[#lines + 1] = (st[name][label] and '+' or '-') .. label end
    store.set(name, table.concat(lines, '\n'))
  elseif lists[name] then
    local done = {}
    for _, label in ipairs(lists[name].items) do if st[name][label] then done[#done + 1] = label end end
    store.set(name, table.concat(done, '\n'))
  elseif logs(def)[name] then save_log(name, st['.logs'][name])
  elseif keyed(def, 'cards')[name] then
    local d = st[name]
    store.set(name, ('%d,%d,%s|%s'):format(d.at, d.known, d.shown and '1' or '0', table.concat(d.order, ',')))
  else store.set(name, tostring(st[name])) end
end
-- Back to how the app starts: a name to its first value (a timer stopped), a checklist to nothing done,
-- a deck dealt again, a log emptied.
local function reset(def, st, name)
  local deck = keyed(def, 'cards')[name]
  if checklists(def)[name] then st[name] = {}
  elseif logs(def)[name] then st['.logs'][name] = {}
  elseif deck then st[name] = deal(#deck.items, true)
  else
    st[name] = def.state[name]
    if st['.run'] then st['.run'][name] = nil end
  end
  save(def, st, name)
end
-- The ops of a button: add (by, min, max), set (to), toggle, reset, start and pause (a timer), log
-- (text) and unlog, sound, go (a page of the app; back: its first; st['.page'], never kept).
-- Returns the sound to play.
-- changed: what moved since the day was last asked (a new day keeps those changes).
function S.run(def, st, ops, changed)
  local sound, refused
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
    elseif op.start then
      local t = def.timers and def.timers[op.start]
      if num(st[op.start]) > 0 or (t and t.up) then st['.run'][op.start] = true end   -- (a stopwatch starts at 0)
    elseif op.pause then
      st['.run'][op.pause] = nil
      save(def, st, op.pause)
    elseif op.check then                                     -- (Jarvis, for the wearer's words: an item done)
      local list = checklists(def)[op.check]
      if list and type(st[op.check]) == 'table' then
        for _, label in ipairs(S.items(list, st)) do
          if label == op.item then st[op.check][label] = op.to ~= false or nil end
        end
        changed[op.check] = true
        save(def, st, op.check)
      end
    elseif op.add_item or op.remove_item or op.clear_done then   -- (an open list: the wearer's own items)
      local key = op.add_item or op.remove_item or op.clear_done
      local r, list = checklists(def)[key], st['.lists'][key]
      if r and list then
        if op.add_item then
          local have = false
          for _, label in ipairs(list) do have = have or label == op.item end
          if not have and #list >= S.LIST_MOST then              -- (full: what is done makes room)
            for i, label in ipairs(list) do
              if st[key][label] then table.remove(list, i) st[key][label] = nil break end
            end
          end
          if not have and #list < S.LIST_MOST then list[#list + 1] = op.item
          elseif not have then refused = ('the list is full (%d items)'):format(S.LIST_MOST) end
        else
          for i = #list, 1, -1 do
            local label = list[i]
            if (op.remove_item and label == op.item) or (op.clear_done and st[key][label]) then
              table.remove(list, i)
              st[key][label] = nil
            end
          end
        end
        changed[key] = true
        save(def, st, key)
      elseif r and op.clear_done then reset(def, st, key) end    -- (a list of its own items: all undone)
    elseif op.log then                                       -- (an entry, stamped with the time)
      local list = st['.logs'][op.log]
      if list then log_add(st, list, op.text and S.fmt(op.text, st) or '', op.at) save(def, st, op.log) end
    elseif op.unlog then                                     -- (the newest entry, or the newest of that text)
      local list = st['.logs'][op.unlog]
      if list then
        for i = #list, 1, -1 do
          if op.text == nil or list[i].text == op.text then table.remove(list, i) break end
        end
        save(def, st, op.unlog)
      end
    elseif op.sound then sound = op.sound
    elseif op.go then st['.page'] = op.go ~= 'back' and def.pages and def.pages[op.go] and op.go or nil end
  end
  derive(def, st)
  return sound, refused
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

-- A data app: ui.app over def (screens/apps.py's), its state kept in the store; since: S.load's.
function S.app(def, since)
  local changed, taps, last = {}, {}, nil
  local has_log = next(logs(def)) ~= nil
  -- Does the app show how long ago (a log's key_last)? Only then does time move what it shows.
  local function reads_last(v)
    if type(v) == 'string' then return v:find('_last', 1, true) ~= nil end
    if type(v) == 'table' then for _, x in pairs(v) do if reads_last(x) then return true end end end
    return false
  end
  local shows_since = has_log and (reads_last(def.rows) or reads_last(def.pages) or reads_last(def.title))
  local function ask_day(fx) if def.daily or def.history or has_log then fx.clock('day') end end   -- (changed: since the last answer)
  -- Running timers count down; one that reaches 0 stops, is kept, and does its then. One that counts up
  -- (up: a stopwatch) counts on until paused.
  local function count(st, at, fx)
    local dt = last and (at - last) / 1000 or 0
    last = at
    for name, t in pairs(def.timers or {}) do
      if st['.run'][name] and t.up then
        st[name] = num(st[name]) + dt
      elseif st['.run'][name] then
        st[name] = math.max(0, num(st[name]) - dt)
        if st[name] == 0 then
          st['.run'][name] = nil
          save(def, st, name)
          local sound = S.run(def, st, t['then'] or {}, changed)
          if sound then fx.sound(sound) end
        end
      end
    end
    derive(def, st)
  end
  -- What the app shows now, for Jarvis after it changed something: its names and what they make.
  local function shown(st)
    local out = {}
    for k, v in pairs(st) do
      if k:sub(1, 1) ~= '.' and (type(v) == 'number' or type(v) == 'boolean') then out[k] = v end
    end
    return out
  end
  ui.app{
    full = def.picture ~= nil,
    commands = not def.picture and {change = 'Jarvis does what the wearer said, as their taps would (badge_app do)'} or nil,
    init = function() return S.load(def, since) end,
    view = function(st)
      if def.picture then return S.picture(def) end
      local tree
      tree, taps = S.page(st['.page'] and def.pages[st['.page']] or def, st)
      return tree
    end,
    tick = function(st)
      if next(st['.run']) then return 250 end
      last = nil
      if shows_since then return 60000 end             -- (how long ago an entry was moves on: key_last)
    end,
    update = function(st, e, fx)
      if e.type == 'start' then ask_day(fx) return end
      if e.type == 'tick' then count(st, e.now, fx) return end
      if e.type == 'command' then                    -- (Jarvis's actions, checked against this app)
        if e.name ~= 'change' or type(e.args) ~= 'table' or #e.args == 0 then return {error = 'no actions'} end
        local sound, refused = S.run(def, st, e.args, changed)
        if sound then fx.sound(sound) end
        ask_day(fx)
        if refused then return {error = refused} end
        local out = shown(st)
        for key, list in pairs(st['.lists']) do                  -- (an open list: what is on it now)
          local lines = {}
          for _, label in ipairs(list) do lines[#lines + 1] = (st[key][label] and '+' or '-') .. label end
          out[key] = table.concat(lines, '\n')
        end
        for key, list in pairs(st['.logs']) do                   -- (a log: its newest entries)
          local lines = {}
          for i = math.max(1, #list - 9), #list do
            local en = list[i]
            lines[#lines + 1] = (en.day and en.day .. ' ' .. en.hm or 'now') .. ' ' .. en.text
          end
          out[key] = table.concat(lines, '\n')
        end
        return out
      end
      if e.type == 'day' then
        if not e.ok then return end
        local today = ('%04d-%02d-%02d'):format(e.value.year, e.value.month, e.value.day)
        if store.get('.day') ~= today then
          if store.get('.day') then
            S.record(def, st, store.get('.day'))
            S.new_day(def, st, changed)
          end
          store.set('.day', today)
        end
        if has_log then
          local v = e.value
          log_stamp(def, st, today, (v.hour or 0) * 3600 + (v.min or 0) * 60 + (v.sec or 0), e.now or now())
          derive(def, st)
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
        local label = S.items(r, st)[i]
        if label == nil then return end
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
        if r['do'] then sound = S.run(def, st, r['do'], changed) end
      elseif r.k == 'cards' then
        local d = st[r.key]
        if i == 'show' then d.shown = true
        elseif i == 'known' then d.at, d.known, d.shown, sound = d.at + 1, d.known + 1, false, 'ok'
        elseif i == 'again' then table.insert(d.order, table.remove(d.order, d.at)) d.shown = false end
        save(def, st, r.key)
        derive(def, st)
      end
      if sound then fx.sound(sound) end
      ask_day(fx)
    end,
  }
end

return S
