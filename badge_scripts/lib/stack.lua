-- d.stack: a screen as rows, laid out by the library (display.lua's C.stack loads this on first use).
local C=use 'display'
-- A screen as rows, top to bottom (d.stack). The library measures every row, shares out the
-- space, centres what is left and keeps each row inside the round glass: the app names what the
-- screen shows and never adds up pixels, the arithmetic generated apps most often got wrong.
-- Rows (a nil or false row is skipped, so `cond and {...}` works):
--   {'title',text,color=}                      size 20
--   {'text',text,color=,size=,lines=}          wrapped, size 18, up to 3 lines
--   {'note',text,color=}                       size 16, dim, up to 2 lines
--   {'big',value,color=,size=}                 a large value (56 px, smaller when it is wide)
--   {'stat',label,value,color=}                a label on the left, its value on the right
--   {'actions',{{id,label,bg=,color=,disabled=},...},size=}  one row of buttons; the first is the main
--                                              one; a disabled one shows but does not respond
--   {'choices',items,cols=,page=,size=}        d.choices in the space left over (short ones two a row)
--   {'checks',{{id,label,done=},...},page=}    a checklist: each row ticks on a tap (the app flips done)
--   {'segments',{{id,label},...},selected}     one choice of a few, as a segmented switch
--   {'dots',{true,false,...},color=}           a row of marks, filled when true (days done)
--   {'ring',fraction,text,note=,color=,size=}  a progress ring, its value inside, in the space left over
--   {'bar',fraction,color=}                    a progress bar
--   {'box',h=,id=,draw=function(x,y,w,h) end}  the app's own drawing (no h: the space left over)
--   {'gap',px}
-- Returns the choices' page count (1 without choices) and the y below the last row.
local KINDS='title, text, note, big, stat, actions, choices, checks, segments, dots, ring, bar, box or gap'
local KIND={title=1,text=1,note=1,big=1,stat=1,actions=1,choices=1,checks=1,segments=1,dots=1,ring=1,bar=1,box=1,gap=1}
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
  elseif k=='bar' then m.h=10
  elseif k=='segments' then m.h=#(r[2] or {})>0 and 44 or 0
  elseif k=='dots' then m.h=#(r[2] or {})>0 and 20 or 0
  elseif k=='choices' then
    local n,cols=#(r[2] or {}),math.max(1,math.min(4,r.cols or 1))
    -- Short answers that do not fit one column go two to a row (a quiz's 2x2 grid); words too wide
    -- for the columns asked for take fewer ("Temperature" in three) rather than lose letters.
    if (r.cols or 1)==1 and shrink.cols and n>1 and not r.list then cols=2 end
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

return function(rows,top,bottom)
  assert(type(rows)=='table','d.stack{rows}: give a table of rows')
  if not C.building() then                   -- drawn but never shown: no view is being built
    C.flaw(3,"d.stack draws a view: call it inside paint and show it with d.render(view,paint,true), "..
      "at startup and after every change, never paint() directly")
  end
  top,bottom=top or 2,bottom or 238
  local n,list=0,{}
  for k in pairs(rows) do if math.type(k)=='integer' and k>n then n=k end end
  for i=1,n do
    local r=rows[i]
    if r then
      if type(r)~='table' or not KIND[r[1]] then
        error(('d.stack row %d: start it with its kind: %s'):format(i,KINDS),3)
      end
      if r[1]=='segments' then           -- words too wide for a switch: one button that steps through
        local n,widest=#(r[2] or {}),0    -- them, showing the mode in use; a tap hits the next one's id
        for j,it in ipairs(r[2] or {}) do
          local _,label=item(it,j)
          widest=math.max(widest,gfx.text(0,-400,tostring(label),0,16))
        end
        if n>0 and widest>196//n-10 then
          local at=math.max(1,math.min(n,tonumber(r[3]) or 1))
          local _,label=item(r[2][at],at)
          local next_id=item(r[2][at%n+1],at%n+1)
          r={'actions',{{next_id,tostring(label)..'  ›',bg=C.surface}}}
        end
      end
      if r[1]=='checks' then             -- a checklist is a one-column list with a tick
        local items={}
        for j,it in ipairs(r[2] or {}) do
          local id,label=item(it,j)
          local done=type(it)=='table' and it.done
          items[j]={id=id,label=(done and '✓ ' or '○ ')..tostring(label),bg=done and C.accent or nil,
                    color=done and C.bg or nil}
        end
        r={'choices',items,cols=1,page=r.page,size=r.size,list=true}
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
      elseif list[i][1]=='box' and list[i].h and not hint:find('key pad') then
        hint='leave out the box h: a box without h takes the space left over and its draw gets the real w and h'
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
    elseif k=='stat' then              -- the value gets the room the label leaves, smaller before cut
      local lw=C.label(x,y+2,r[2],C.dim,m.px,w//2-4,'left') or 0
      local t,px=C.readout(tostring(r[3]),m.px,w-lw-12,16)
      C.label(x+w,y+2+(m.px-px),t,r.color or C.ink,px,w-lw-12,'right')
    elseif k=='actions' then
      local items,styled=r[2],false
      for _,it in ipairs(items) do if type(it)=='table' and it.bg then styled=true end end
      local aw=(w-(#items-1)*6)//#items
      local short=true          -- symbols (+, -, ▶) read better large
      for j,it in ipairs(items) do local _,label=item(it,j) if utf8.len(tostring(label) or '')~=1 then short=false end end
      for j,it in ipairs(items) do
        local id,label=item(it,j)
        local left,size=x+(j-1)*(aw+6),r.size or (short and 28 or 18)
        if type(it)=='table' and it.disabled then    -- shown, but nothing to tap
          local t,px=C.readout(tostring(label),size,aw-8,16)
          C.box(left,y,aw,h,C.surface,h//2)
          C.label(left+aw//2,y+(h-px)//2,t,C.edge,px,aw-8)
        else
          local bg=type(it)=='table' and it.bg or (not styled and j==1 and C.accent) or C.surface
          local color=type(it)=='table' and it.color or (bg==C.accent and C.bg or C.ink)
          C.pill(id,left,y,aw,h,label,color,bg,nil,size)
        end
      end
    elseif k=='choices' then
      local _,p=C.choices(r[2],y,y+h,r.size,m.cols,not m.pad and r.page or nil,x,w)
      pages=p
    elseif k=='segments' then
      local items={}
      for j,it in ipairs(r[2]) do items[j]={item(it,j)} end
      C.segments(x,y,w,h,items,r[3])
    elseif k=='dots' then
      local n=#r[2]
      local step=w/n
      local rad=math.max(3,math.min(8,step//2-3))
      for j,on in ipairs(r[2]) do
        local cx=x+math.floor(step*(j-0.5))
        if on and on~=0 then C.circle(cx,y+h//2,rad,r.color or C.accent,true)
        else C.circle(cx,y+h//2,rad,C.edge,false,2) end
      end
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
    elseif k=='bar' then
      local frac=math.max(0,math.min(1,tonumber(r[2]) or 0))
      C.box(x+8,y,w-16,h,C.surface,h//2)
      if frac>0 then C.box(x+8,y,math.max(h,(w-16)*frac//1),h,r.color or C.accent,h//2) end
    elseif k=='box' then
      if r.draw then r.draw(x,y,w,h) end
      if r.id~=nil then C.target(x,y,w,h,r.id) end
    end
    y=y+h+g
  end
  return pages,y-g
end
