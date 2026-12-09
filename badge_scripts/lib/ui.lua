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

-- A screen as rows, top to bottom (d.stack). The library measures every row, shares out the
-- space, centres what is left and keeps each row inside the round glass: the app names what the
-- screen shows and never adds up pixels, the arithmetic generated apps most often got wrong.
-- Rows (a nil or false row is skipped, so `cond and {...}` works):
--   {'title',text,color=}                      size 20
--   {'text',text,color=,size=,lines=}          wrapped, size 18, up to 3 lines
--   {'note',text,color=}                       size 16, dim, up to 2 lines
--   {'big',value,color=,size=}                 a large value (56 px, smaller when it is wide)
--   {'stat',label,value,color=}                a label on the left, its value on the right
--   {'actions',{{id,label,bg=,color=},...},size=}  one row of buttons; the first is the main one
--   {'choices',items,cols=,page=,size=}        d.choices in the space left over (short ones two a row)
--   {'ring',fraction,text,note=,color=,size=}  a progress ring, its value inside, in the space left over
--   {'box',h=,id=,draw=function(x,y,w,h) end}  the app's own drawing (no h: the space left over)
--   {'gap',px}
-- Returns the choices' page count (1 without choices) and the y below the last row.
local KINDS='title, text, note, big, stat, actions, choices, ring, box or gap'
local KIND={title=1,text=1,note=1,big=1,stat=1,actions=1,choices=1,ring=1,box=1,gap=1}
local RIM=152            -- the breathing rim covers the glass from r=150 out
local function half(y0,y1)
  local dy=math.max(math.abs(y0-120),math.abs(y1-120))
  if dy>=RIM then return 0 end
  return math.min(108,math.floor(math.sqrt(RIM*RIM-dy*dy)))
end
local function item(it,i)
  if type(it)~='table' then return i,it end
  local id,label=it.id,it.label
  if id==nil then id=it[1] end
  if label==nil then label=it[2] end
  return id==nil and i or id,label
end

