-- ui: cards, countdowns, counters, lists and progress bars, as shape lists for draw()
local C=use 'display'
local ui = {}

-- "m:ss" (or "h:mm:ss") for ms
function ui.clock(ms)
  local s = math.max(0, (ms + 999) // 1000)
  if s >= 3600 then return string.format('%d:%02d:%02d', s // 3600, s // 60 % 60, s % 60) end
  return string.format('%d:%02d', s // 60, s % 60)
end

local function frame(color)
  return {{'fill', C.bg}, {'circle', 120, 120, 117, color or C.accent, false}}
end

local function title(s, text, color, y)
  if text and text ~= '' then s[#s + 1] = {'text', 120, y or 40, text, color or C.accent, 16, 'center'} end
end

-- {title, text, color}
function ui.card(t)
  local s = frame(t.color)
  title(s, t.title, t.color)
  local y = t.title and t.title ~= '' and 76 or 60
  for _, line in ipairs(ui.wrap(t.text, 24)) do          -- (24: 12 Chinese characters or 24 letters a line)
    if y > 186 then break end
    s[#s + 1] = {'text', 120, y, line, C.ink, 16, 'center'}
    y = y + 22
  end
  return s
end

-- {title, left (ms), total (ms), color}: the time left in large digits inside a ring
function ui.countdown(t)
  local color = t.color or C.warn
  local s = {{'fill', C.bg}, {'arc', 120, 120, 112, 0, 360, C.edge, 6}}
  local frac = t.total and t.total > 0 and math.max(0, math.min(1, t.left / t.total)) or 0
  if frac > 0 then s[#s + 1] = {'arc', 120, 120, 112, 270, 270 + math.floor(360 * frac + 0.5), color, 10} end
  s[#s + 1] = {'text', 120, 98, t.left > 0 and ui.clock(t.left) or (t.done or '0:00'), color, 32, 'center'}
  title(s, t.title, C.ink, 150)
  return s
end

-- {title, value, color}
function ui.counter(t)
  local s = frame(t.color)
  title(s, t.title, t.color, 60)
  s[#s + 1] = {'text', 120, 100, tostring(t.value or 0), C.ink, 32, 'center'}
  return s
end

-- {title, items, color}: at most 6 lines
function ui.list(t)
  local s = frame(t.color)
  title(s, t.title, t.color)
  for i, item in ipairs(t.items or {}) do
    if i > 6 then break end
    s[#s + 1] = {'circle', 46, 78 + (i - 1) * 24, 3, t.color or C.accent, true}
    s[#s + 1] = {'text', 56, 69 + (i - 1) * 24, ui.wrap(item, 20)[1] or '', C.ink, 16}
  end
  return s
end

-- {title, value, max, color}: a bar and "value / max"
function ui.progress(t)
  local s = frame(t.color)
  local max = t.max and t.max > 0 and t.max or 100
  local v = math.max(0, math.min(max, t.value or 0))
  title(s, t.title, t.color, 70)
  s[#s + 1] = {'rect', 40, 112, 160, 16, C.edge, false}
  if v > 0 then s[#s + 1] = {'rect', 42, 114, math.max(1, math.floor(156 * v / max)), 12, t.color or C.accent, true} end
  s[#s + 1] = {'text', 120, 140, string.format('%s / %s', v, max), C.ink, 16, 'center'}
  return s
end

-- text in lines at most n wide (a letter is 1, a Chinese character 2), broken at spaces where it can
function ui.wrap(text, n)
  local out, line, w, space = {}, '', 0, nil
  for _, c in utf8.codes(tostring(text or '')) do
    local ch, cw = utf8.char(c), c < 128 and 1 or 2
    if w + cw > n and line ~= '' then
      if space and c ~= 32 then                     -- carry the last word over
        out[#out + 1], line = line:sub(1, space - 1), line:sub(space + 1)
        w = 0
        for _, k in utf8.codes(line) do w = w + (k < 128 and 1 or 2) end
      else
        out[#out + 1], line, w = line, '', 0
      end
      space = nil
    end
    if not (c == 32 and line == '') then
      if c == 32 then space = #line + 1 end
      line, w = line .. ch, w + cw
    end
  end
  if line ~= '' then out[#out + 1] = line end
  return out
end

-- one line of text for a widget, when the screen is not free (the program holds it)
function ui.line(t)
  if t.kind == 'ask' then return t.question .. ' ' .. table.concat(t.options or {}, ' / ') end
  if t.kind == 'countdown' then return (t.title and t.title .. ' ' or '') .. ui.clock(t.left or 0) end
  if t.kind == 'counter' then return (t.title and t.title .. ': ' or '') .. tostring(t.value or 0) end
  if t.kind == 'progress' then return (t.title and t.title .. ' ' or '') .. tostring(t.value or 0) .. '/' .. tostring(t.max or 100) end
  return t.title or t.text or ''
end

return ui
