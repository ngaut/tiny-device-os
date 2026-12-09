-- Shared drawing and hit targets in coordinates relative to the central square.
local C = {
  bg=0x09111e, surface=0x1d3047, edge=0x415873, ink=0xf3f8ff,
  dim=0xb2c5dd, accent=0x68e3ce, warn=0xffcc71, danger=0xff9eab, rose=0x502538
}

-- The screen contract, defined once, in full-screen pixels. The shell routes touches and
-- places its status by it; server/jarvis/scripts.py quotes it in the app guide; tests check
-- against it. Keep it a flat table of whole numbers: those tools read this literal.
C.zones={
  size=360,     -- the round display
  square=60,    -- a 240 px app spans square..size-square-1 both ways; its corners reach r=170
  strip=60,     -- a press in the top or bottom strip may become a system pull
  status=30,    -- the status pill (link, timer) lies above this; full-screen apps leave it clear
  ring=30,      -- the breathing voice ring covers this many px in from the rim
  safe=170,     -- draw within this radius of the centre
  pill_x=133, pill_y=8, pill_w=94, pill_h=19,
  tap=40,       -- a fingertip covers about 60 px: a labelled app control is at least this each way
  gap=6,        -- d.choices leaves this between controls (touching ones are allowed, overlapping not)
}

-- Compose a whole frame before publishing it. Child views may present their
-- work, but the screen must never see a background without its overlays.
C.compose=gfx.compose or function()
  error('compose needs transactional rendering firmware',2)
end

-- Native rasterizers share the framebuffer and the renderer's work budget.
local dirty
local function drawing(fn)
  return function(...)
    local result=fn(...)
    dirty=true
    return result
  end
end
C.box=drawing(assert(gfx.roundrect,'display needs native graphics firmware (ABI 5)'))
local circle=drawing(gfx.circle)
local check_ring
function C.circle(x,y,r,color,fill,width,...)
  local result=circle(x,y,r,color,fill,width,...)
  if check_ring then check_ring(x,y,r,fill and 0 or (width or 1)) end   -- (text on a filled disc is inside it)
  return result
end
C.line=drawing(gfx.line)
C.arc=drawing(gfx.arc)