local function measure(r,shrink)
  local k,m=r[1],{}
  if k=='title' then m.px=r.size or 20 m.h=m.px+2
  elseif k=='text' or k=='note' then
    m.px=r.size or (k=='note' and 16 or 18)
    if shrink.text then m.px=math.min(m.px,16) end   -- smaller, never cut: a question must read whole
    m.lines=C.lines(r[2],m.px,196,r.lines or (k=='note' and 2 or 3))
    m.h=#m.lines>0 and #m.lines*(m.px+4)-4 or 0
  elseif k=='big' then m.px=math.max(28,(r.size or 56)-(shrink.big or 0)) m.h=m.px
  elseif k=='stat' then m.px=r.size or 18 m.h=m.px+4
  elseif k=='actions' then m.h=#(r[2] or {})>0 and 44 or 0
  elseif k=='gap' then m.h=math.max(0,tonumber(r[2]) or 8)
  elseif k=='choices' then
    local n,cols=#(r[2] or {}),math.max(1,math.min(4,r.cols or 1))
    -- Short answers that do not fit one column go two to a row (a quiz's 2x2 grid); words too wide
    -- for the columns asked for take fewer ("Temperature" in three) rather than lose letters.
    if (r.cols or 1)==1 and shrink.cols and n>1 then cols=2 end
    local widest=0
    for i,it in ipairs(r[2] or {}) do
      local _,label=item(it,i)
      widest=math.max(widest,gfx.text(0,-400,tostring(label),0,math.min(16,r.size or 16)))
    end
    while cols>1 and widest>(196-(cols-1)*6)//cols-10 do cols=cols-1 end
    m.cols=cols
    -- A keypad or board (three or more columns, all on one screen) never pages: hidden keys are lost.
    m.pad=cols>=3 and n<=cols*4
    local rows=(n+cols-1)//cols
    if n==0 then m.h=0
    else
      m.flex,m.nat=true,rows*48+(rows-1)*6
      local least=r.page and not m.pad and math.min(rows,cols>1 and 1 or 2) or rows
      m.min=least*40+(least-1)*6
      m.what=(m.pad and 'a %d-key pad %d' or 'choices %d rows %d'):format(m.pad and n or rows,m.min)
    end
  elseif k=='ring' then
    if r.size then m.h=r.size else m.flex,m.nat,m.min=true,140,84 end
  elseif k=='box' then
    if r.h then m.h=r.h else m.flex,m.nat,m.min=true,240,40 end
  end
  m.what=m.what or ('%s %d'):format(k,m.h or m.min)
  return m
end

function ui.stack(rows,top,bottom)
  assert(type(rows)=='table','d.stack{rows}: give a table of rows')
  top,bottom=top or 2,bottom or 238
  local n,list=0,{}
  for k in pairs(rows) do if math.type(k)=='integer' and k>n then n=k end end
  for i=1,n do
    local r=rows[i]
    if r then
      if type(r)~='table' or not KIND[r[1]] then
        error(('d.stack row %d: start it with its kind: %s'):format(i,KINDS),3)
      end
      list[#list+1]=r
    end
  end
  local shrink,ms,live,g={},{},{},8
  local fixed,least,most
  local function plan()
    fixed,least,most,live=0,0,0,{}
    for i,r in ipairs(list) do
      local m=measure(r,shrink)
      ms[i]=m
      if m.flex then least,most=least+m.min,most+m.nat live[#live+1]=i
      elseif m.h>0 then fixed=fixed+m.h live[#live+1]=i end
    end
    return fixed+least+math.max(0,#live-1)*g-(bottom-top)
  end
  -- Too tall: tighten the gaps, then shrink big values, then wrap text to fewer lines.
  local over=plan()
  if over>0 then g=4 over=plan() end
  if over>0 then shrink.cols=true over=plan() end
  if over>0 then shrink.big=over over=plan() end
  if over>0 then shrink.text=true over=plan() end
  if over>0 then
    local parts,hint={},'fewer rows, shorter text, or split it into screens'
    for _,i in ipairs(live) do
      parts[#parts+1]=ms[i].what
      if ms[i].pad then
        hint='a key pad shows all its keys: keep at most a title and its value above it and make its action '..
          'one of the keys (OK), or put the pad on a screen of its own'
      elseif list[i][1]=='choices' and not list[i].page and not hint:find('key pad') then
        hint='give the choices page=1 (they add their own more control and pages wrap), or fewer rows'
      end
    end
    C.flaw(3,'d.stack rows need %d px; y=%d..%d has %d (%s). Show less on this screen: %s',
      bottom-top+over,top,bottom,bottom-top,table.concat(parts,', '),hint)
    -- Relaxed (an app with a flaw beats none): squeeze lists and rings, and leave out rows that would
    -- still fall off the touch area rather than fail on a control outside it.
    for _,i in ipairs(live) do
      local m=ms[i]
      if m.flex and over>0 then
        local cut=math.max(0,math.min(over,m.min-24))
        m.min,least,over=m.min-cut,least-cut,over-cut
      end
    end
  end
  -- Flexible rows get their least, then grow toward their natural size in order.
  local spare=math.max(0,(bottom-top)-fixed-least-math.max(0,#live-1)*g)
  for _,i in ipairs(live) do
    local m=ms[i]
    if m.flex then
      local more=math.min(spare,m.nat-m.min)
      m.h,spare=m.min+more,spare-more
    end
  end
  if #live>1 then
    local add=math.min(8,spare//(#live+1))
    g,spare=g+add,spare-add*(#live-1)
  end
  local y,pages=top+spare//2,1
  for _,i in ipairs(live) do
    local r,m=list[i],ms[i]
    local h=m.h
    if y+h>bottom+2 then break end
    local w=2*half(y,y+h)
    local x=120-w//2
    local k=r[1]
    if k=='title' then          -- smaller before it is cut: the round top is narrow
      local t,px=C.readout(tostring(r[2]),m.px,w,16)
      C.label(120,y+(m.px-px),t,r.color or C.ink,px,w)
    elseif k=='text' or k=='note' then
      for j,line in ipairs(m.lines) do
        C.label(120,y+(j-1)*(m.px+4),line,r.color or (k=='note' and C.dim or C.ink),m.px,w)
      end
    elseif k=='big' then
      local t,px=C.readout(tostring(r[2]),m.px,w,24)
      C.label(120,y+(h-px)//2,t,r.color or C.accent,px,w)
    elseif k=='stat' then
      C.label(x,y+2,r[2],C.dim,m.px,w//2-4,'left')
      C.label(x+w,y+2,tostring(r[3]),r.color or C.ink,m.px,w//2-4,'right')
    elseif k=='actions' then
      local items,styled=r[2],false
      for _,it in ipairs(items) do if type(it)=='table' and it.bg then styled=true end end
      local aw=(w-(#items-1)*6)//#items
      local short=true          -- symbols (+, -, ▶) read better large
      for j,it in ipairs(items) do local _,label=item(it,j) if utf8.len(tostring(label) or '')~=1 then short=false end end
      for j,it in ipairs(items) do
        local id,label=item(it,j)
        local bg=type(it)=='table' and it.bg or (not styled and j==1 and C.accent) or C.surface
        local color=type(it)=='table' and it.color or (bg==C.accent and C.bg or C.ink)
        C.pill(id,x+(j-1)*(aw+6),y,aw,h,label,color,bg,nil,r.size or (short and 28 or 18))
      end
    elseif k=='choices' then
      local _,p=C.choices(r[2],y,y+h,r.size,m.cols,not m.pad and r.page or nil,x,w)
      pages=p
    elseif k=='ring' then
      local rad=math.min(h,w)//2-4
      local cx,cy,color=120,y+h//2,r.color or C.accent
      local frac=math.max(0,math.min(1,tonumber(r[2]) or 0))
      C.arc(cx,cy,rad,0,360,C.surface,8)
      if frac>0 then C.arc(cx,cy,rad,270,270+math.max(1,math.floor(360*frac+.5)),color,8) end
      local inner=rad-10
      local t,px=C.readout(tostring(r[3] or ''),math.min(48,inner*7//10),inner*7//5,16)
      local note=r.note and inner>=44
      local vy=cy-(note and (px+20)//2 or px//2)
      C.label(cx,vy,t,C.ink,px,inner*7//5)
      if note then C.label(cx,vy+px+4,r.note,C.dim,16,inner*3//2) end
    elseif k=='box' then
      if r.draw then r.draw(x,y,w,h) end
      if r.id~=nil then C.target(x,y,w,h,r.id) end
    end
    y=y+h+g
  end
  return pages,y-g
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
