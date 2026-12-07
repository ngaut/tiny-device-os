-- ui: cards, countdowns, counters, lists and progress bars, as shape lists for draw()
local C=use 'display'
local ui = {}

-- "m:ss" (or "h:mm:ss") for ms
function ui.clock(ms)
  local s = math.max(0, (ms + 999) // 1000)
  if s >= 3600 then return string.format('%d:%02d:%02d', s // 3600, s // 60 % 60, s % 60) end
  return string.format('%d:%02d', s // 60, s % 60)
end

local function frame()
  return {{'fill',C.bg}}
end

local function label(s,y,text,color,size,width)
  s[#s+1]={'text',120,y,C.fit(text,size,width),color,size,'center'}
end

-- A strong single readout, with room for extra digits before truncation.
local function value(s,cy,text,color,width,size)
  local fitted,px=C.readout(text,size,width)
  s[#s+1]={'text',120,cy-px//2,fitted,color,px,'center'}
end

-- Center short messages. Longer cards use the whole square, with an
-- ellipsis on the last visible line if there is more text.
function ui.card(t)
  local s=frame()
  local titled=t.title and t.title~=''
  local lines=C.lines(t.text,18,220,titled and 7 or 8)
  local y=(240-#lines*24-(titled and 34 or 0))//2
  if titled then
    label(s,y,t.title,t.color or C.accent,22,222)
    y=y+34
  end
  for _,line in ipairs(lines) do
    s[#s+1]={'text',120,y,line,C.ink,18,'center'}
    y=y+24
  end
  return s
end

-- Keep the time and title within the inner edge of the timer ring.
function ui.countdown(t)
  local color=t.color or C.accent
  local left=t.left or 0
  local s={{'fill',C.bg},{'arc',120,120,112,0,360,C.surface,8}}
  local frac=t.total and t.total>0 and math.max(0,math.min(1,left/t.total)) or 0
  if frac>0 then
    s[#s+1]={'arc',120,120,112,270,270+math.max(1,math.floor(360*frac+.5)),color,8}
  end
  local titled=t.title and t.title~=''
  if titled then label(s,76,t.title,C.dim,18,178) end
  value(s,titled and 136 or 120,left>0 and ui.clock(left) or (t.done or '0:00'),
        left>0 and C.ink or color,184,40)
  return s
end

function ui.counter(t)
  local s=frame()
  local titled=t.title and t.title~=''
  if titled then label(s,66,t.title,t.color or C.accent,20,220) end
  value(s,titled and 135 or 120,t.value or 0,titled and C.ink or t.color or C.ink,220,54)
  return s
end

-- Keep a common left edge and enough room to indicate omitted items.
function ui.list(t)
  local s,items=frame(),t.items or {}
  local color=t.color or C.accent
  local n=math.min(#items,6)
  local titled=t.title and t.title~=''
  local y=(240-(titled and 33 or 0)-n*26-(#items>n and 23 or 0))//2
  if titled then
    s[#s+1]={'text',10,y,C.fit(t.title,20,220),color,20}
    y=y+33
  end
  for i=1,n do
    s[#s+1]={'circle',16,y+9,3,color,true}
    s[#s+1]={'text',30,y,C.fit(items[i],18,200),C.ink,18}
    y=y+26
  end
  if #items>n then s[#s+1]={'text',30,y,'+'..(#items-n)..' more',C.dim,16} end
  return s
end

local function bar(s,y,width,color)
  s[#s+1]={'circle',24,y,4,color,true}
  if width>0 then
    s[#s+1]={'rect',24,y-4,width,9,color,true}
    s[#s+1]={'circle',24+width,y,4,color,true}
  end
end
function ui.progress(t)
  local s=frame()
  local max=t.max and t.max>0 and t.max or 100
  local v=math.max(0,math.min(max,t.value or 0))
  local titled=t.title and t.title~=''
  if titled then label(s,55,t.title,C.dim,20,220) end
  value(s,titled and 115 or 99,string.format('%s / %s',v,max),C.ink,220,32)
  local y=titled and 169 or 153
  bar(s,y,192,C.surface)
  if v>0 then bar(s,y,math.floor(192*(v/max)),t.color or C.accent) end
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