-- Measure with the device font. Keep long network names and wide glyphs
-- out of neighbouring controls. Truncate only at character boundaries.
-- Fonts are fixed for a VM's lifetime. Bound entries, source and result lengths;
-- animated values must not turn this into an ever-growing text cache.
local fitted,fit_order,fit_next={},{},1
-- gfx.text reads at most 255 bytes. Never bisect a UTF-8 character,
-- even when the requested suffix is wider than the available space.
local function clipped(text,tail,size,width)
  local lo,hi=0,math.min(#text,255-#tail)
  local function prefix(n)
    while n>0 and (text:byte(n+1) or 0)&0xc0==0x80 do n=n-1 end
    return text:sub(1,n)..tail
  end
  while lo<hi do
    local n=(lo+hi+1)//2
    if gfx.text(0,-400,prefix(n),0,size)<=width then lo=n else hi=n-1 end
  end
  return prefix(lo)
end

function C.fit(s,size,width,suffix)
  s=tostring(s or '')
  size=size or 16
  if not width then return s..(suffix or '') end
  local cached=fitted[s]
  if cached and cached[1]==size and cached[2]==width and cached[3]==suffix then return cached[4] end
  local tail=suffix or ''
  local result
  if width<=0 then return '' end
  if #s+#tail<=255 and gfx.text(0,-400,s..tail,0,size)<=width then result=s..tail
  else
    tail=suffix or '...'
    if #tail>255 or (tail~='' and gfx.text(0,-400,tail,0,size)>width) then result=clipped(tail,'',size,width)
    else result=clipped(s,tail,size,width) end
  end
  if #s<=255 and #(suffix or "")<=255 and #result<=255 then
    if not cached then
      local old=fit_order[fit_next]
      if old then fitted[old]=nil end
      fit_order[fit_next]=s
      fit_next=fit_next%48+1
    end
    fitted[s]={size,width,suffix,result}
  end
  return result
end

-- Keep values legible without dropping their trailing digits. Estimate the
-- smaller size, then measure again because glyph advances round to pixels.
function C.readout(text,size,width,minsize)
  text=tostring(text)
  local smallest=math.min(minsize or 16,size)
  local px=#text>255 and smallest or size
  while px>smallest do
    local w=gfx.text(0,-400,text,0,px)
    if #text<=255 and w<=width then return text,px end
    px=math.max(smallest,math.min(px-1,math.floor(px*width/math.max(w,1))))
  end
  return C.fit(text,px,width),px
end

-- Wrap short UI copy by measured width, retaining explicit line breaks.
-- Work is bounded by visible lines, even on a long message.
function C.lines(text,size,width,limit)
  local out={}
  text=tostring(text or '')
  local i=1
  while i<=#text and #out<limit do
    local stop=math.min(i+254,#text)
    while stop>=i and (text:byte(stop+1) or 0)&0xc0==0x80 do stop=stop-1 end
    local chunk=text:sub(i,stop)
    local newline=chunk:find('[\r\n]')
    if newline then chunk=chunk:sub(1,newline-1) end
    local part=C.fit(chunk,size,width,'')
    if part=='' and chunk~='' then
      out[#out+1]=C.fit('...',size,width,'')
      break
    end
    if #part<#chunk and not chunk:sub(#part+1,#part+1):match('%s') then
      local at=part:match('^.*()%s')
      if at and at>1 then part=part:sub(1,at-1) end
    end
    local next_i=i+#part
    while next_i<=stop and (text:byte(next_i)==32 or text:byte(next_i)==9) do next_i=next_i+1 end
    if text:byte(next_i)==13 then next_i=next_i+1 end
    if text:byte(next_i)==10 then next_i=next_i+1 end
    part=part:gsub('%s+$','')
    if #out+1==limit and next_i<=#text then part=C.fit(part,size,width,'...') end
    out[#out+1]=part
    if next_i<=i then break end
    i=next_i
  end
  return out
end

-- This view's app labels, while a view is being built (d.begin to the end of its d.render paint,
-- on a cleared screen); a control drawing its own label. Text drawn outside a view is not tracked.
local texts, owned, tracking, rings = {}, false, false, {}
-- Boxes a and {x,y,w,h} cover each other by more than slack px both ways.
local function covers(a,x,y,w,h,slack)
  return math.max(a[1]-(x+w),x-(a[1]+a[3]),a[2]-(y+h),y-(a[2]+a[4]))<-slack
end
-- Box {x,y,w,h} lies wholly inside box c (give or take e px).
local function inside(c,x,y,w,h,e) return x>=c[1]-e and y>=c[2]-e and x+w<=c[1]+c[3]+e and y+h<=c[2]+c[4]+e end
local check_text, across
-- Layout rules fail an app only while Jarvis tries it on (loaded as new@, edit@ or save@, or an
-- update applied from Kept), before its first tap and for its first 10 s: the writer lays it out
-- again. A flaw anywhere else is logged once and drawing goes on: an error in a running app would
-- leave a half-drawn screen on every tap, and an app launched from Kept is never refused for one.
-- Jarvis sets display_lenient when its last try still had a flaw (an app with a flaw beats none);
-- display_strict makes host tests strict.
local born, live, told = now(), false, {}
local TRIED={new=true,edit=true,save=true,update=true}
local function tried(level)
  if rawget(_G,'display_strict')==true then return true end
  if rawget(_G,'display_lenient')==true then return false end
  for l=level,level+8 do           -- the first frame outside the libraries is the app's chunk
    local _,where=pcall(error,'',l)
    local chunk=type(where)=='string' and where:match('^%[string "([^"@]*)')
    if chunk and not chunk:find('^lib:') then return TRIED[chunk]==true end
  end
  return false
end
local function whole(v) return type(v)=='number' and math.floor(v+0.5) or v end
local layout_so_far
local function flaw(level,msg,...)
  local args=table.pack(...)
  for i=1,args.n do args[i]=whole(args[i]) end
  msg='layout: '..msg:format(table.unpack(args,1,args.n))
  -- The writer re-plans the whole column better from everything already placed than from one clash.
  if not live and now()-born<10000 and tried(level+2) then error(msg..layout_so_far(),level+1) end
  if not told[msg] then told[msg]=true print('display: '..msg:sub(9)) end
end
local function span(r) return ('(x %d..%d, y %d..%d)'):format(whole(r[1]),whole(r[1]+r[3]),whole(r[2]),whole(r[2]+r[4])) end
function C.label(x,y,s,color,size,width,align)
  size,align=size or 16,align or 'center'
  local t=C.fit(s,size,width)
  local w=gfx.text(x,y,t,color or C.ink,size,align)
  dirty=true
  -- The full 360 canvas is for boards and their overlays (a lifted piece, a magnifier), which overlap
  -- on purpose: only a control's own label there is tracked.
  local wide=gfx.canvas()==360
  if check_text and tracking and type(w)=='number' and w>0 and (owned or not wide) then
    local left=align=='left' and x or align=='right' and x-w or x-w//2
    if wide then left,y=left-60,y-60 end
    -- Ink runs from about size/8 below y to y+size (measured: kana, digits, descenders).
    check_text(left,y+size//8,w,size-size//8,t)
  end
  return w
end

-- Every interactive view rebuilds its map alongside its pixels. A press keeps
-- the view generation and control ID, never a row number resolved on release.
local controls, margins, view, epoch = {}, {}, nil, 0
local chips = {}            -- this view's labelled app controls, for chip()
local fields, sampled, partial, unfinished
local captured
local system=type(sys)=='function'
function C.begin(key)
  fields,sampled,partial=nil,nil,false
  if key~=view then epoch=epoch+1 view=key captured=nil end
  controls,margins,chips,texts,tracking,rings={},{},{},{},true,{}
  if gfx._hit_tables then gfx._hit_tables(controls,margins) end
end
-- Padding expands only the touch area. Use pixels or a table of side names.
local function add_target(x,y,w,h,id,pad)
  if partial then return end
  controls[#controls+1]={x,y,w,h,id}
  if not pad and id~=nil then return end
  pad=pad or 0
  local l,t,r,b
  if type(pad)=='table' then
    l,t,r,b=pad.left or 0,pad.top or 0,pad.right or 0,pad.bottom or 0
  else l,t,r,b=pad,pad,pad,pad end
  assert(l>=0 and t>=0 and r>=0 and b>=0,'negative touch padding')
  margins[#margins+1]={x-l,y-t,x+w+r,y+h+b,id}
end
function C.target(x,y,w,h,id,pad)
  if partial then return end
  -- The shell owns the outer strips. An app control there can be painted but
  -- never tapped. Fail during generation instead of installing a dead button.
  if not system and not (x>=0 and y>=0 and w>0 and h>0 and x+w<=240 and y+h<=240) then
    error(('app control %s at %s must fit the 240x240 touch area: x>=0, y>=0, x+w<=240, y+h<=240'):format(
      tostring(id),span{x,y,w,h}),2)
  end
  add_target(x,y,w,h,id,pad)
end

layout_so_far=function()
  local out={}
  for _,c in ipairs(chips) do out[#out+1]={c[2],('control %s y %d..%d x %d..%d'):format(tostring(c[5]),whole(c[2]),whole(c[2]+c[4]),whole(c[1]),whole(c[1]+c[3]))} end
  for _,t in ipairs(texts) do out[#out+1]={t[2],('text %q y %d..%d'):format(t[5],whole(t[2]),whole(t[2]+t[4]))} end
  if #out==0 then return '' end
  table.sort(out,function(a,b) return a[1]<b[1] end)
  local lines={}
  for i=1,math.min(#out,14) do lines[i]=out[i][2] end
  return '. Placed so far, top to bottom: '..table.concat(lines,'; ')
end
-- Labelled app controls are finger-sized and never overlap. Smaller, a tap lands on the
-- neighbour; the app fails here instead, so Jarvis lays it out again before installing it.
-- Neighbours may touch, as segments, keys and chooser cells do.
local function chip(x,y,w,h,id,labelled)
  if system or partial then return end
  local Z=C.zones
  if w<Z.tap or h<Z.tap then
    flaw(3,'control %s at %s is %dx%d px; make labelled controls at least %d px each way (a fingertip covers about 60): show fewer at once',
      tostring(id),span{x,y,w,h},w,h,Z.tap)
  end
  for _,c in ipairs(chips) do
    if (c[5]~=id or id==nil) and covers(c,x,y,w,h,0) then
      flaw(3,'controls %s %s and %s %s overlap; give each its own space and draw no text over them',
        tostring(c[5]),span(c),tostring(id),span{x,y,w,h})
    end
  end
  for _,t in ipairs(texts) do      -- (a control paints over text drawn before it)
    if covers(t,x,y,w,h,3) then
      flaw(3,'control %s %s covers the text %q %s; move one of them',tostring(id),span{x,y,w,h},t[5],span(t))
    end
  end
  chips[#chips+1]={x,y,w,h,id,labelled}
end
-- App text never lands on a control or on other text: both happen when a layout runs out of
-- room, and both read as broken on the badge. Lines may touch; a label drawn again at the same
-- place with the same text is the same label.
check_text=not system and function(x,y,w,h,t)
  if partial then return end
  for _,c in ipairs(chips) do
    -- A mark wholly inside a control (a tick in a row) belongs to it; one across its edge does not. A
    -- control with its own label has no slack: a question sitting on an answer's top edge is not a tick.
    if not owned and covers(c,x,y,w,h,3) and not inside(c,x,y,w,h,c[6] and 0 or 3) then
      flaw(3,'text %q %s is drawn over control %s %s; move it off the control or show less',
        t,span{x,y,w,h},tostring(c[5]),span(c))
    end
  end
  for _,o in ipairs(texts) do
    if covers(o,x,y,w,h,1) and not (o[1]==x and o[2]==y and o[5]==t) then
      flaw(3,'texts %q %s and %q %s overlap; give each its own line or show less',o[5],span(o),t,span{x,y,w,h})
    end
  end
  -- The square's corners reach past the round glass (and under the breathing rim).
  local ix,iy=w//5,h//5
  local dx,dy=math.max(math.abs(x+ix-120),math.abs(x+w-ix-120)),math.max(math.abs(y+iy-120),math.abs(y+h-iy-120))
  if dx*dx+dy*dy>158*158 then
    flaw(3,'text %q %s runs past the round screen; keep text within %d px of the centre (120,120)',t,span{x,y,w,h},158)
  end
  for _,c in ipairs(rings) do
    if across(c,x,y,w,h) then
      flaw(3,'text %q %s crosses the edge of the circle at (%d,%d) r=%d; put it wholly inside or outside',t,span{x,y,w,h},c[1],c[2],c[3])
    end
  end
  texts[#texts+1]={x,y,w,h,t}
end
-- A label sits wholly inside a circle (a value in a ring) or wholly outside it; across the stroke it
-- is unreadable. Glyph boxes have empty corners: test them inset by a fifth.
across=function(c,x,y,w,h)
  local cx,cy,r,band=c[1],c[2],c[3],c[4]
  local ix,iy=w//5,h//5
  local x0,y0,x1,y1=x+ix,y+iy,x+w-ix,y+h-iy
  local nx,ny=math.max(x0,math.min(cx,x1)),math.max(y0,math.min(cy,y1))
  local near=math.sqrt((nx-cx)^2+(ny-cy)^2)
  local fx,fy=math.max(math.abs(x0-cx),math.abs(x1-cx)),math.max(math.abs(y0-cy),math.abs(y1-cy))
  local far=math.sqrt(fx*fx+fy*fy)
  return not (far<=r-band+2 or near>=r-2)
end
check_ring=not system and function(x,y,r,band)
  if partial or not tracking or gfx.canvas()==360 then return end
  local c={x,y,r,math.min(band,r)}
  for _,t in ipairs(texts) do
    if across(c,t[1],t[2],t[3],t[4]) then
      flaw(3,'the circle at (%d,%d) r=%d crosses the text %q %s; put the text wholly inside or outside',x,y,r,t[5],span(t))
    end
  end
  rings[#rings+1]=c
end

-- Full-canvas boards can use the sides of the round screen. The global top
-- and bottom gesture strips still belong to the shell. C.hit stays square-relative.
function C.screen_target(x,y,w,h,id,pad)
  assert(x>=0 and y>=60 and w>0 and h>0 and x+w<=360 and y+h<=300,
    'full-screen target outside app input area')
  add_target(x-60,y-60,w,h,id,pad)
end
function C.hit(x,y)
  live=true
  -- Visible targets win even if another button's margin was drawn later.
  for i=#controls,1,-1 do
    local r=controls[i]
    if x>=r[1] and x<r[1]+r[3] and y>=r[2] and y<r[2]+r[4] then return r[5],epoch end
  end
  local match
  for _,r in ipairs(margins) do
    if x>=r[1] and x<r[3] and y>=r[2] and y<r[4] then
      -- A disabled button or two competing margins cannot activate anything.
      if not r[5] or (match and match~=r[5]) then return nil,epoch end
      match=r[5]
    end
  end
  return match,epoch
end

-- Keep a screen's labels and hit map together for the entire press. Status
-- polls and scan reordering must not move a different button under a finger.
function C.capture(x,y)
  local id,generation=C.hit(x,y)
  captured=id and view or nil
  return id,generation
end
function C.release()
  captured=nil
end
function C.control(id,x,y,w,h,label,color,bg,pad)
  C.pill(id,x,y,w,h,label,color,bg,pad,16)
end

-- A press belongs to the control touched on down. Allow a small release
-- drift without acquiring a neighbouring control or a disabled area.
function C.retains(id,generation,x,y)
  if not id or generation~=epoch then return false end
  local hit=C.hit(x,y)
  if hit then return hit==id end
  for _,r in ipairs(controls) do
    if r[5]==id then
      local dx=math.max(r[1]-x,0,x-(r[1]+r[3]-1))
      local dy=math.max(r[2]-y,0,y-(r[2]+r[4]-1))
      if dx*dx+dy*dy<=64 then
        for _,m in ipairs(margins) do
          if x>=m[1] and y>=m[2] and x<m[3] and y<m[4] and m[5]~=id then return false end
        end
        return true
      end
    end
  end
  return false
end

-- A control's label fits it: smaller down to 16 px, never cut ("Make..." for "Make the bed").
local function sized(id,text,size,room)
  if system or partial or text==nil or text=='' then return size end
  text=tostring(text)
  local w=gfx.text(0,-400,text,0,size)
  if w>room and size>16 then
    size=math.max(16,size*room//w)
    w=gfx.text(0,-400,text,0,size)
  end
  if w>room then
    flaw(3,'the label %q needs %d px; control %s has room for %d: use fewer columns, shorter words or a wider control',
      text,w,tostring(id),room)
  end
  return size
end

local function bright(c)
  return math.type(c)=='integer' and ((c>>16&255)*299+(c>>8&255)*587+(c&255)*114)//1000>140
end
-- One primary action. Secondary choices use text and separators.
function C.pill(id,x,y,w,h,text,color,bg,pad,size)
  C.target(x,y,w,h,id,pad)          -- (off the touch area is the first thing to fix)
  chip(x,y,w,h,id,text~=nil and text~='')
  size=sized(id,text,size or 20,w-8)
  if color==C.accent and not bg then color,bg=C.bg,C.accent end
  bg=bg or (color==C.danger and C.rose or C.surface)
  -- Light text on a light pill (ink on accent, dim or danger) is unreadable: use the dark ink.
  if bright(bg) and bright(color or C.ink) then color=C.bg end
  gfx.canvas(360)
  C.box(x+60,y+60,w,h,bg,h//2)
  owned=true
  C.label(x+60+w//2,y+60+(h-size)//2,text,color,size,w-8)
  owned=false
  gfx.canvas(240)
end

-- Text actions use the same bounds for layout and input, including labels
-- outside the central square. Keep plain labels noninteractive.
local function action(id,x,y,w,h,text,color,pad,size)
  C.target(x,y,w,h,id,pad)
  chip(x,y,w,h,id,text~=nil and text~='')
  size=sized(id,text,size or 18,w-6)
  gfx.canvas(360)
  owned=true
  C.label(x+60+w//2,y+60+(h-size)//2,text,color or C.accent,size,w-6)
  owned=false
  gfx.canvas(240)
end
function C.text_action(id,x,y,w,h,text,color,pad,size) action(id,x,y,w,h,text,color,pad,size) end

-- Compact choices keep one continuous track and the full width of each
-- segment tappable. Selection changes never change their target geometry.
function C.segments(x,y,w,h,items,selected,pad)
  C.box(x,y,w,h,C.surface,h//2)
  for i,item in ipairs(items) do
    local left=x+(i-1)*w//#items
    local width=x+i*w//#items-left
    if i==selected then C.box(left+2,y+2,width-4,h-4,C.accent,(h-4)//2) end
    action(item[1],left,y,width,h,item[2],i==selected and C.bg or C.ink,pad,18)
  end
end

-- Answer choices, menus, lists and number pads: finger-sized pills in `cols` columns (default 1)
-- filling y=top..bottom of the square, C.zones.gap apart. An item is a label (its ID is its index)
-- or {id,label,color=,bg=} / {id=,label=,...}. With `page` (from 1) a list longer than the space
-- shows one page and a last control 'more' labelled "2/3 ›"; add 1 to page on it (pages wrap).
-- Returns the y below the last row and the number of pages. Without `page` it fails when they
-- do not fit: show fewer at once, or start higher. left and width (12, 216) place the column.
function C.choices(items,top,bottom,size,cols,page,left,width)
  local Z,n=C.zones,#items
  if n==0 then return top,1 end          -- an empty list (nothing to do yet) draws nothing
  left,width=left or 12,width or 216
  cols=math.max(1,math.min(cols or 1,math.max(n,1)))
  local w=(width-(cols-1)*Z.gap)//cols
  if w<Z.tap then
    flaw(2,'%d columns leave %d px per choice; use at most %d columns',cols,w,(width+Z.gap)//(Z.tap+Z.gap))
  end
  local fit=math.max(0,(bottom-top+Z.gap)//(Z.tap+Z.gap))*cols
  local first,last,pages=1,n,1
  if page and n>fit and fit>1 then
    local per=fit-1
    pages=(n+per-1)//per
    page=(page-1)%pages+1
    first,last=(page-1)*per+1,math.min(n,page*per)
  end
  local shown=last-first+1+(pages>1 and 1 or 0)
  local rows=(shown+cols-1)//cols
  local h=shown>0 and math.min(52,(bottom-top-(rows-1)*Z.gap)//rows) or 0
  if shown==0 or h<Z.tap then
    local need=rows*Z.tap+(rows-1)*Z.gap
    flaw(2,'%d rows of choices need %d px; y=%d..%d has %d: start at y<=%d, show at most %d rows at once or pass page',rows,
      need,top,bottom,bottom-top,bottom-need,math.max(1,(bottom-top+Z.gap)//(Z.tap+Z.gap)))
    if h<1 then return top,pages end
  end
  local slot=0
  local function place(id,label,color,bg)
    local r,c=slot//cols,slot%cols
    C.pill(id,left+c*(w+Z.gap),top+r*(h+Z.gap),w,h,label,color,bg,nil,size or 20)
    slot=slot+1
  end
  for i=first,last do
    local item=items[i]
    if type(item)~='table' then item={i,item} end
    -- {id,label} and {id=,label=} both work: a model writes either.
    local id,label=item.id,item.label
    if id==nil then id=item[1] end
    if id==nil then id=i end
    if label==nil then label=item[2] end
    if label==nil then error(('choice %d has no label: give {id,label} or {id=,label=}'):format(i),2) end
    place(id,label,item.color or C.ink,item.bg)
  end
  if pages>1 then place('more',('%d/%d ›'):format(page,pages),C.dim,nil) end
  return top+rows*(h+Z.gap)-Z.gap,pages
end

-- A whole screen as rows, top to bottom (title, text, big value, actions, choices, ring...): ui.lua
-- measures and places them. Loaded on the first call; the shell's own screens do not need it.
function C.stack(rows,top,bottom)
  local pages,below=use 'ui'.stack(rows,top,bottom)
  return pages,below
end
-- A layout flaw found by a library that lays out for the app (ui.stack): failing or logged as here.
function C.flaw(level,msg,...) flaw(level+1,msg,...) end

-- Point pickers for boards and maps live in picker.lua, loaded on the first call: the
-- system shell never picks points and does not carry them.
function C.picker(options) return use 'picker'(options) end
function C.showing(key) return key~=nil and view==key end

function C.chevron(x,y,dir,color)
  C.line(x-6*dir,y-6,x,y,color or C.dim,2)
  C.line(x,y,x-6*dir,y+6,color or C.dim,2)
end

function C.back(id,text)
  local title=C.fit(text,20,176)
  local w=gfx.text(0,-400,title,0,20)
  C.target(0,-33,240,58,id)
  C.chevron(110-w//2,9,-1,C.accent)
  C.label(130,0,title,C.accent,20)
end

function C.row(id,y,text,last)
  C.target(0,y,240,49,id,system and {left=8,right=8})
  C.label(16,y+13,text,id and C.ink or C.dim,22,191,'left')
  if id then C.chevron(222,y+24,1,C.dim) end
  if not last then gfx.rect(20,y+48,200,1,C.edge) end
end

-- The label and the switch share a single target. Position and words both
-- convey the state, including on low brightness or without color.
function C.toggle(id,y,text,on)
  C.target(0,y,240,49,id,system and {left=8,right=8})
  C.label(7,y+13,text,id and C.ink or C.dim,22,143,'left')
  local track=on and C.accent or C.surface
  local ink=on and C.bg or C.ink
  C.box(156,y+7,78,35,track,17)
  C.circle(on and 216 or 174,y+24,11,ink,true)
  C.label(on and 182 or 208,y+16,on and 'On' or 'Off',ink,16)
end

-- Bottom navigation has free space toward the rim. Keep a small top
-- margin and leave neighboring actions and swipe gestures independent.
function C.footer(id,x,y,w,h,label,color,left,right,rim,style)
  style=style or {}
  C.pill(id,x,y,w,h,label,color or C.ink,style.bg or C.surface,
    {top=5,bottom=(rim or 273)-y-h,left=left or 12,right=right or 12},style.size or (w<76 and 16 or 18))
end

function C.header(top)
  gfx.canvas(360)
  gfx.rect(82,25,196,26,C.bg)
  C.label(180,28,top,C.dim,16,184)
  gfx.canvas(240)
end

function C.ring(top,bottom,gripTop)
  if top then C.header(top) end
  gfx.canvas(360)
  if bottom then
    gfx.rect(82,309,196,25,C.bg)
    C.label(180,311,bottom,C.dim,16,184)
  end
  C.box(157,gripTop and 17 or 338,46,4,C.edge,2)
  gfx.canvas(240)
end


-- One active view per Lua VM. A view switch rebuilds both pixels and targets.
-- Static views repaint on refresh. Timed views sample data without repainting
-- until a named value changes. No extra framebuffer or timer is needed.
function C.refresh(key)
  if not key or key==view then sampled=nil end
end

local function rebuild(key)
  C.begin(key)
  gfx.canvas(240)
  gfx.clear(C.bg)
  fields,dirty={},true
end

-- Compare scalar inputs, including nil. Reuse the saved tuple across frames.
function C.changed(id,...)
  fields=fields or {}          -- (called before the first view: everything has changed)
  local old,n=fields[id],select('#',...)
  local same=old and old.n==n
  if same then
    for i=1,n do
      if old[i]~=select(i,...) then same=false break end
    end
  end
  if same then return false end
  if not old or old.n~=n then old={n=n} fields[id]=old end
  for i=1,n do old[i]=select(i,...) end
  dirty=true
  return true
end

-- Call first if targets may move or become disabled on the same screen.
local layout={}
function C.layout(...)
  if C.changed(layout,...) and partial then
    local signature=fields[layout]
    rebuild(view)
    fields[layout]=signature
    epoch=epoch+1
  end
  return not partial
end

function C.region(id,x,y,w,h,...)
  if not C.changed(id,...) then return false end
  gfx.rect(x,y,w,h,C.bg)
  return true
end

function C.render(key,paint,force,interval,...)
  local full=force or unfinished or view~=key or not fields
  if not full and sampled and not interval then return false end
  local t=now()
  if not full and sampled and t-sampled<interval then return false end
  if captured and captured==key then
    -- A forced rebuild survives the press. A due sample can compare its
    -- fields on release, and an idle static view needs no follow-up paint.
    if full then unfinished=true end
    sampled=nil
    return false
  end
  unfinished=true -- Recover from an interrupted paint on the next call.
  dirty=false
  if full or not interval then rebuild(key) else partial=true end
  paint(not partial,...)
  partial,tracking=false,false
  if dirty then gfx.present() end
  sampled,unfinished=t,false
  return dirty
end

-- BEGIN GENERATED HALO MASK
local function halo_mask()
  return {
    {150,[[cddefhikmooqqrqrqpnmkjhgedcc]]},
    {150,[[ccdeghjkmnpqrrrqqpomljhffddc]]},
    {150,[[cddefhilmopqqrrrppnmkjhgedcc]]},
    {150,[[QceeUhjk\npqbrrrapomZihfSddc]]},
    {150,[[cddefhikmooqqrqrppnmkjgfedcc]]},
    {150,[[cceeghjknopqrrrqqpomlihffddc]]},
    {150,[[cddffhjlmopqqrrrppnmkjhgedcc]]},
    {150,[[QceeUhjl^opqbrrqaoomYihfSddc]]},
    {150,[[cddfgijlmopqqrqqppnmkigfedcc]]},
    {150,[[ddSeghXlno`qrrbqqo^lkiVfedRc]]},
    {150,[[cddfgijlmopqqrrrponmjigfddcc]]},
    {150,[[RdSfUiYl^oaqbrbqao^lYiVfSdRc]]},
    {149,[[ccddfgijlmopqqrqqpomljigfddcc]]},
    {149,[[cRdSfViYlnoaqrrbqqo^lkiUfedQ]]},
    {149,[[ccdefgikmnoprqrqqpomljigfddc]]},
    {149,[[cRdSfViYm^oaqbrbq`o^lYhUfScR]]},
    {149,[[ccdefgjkmnpprrrqqpomljifeddc]]},
    {149,[[cRdSfVjZm_paqbrbq`o\kXhUeScQ]]},
    {149,[[ccdeghjkmnpqrrrqqoomlihfeddc]]},
    {149,[[cRdTgWjZm_parbrbq`n\kXhUeRcR]]},
    {149,[[ccSeghXkno`qrrbqqo^lkiVfedQc]]},
    {148,[[QcReTgWjZm`parbrbp`n\kWgTeRcQ]]},
    {148,[[cQcefVikl^oqqbrrqaonlkhgfeccc]]},
    {148,[[QcReUhXk\n`pbrbrbp_mZjWgTeRc]]},
    {148,[[cQdSfhiYlnoaqrrbqpn\kjhUedcQ]]},
    {148,[[QcSeUhXk\n`qbrbqap_mZjWgTdRc]]},
    {148,[[cRdfgWjlm_pqqbrrp`nmkXhgeRcc]]},
    {147,[[cRdSfViYl^oaqbrbqao^lYiVfSdRc]]},
    {147,[[QcRdTgWjZm_paqbqap_nZjWgTdRcQ]]},
    {147,[[cRdSfViYm^oaqbrbqao^lYiVfSdRc]]},
    {147,[[QcReUhXk\n`pbrbqap_mljWgfdRc]]},
    {147,[[QRdTgWjZm_paqbrbq`o\kXhUeScQ]]},
    {146,[[cQcSeUhXl^n`qbrbqao^lYiVfSdQc]]},
    {146,[[QcReTgWj\n`pbrbrbp`n\kWgUeRcQ]]},
    {146,[[cRdSfViYl^oaqbrbq`o^lYiVeSdQc]]},
    {146,[[QQSeUVXk\^`qbbbra`_mZXWgTdRc]]},
    {145,[[QcRdTgWjZm_paqbqbp`n\kXhUeRcQ]]},
    {145,[[QRdSTViYZ^oaabrbqao^lYiVfTdRc]]},
    {145,[[QcReUgWk\n`pbqbrap_n\jWgTdRcQ]]},
    {145,[[QRRTUWXZm_`aqbbbq`_^lYWVfSRRc]]},
    {144,[[cQcSeUhXk\n`qbrbqao_mZjVfTdRc]]},
    {144,[[QQReTUWk\^`pabbrb``n\YXhUSScQ]]},
    {144,[[cRdSfViYl^oaqbrbqao^lYiVfSdQc]]},
    {144,[[RRSSUVXY^_`abbbba`_\ZjWUTeRQQ]]},
    {143,[[QcRdTgWjZm_paqbrbp`n\kXhUeRcQ]]},
    {143,[[QRRSTVWYZ^_aabbbqa__mYWVfSRRc]]},
    {143,[[QcSeUhXk\n`pbrbqap_mZjWgTeRcQ]]},
    {142,[[QQRSTUWXZ\_`aabbba`_^ZYWUTSRRQ]]},
    {142,[[QRdSTViYZ^o`qbrbqao^mYiVfSdRc]]},
    {142,[[RRSSUVXY\^``bbbbb``^\YWUUSRQQ]]},
    {141,[[QcRRTgWjZm_paqbrbq`o^kXhUeSdQc]]},
    {141,[[QRRTTVWYZ^_aabbbaa`_\ZXWUTRRQ]]},
    {141,[[QQSeUVXk\^`pabbqa`_mZYWgTeRcQ]]},
    {140,[[QQRSTUWXZ\_`aabbba`_^ZYWVTSRRQ]]},
    {140,[[QRdSTViYZ^o`abrbaao_mZiVgTdRc]]},
    {139,[[QRRSSUVXY\^`abbbbb``^\YXVUSRQR]]},
    {139,[[QQRSTUWXZ\_`aqbbbp`^^kXVUeSRQc]]},
    {139,[[QRRTUVWZ\^_aabbbaa__\ZXWUTRRQ]]},
    {138,[[QQRSSUVXk\^`pbbbqa`_mZYWgTSRcQ]]},
    {138,[[AQSSUVXY\^``abbbba`_^ZYWVTSRRQ]]},
    {137,[[QQRRTUWWY\__aabbbaa_^ZYWVTTdRQ]]},
    {137,[[QRRSTVWYZ^_`abbbaa`_\\XWUUSRQQ]]},
    {136,[[QQQSSUVXY\^``babbb``^\kXVUeSQQc]]},
    {136,[[RQBSUUGXZ\M`abbbbaa_^ZYWVTTRRQ]]},
    {135,[[QQRRTTVWYZ^_aabbbaa`_\ZXWUTRRQQ]]},
    {135,[[QBRSTFVYZ\^`abbbbb``^\YXVUSSRQQ]]},
    {134,[[QQQSSUVXY\^_`aabbba`^^ZYWVTSRRQ]]},
    {134,[[AQBSDUWXJ\_`OabbPaa`M\ZXWUTSRQQ]]},
    {133,[[QQRRSTVWYZ^_`ababaa`_\ZXWUUSRQQ]]},
    {133,[[QRRCTVVHY\^N`bbPbba`^^ZXVVTSRRQ]]},
    {132,[[QQQRSUUWY\\_`aabbba`_^ZYWVTSRRQ]]},
    {132,[[BQBSDUGXJ\M_OaPbbaO`_\JXWUDSRQA]]},
    {131,[[AQRRTTVWYZ^_`abbbaa`_^\YXVUSSQQQ]]},
    {131,[[QBRCTFVIZK^`aPbbbPa`_LZYWFTSRRQ]]},
    {130,[[QQQSSUVXY\^_`aabbbaa_^ZYWVTTRRQQ]]},
    {130,[[AQCSDUGXJ\M`OaPbPaO`M\JXGUUSBQR]]},
    {129,[[QQBRTUFWYZ^_`ababaa`_^\YXVUSSQQQ]]},
    {128,[[AQBRCTFWIZL_N`PbPbPaN^^ZIWVTCRRQ]]},
    {128,[[QBRSTEVXY\^_`aabbba`_^ZYWVTTRRQQ]]},
    {127,[[QBRCSEVHYK\M`OaPbPaO`M\JXGUDSCQA]]},
    {127,[[AQBSDUWXJZ^_OabbPaa`_\\YXVUSSQQQ]]},
    {126,[[AQBRDUFWIZL_NaPbPbP`N^KZIWFTCRBQ]]},
    {125,[[AQRRCTVWIY\^N`abPbba`_^ZYWVTTRRQQ]]},
    {125,[[QBRCTEVHYK^N`OaPbPaO_M\JXGUDSBQB]]},
    {124,[[QAQCSEVGXJ\M_aaPbbaO__\JXWVESRQQQ]]},
    {123,[[QAQCSEUGXJ\M_OaPbPaP`N^KYHVFTCRBQ]]},
    {123,[[AQBRDUGWIZL_`aPabbP``^LZYWVTSRRQQ]]},
    {122,[[AABSDEFWIZL_NaPbPbPaN_LZIXGUDSBQA]]},
    {121,[[AQBRCTFVHYK^M`OaPbPaO_M\ZXGUTSBQQ]]},
    {120,[[AABRCTFVHYK^M`OaPbPaO`M\JYHVESCRBQ]]},
    {120,[[QBRCSEVHYJ\M_OaPbPaa`M^\YHVUTCRRQ]]},
    {119,[[ABRCCEVGHJ\MMOaPbPbP`N^LZIWFTDRBQA]]},
    {118,[[QAQBSDUGXJZL_N`PbPaO`N^LZIWFUDRBQA]]},
    {117,[[ABQBCDUGGIZL_NaPbPbPaO_L\JXGUESBQB]]},
    {116,[[QAQBRDTFWIZK^N`OaPbPaO_M\JXGUESSQAQ]]},
    {116,[[BABBDEFGIJKLN`OOPbPOO`M^KYHVETCRBQ]]},
    {115,[[AQBRCTFVHYK^M`OaPbPaO`M^KYHVFTCRBQA]]},
    {114,[[AABBDDFFHYKKM`OOPbPOP`N^LZIWFTDRBQA]]},
    {113,[[AQBRCTEVHXJ\M_OaPbPaP`N^LZIWFTDRBQA]]},
    {112,[[AABBCDEFHIJKMMOOPPPPPaNML\JHGUDCCRAQ]]},
    {111,[[AQBBCSEEGXJ\L_NaPaPbPaN_LZJXGUDSCQAQ]]},
    {110,[[AABBCCEEGHJJLMNOPbPPPaOMM\JHHVESCRBQ]]},
    {110,[[QABCSDUGXIZL^N`PaPbPaO_M\JYHVETCRBQA]]},
    {109,[[ABBCCEEGHIJLMNNPPPPPOONMLKIHWFDDRBAA]]},
    {108,[[AAACSDEGWIJL^NNOaPbPaO`M^KYHWFTDRBQA]]},
    {107,[[ABBCCDEGGIJLLNNOOPPPOONNLKJIWFEDSBAA]]},
    {106,[[AAACSDEFWIJK^M`OaPbPaO`N^LZIWFUDSBQAQ]]},
    {105,[[ABBCCDEGGIJKLNNOOPPPPPNNMLJJHGEECCBBQ]]},
    {104,[[AAACCDEFGIIKLMNOaPPPaONN^LZJXGUESCQAQ]]},
    {103,[[ABBCCDEGGIIKLMNOOPPPPPONMLKJHGFECCBBQ]]},
    {101,[[AAABCCDEFGIIK^MNOaPPPaPON_L\JXGVESCRBQA]]},
    {100,[[AA2BCC4EGGIIKLMNOOPPPPPOOMMKJIHFEDCBBAA]]},
    {99,[[AAABCCDEFGIIKKMMOOPPPOPON_LKJXHFETCRBQA]]},
    {98,[[AA2BCC4EGGIIKLMNOOPPPPPOOMMKKIHFFDDBBAA]]},
    {97,[[AABBCCDEGGIIKLMNOOPPPaPOO_MKKYHFFTCRBQA]]},
    {96,[[2A2B3C5EGH9JKL=NOOPPPPPOONMKKIHGFDDBBAA]]},
    {94,[[AAABBCCEEGGIJKLMNOOPPPOPOOMMKKIHGFTDBBQAA]]},
    {93,[[A2A2B3D5EGH9JLL=NOOPPPPPOONMLKIHGFEDCBAAA]]},
    {92,[[AAABBCDEFGHIJKLMNOOPPPOPOOMMKKYHGFTDCBQAA]]},
    {91,[[A2B2B4D5F8H:J<L>NOO@PPP@OONMLKIIGFEDCCBBA]]},
    {89,[[AA1ABB4DEFGHIJLLMNOOPPPOPOOMMKKIHGFDDCBAAA]]},
    {88,[[1A2B3C4D6F8H:JLM>NOO@PPP@OONMLKIIGFEDCCBBA]]},
    {87,[[AA2BCCDDFFHHJKLLNNOOPPPOPOOMMKKIHGFDDCBQAA]]},
    {85,[[A1A2B3C5E6G9I:K=M>N@P@P@P@OOM=KKI9GFEDCCBBA]]},
    {84,[[A1A2B3C5EFG9IJK<MNNOOPPPOOONMMKKIHGFDDCBAAA]]},
    {82,[[1A2A2C4D5F7G9J;K=M>O@P@PPP@OOM=KKI8GFEDCCBBA]]},
    {81,[[1A2B3BDD5FGH9JKLMMNOPOPPPOONNMLKJIHGFDDCBAAA]]},
    {79,[[12A2B3C4E6F8H:J<L>N?O@P@P@P@N>M=K;I8GFE4CCB2A]]},
    {77,[[1A1A2B3C4E6F8H:JLL=NOO@OPPPOONNLLKJHHFFDDCBAAA]]},
    {76,[[112B2B4D5E7G9I;K<M>N?O@P@P@O?N>M<KJI8FFD4CCBBA]]},
    {74,[[A1A2B3C4D5F7G9I;KLM>NOO@PPPPOONNLLJJHHFFDDBBAAA]]},
    {72,[[11212B335E668H:J;L=M?O@O@P@P@O?N>L<J:H8F6D4BBA2A]]},
    {70,[[A1A1A2B3C5E6G8H:J<L=M?N?O@PPO@ONM=LKJIHGFEDCBBAAA]]},
    {68,[[1121223C445F779I:K<M>N?O@P@P@O@O?M=L;J9H7F5D3BBA1A]]},
    {66,[[A1A2A2B3C4E6F7H9I;K=M>N?O@P@PPO?NNM=KKIIGGEECCBBAAA]]},
    {64,[[1121223344557789:J<<=M>?@O@P@P@O?N>M=K;I9G7E5D3B2A1]]},
    {62,[[11A112B334D5F7G8I:J<L=M>O@O@P@O@O?N>L<JJI8GFE4CCBBAA]]},
    {60,[[11212233445566889:;K==>N?O@P@P@P@O?N=L<K:H8G6E4C3B2A1]]},
    {58,[[1112A223C4D5E7G8I:J<L=M>N?O@O@P@O?O>MML;JIH8FEDDCBBBAA]]},
    {55,[[121212233445567889:;;<=>>?O@?@P@@@O?N>M=L;J9H7F5D4C2B2A1]]},
    {53,[[11112222334D567G88:J;K=M>N?O@O@P@O@O?N>L<K;I9G7E5D3BBA1A]]},
    {50,[[11!12222334455668899;;<<=>>>@O@@@P@?@O?N>L<K:I8G7E5C3B2A2A]]},
    {47,[[111121223343456F778I::;K<M>N?O@O@P@P@O?N>M=L;J:H8F6DDC3BBA1A]]},
    {44,[[!1!1"2"233$355667788::;;<<==????@@@@@@@??N>==L;:9H7F6D4C3B2A2]]},
    {40,[[11111112222334455667799::;<=M>>?O??@O@P@O?O?M=L<K:I9G7E5D3B2A1A1]]},
    {36,[[!1!1!1"2"233#344%5667799::;;<<>>>>??@@@@@@@??>>M=<<J:98G6E5D3B2A2A1]]},
    {32,[[1!111!121223233445566778899:;<<==>N??@O@P@P@O@O?N>M<K;J9H8F6E4C3B2A1A]]},
    {27,[[1!1!1"1"1"2"2#3$3$4%5&6'788)9;;,<==>>????@@@@@@@?@??>><<;;9987F644C322A1A]]},
    {21,[[!1!1!1!1!1"1"2"233$3445566778899::;;<<==>>????@O@@@O???N>M=K;J:H8G6E5D3B2A2A1]]},
    {12,[[!!!!!!!1!!"1"1"2"2#2#3$3$4%5%5&6'7(8)9::+;<<==>>??@?@@@@@@@????>><<;;:9H866E433B2A2A1]]},
    {0,[[!!1!!!1!!!1!1!1!1"1"1"1"2#2#3#3$4$455&566778899::;;<<==>>?>??@?@@@P@?@O?>>M=L<J:I8G7F5D4C3B2A1A]]},
    {0,[["!"!"!"!""""""""#"#"#3##$3$$%4%5&5&6'7(8)9)9*:+;,<-=>>/???0@@@@@@@@?@??>>=<;;:98876554433B212]]},
    {0,[[""""""""2""#2#2#3#3$3$4$4%5%5&6'6'7(899*9::+;<<==>>>>??@?@@@@@@@????>>==L;::I877F5D4C3B2A1A1]]},
    {0,[[##$#$#$#$#$$$$$$%$%5%%&6&6'7'7(8)8)9*:+;,<-<-=.>/>??0?@@0@@@@?@??>>==<<;;::887755443322A11]]},
    {0,[[$%4%$%4%%%5%5&5&6&6&6'7'7(8(8)9*:+:;;,<====>>?>??@?@@@@@@@?@??>>>>L<;;J:99G7F6D4C3B2A2A1]]},
    {0,[[&&&&'&'&'&''''''(((()8))*9**+;+;,<-<-=.>.>/?0?0?0@0@0@0@@?/??>>==<<;;:98876554433221211]]},
    {0,[['('('(((8(()8)8)9)9*9*:+:+;,;,<-<-=.>>>/???0?@@@@@@@?@??>?>>==<<;;::8877F544C322A1A1A]]},
    {0,[[*)*)*)********++++,;,+,<-<-=.=.>.>/?/?0?0@0@0@0@0@@?0??>.=>=<;;::998866554433221211]]},
    {0,[[++;+++;++,;,;,<,<-<-=-=.=.>.>/>/?/?@?0?@@0@@@@?@????>>====;;::99887655D433B212A1A]]},
    {0,[[-,-,--------.-.-..../././?//0?0?0@0@0@0@0@0@0?/?/>.>.=-<<;+::9(7766554433221211]]},
    {0,[[-.-.-...>...>.>/>/?/?/?0?0?0?0@0@0@0?0?0???/>?>>==<=;<;;99887766554433221111A]]},
    {0,[[//////////0/0/0/0/0@000@000@0@0@0@0@0?0?/>/>.=.=-<,;+::9)887655443332221111]]},
    {0,[[/0?0/0?0/0?0@0?0@0@0@0@0@0@0@0?0?0???/>>>.==<<;;;;99997766554433332212A11]]},
    {0,[[0000000000000000000000000@0/0?/?/>/>.=.=-<,;,;+:*9)8(7'665%443#2222121]]},
    {0,[[/000/000?000?0?0?0?0?/?/?/>/>.>.=-=-<,;,;;:*998(77665545343322121111]]},
    {0,[[0/0/0/0/0/0/0/0////?/./>...=.=-<-<,;+:+:*9)8(7'6&5&5%443#232"12111]]},
    {0,[[//>///>/./>/>/>.>.=.=.=-<-<,<,;+:+::9)888(776655443433222211111]]},
    {0,[[.......-.-.-.------,-,,+,;+*+:*9*9)8(7'7'6&5%4$4$3#2#2"1"1!1]]},
    {0,[[,-,-,,,,<,,,;,+,;+;+:*:*9*9)8(8(7'6'6&5%444$333#221211111]]},
    {0,[[+++++++++*+*+****)*9)))8(((7'7'6&5&5%4$4$3#3#2"2"1"1!1]]},
    {0,[[)*9)))9)))8)8)8(8(7(7'6'6&6&5%5%4$3$3#232"221211111]]},
    {0,[[((('('('(''''''&'&&&&%&%%5%$$4$#$3#2#2"2"1"1"1!1]]},
    {0,[[&&&&%&%&5&%&5%%%4%4%4$4$3#3#2#2"2"1"1!1!111!]]},
    {0,[[%$%$%$%$$$$$$$$#$#$3###2#"#2"2"1"1"1!1!1]]},
    {0,[[##3###3###2#2#2#2"2"2"1"1"1!1!1!1!1]]},
    {0,[[#"""#""""""""""!"!"!"!"!"1!!!1]]},
    {0,[[!!!"!!!!1!!!1!!!1!1!1!1]]},
    {0,[[!!!!!!!!!!!!!]]},
  }
end
-- END GENERATED HALO MASK

-- A reusable 28px glow on the round display. The returned painter only draws;
-- compose it with app content, then present the complete frame once.
-- The source mask is shared by instances; colour palettes belong to each.
local halo_rows,halo_keys
function C.halo(options)
  assert(gfx.indexed,'halo needs indexed-pixel firmware')
  options=options or {}
  local period=options.period or 10000
  assert(type(period)=='number' and period>=4000 and period<math.huge,
    'halo period must be finite and at least 4000ms')
  local stops=options.colors or {0xa399f5,0xf396c1,0xfabb90,0x7cdcbe,0x64cbed}
  local function validate(colors)
    assert(type(colors)=='table' and #colors>=2 and #colors<=8,'halo needs 2 to 8 colours')
    for _,color in ipairs(colors) do
      assert(type(color)=='number' and color>=0 and color<=0xffffff and color%1==0,
        'halo colours must be RGB integers')
    end
  end
  validate(stops)
  if not halo_rows then
    halo_rows=halo_mask()
    for _,row in ipairs(halo_rows) do row[3]=row[2]:reverse() end
    halo_keys={}
    for c=33,126 do
      if c~=91 and c~=93 and #halo_keys<80 then halo_keys[#halo_keys+1]=c+1 end
    end
  end
  local tones,palettes,packed={},{},{}
  for q=1,4 do
    palettes[q]={}
    for i=1,128 do palettes[q][i]='\0\0' end
  end
  local function recolor(colors)
    local slot=1
    for q=1,4 do
      for hue=0,4 do
        local index=q==1 and hue or q==2 and 8-hue or q==3 and 8+hue or 16-hue
        local at=(index%16)/16*#colors
        local n=math.floor(at)
        local f=at-n
        f=f*f*(3-2*f)
        local a,b=colors[n+1],colors[(n+1)%#colors+1]
        local r=((a>>16)&255)*(1-f)+((b>>16)&255)*f
        local g=((a>>8)&255)*(1-f)+((b>>8)&255)*f
        local blue=(a&255)*(1-f)+(b&255)*f
        for shade=0,15 do
          tones[slot]=r*shade/15
          tones[slot+1]=g*shade/15
          tones[slot+2]=blue*shade/15
          slot=slot+3
        end
      end
    end
  end
  recolor(stops)
  local current=stops
  local last,start,cached
  local falloff={}
  return function(t,colors)
    t=t or now()
    colors=colors or stops
    if colors~=current then
      validate(colors)
      recolor(colors)
      current=colors
      cached=nil
    end
    if not last or t-last>1000 then start=t end
    last=t
    -- Start visible immediately, then exhale and inhale over the full period.
    -- Inhale: brighten and spread the soft falloff. Exhale: dim and draw it in.
    -- Geometry stays fixed; reshaping the palette avoids moving or jagged edges.
    local level=math.floor((1+math.cos((t-start)*2*math.pi/period))*64+.5)
    if level~=cached then
      local breath,at=level/128,1
      for shade=0,15 do
        falloff[shade+1]=(0.30+0.65*breath)*(shade/15)^(1.6*(1-breath))
      end
      local floor,pack=math.floor,string.pack
      for q=1,4 do
        local palette=palettes[q]
        for k=1,80 do
          local gain=falloff[(k-1)%16+1]
          palette[halo_keys[k]]=pack('<I2',(floor(tones[at]*gain/8)<<11)|
            (floor(tones[at+1]*gain/4)<<5)|floor(tones[at+2]*gain/8))
          at=at+3
        end
        packed[q]=table.concat(palette)
      end
      cached=level
    end
    local pixels,canvas=gfx.indexed,gfx.canvas()
    gfx.canvas(360)
    for i,row in ipairs(halo_rows) do
      local x,w=row[1],#row[2]
      pixels(180+x,180-i,w,1,row[2],packed[1])
      pixels(180+x,179+i,w,1,row[2],packed[2])
      pixels(180-x-w,179+i,w,1,row[3],packed[3])
      pixels(180-x-w,180-i,w,1,row[3],packed[4])
    end
    gfx.canvas(canvas)
  end
end

return C
