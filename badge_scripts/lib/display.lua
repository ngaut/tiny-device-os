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
C.circle=drawing(gfx.circle)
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

function C.label(x,y,s,color,size,width,align)
  gfx.text(x,y,C.fit(s,size,width),color or C.ink,size or 16,align or 'center')
  dirty=true
end

-- Every interactive view rebuilds its map alongside its pixels. A press keeps
-- the view generation and control ID, never a row number resolved on release.
local controls, margins, view, epoch = {}, {}, nil, 0
local fields, sampled, partial, unfinished
local captured
local system=type(sys)=='function'
function C.begin(key)
  fields,sampled,partial=nil,nil,false
  if key~=view then epoch=epoch+1 view=key captured=nil end
  controls,margins={},{}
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
  if not system then
    assert(x>=0 and y>=0 and w>0 and h>0 and x+w<=240 and y+h<=240,
      'app control must fit the 240x240 touch area: x>=0, y>=0, x+w<=240, y+h<=240')
  end
  add_target(x,y,w,h,id,pad)
end

-- Full-canvas boards can use the sides of the round screen. The global top
-- and bottom gesture strips still belong to the shell. C.hit stays square-relative.
function C.screen_target(x,y,w,h,id,pad)
  assert(x>=0 and y>=60 and w>0 and h>0 and x+w<=360 and y+h<=300,
    'full-screen target outside app input area')
  add_target(x-60,y-60,w,h,id,pad)
end
function C.hit(x,y)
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

-- One primary action. Secondary choices use text and separators.
function C.pill(id,x,y,w,h,text,color,bg,pad,size)
  C.target(x,y,w,h,id,pad)
  size=size or 20
  if color==C.accent and not bg then color,bg=C.bg,C.accent end
  gfx.canvas(360)
  C.box(x+60,y+60,w,h,bg or (color==C.danger and C.rose or C.surface),h//2)
  C.label(x+60+w//2,y+60+(h-size)//2,text,color,size,w-8)
  gfx.canvas(240)
end

-- Text actions use the same bounds for layout and input, including labels
-- outside the central square. Keep plain labels noninteractive.
function C.text_action(id,x,y,w,h,text,color,pad,size)
  C.target(x,y,w,h,id,pad)
  size=size or 18
  gfx.canvas(360)
  C.label(x+60+w//2,y+60+(h-size)//2,text,color or C.accent,size,w-6)
  gfx.canvas(240)
end

-- Compact choices keep one continuous track and the full width of each
-- segment tappable. Selection changes never change their target geometry.
function C.segments(x,y,w,h,items,selected,pad)
  C.box(x,y,w,h,C.surface,h//2)
  for i,item in ipairs(items) do
    local left=x+(i-1)*w//#items
    local width=x+i*w//#items-left
    if i==selected then C.box(left+2,y+2,width-4,h-4,C.accent,(h-4)//2) end
    C.text_action(item[1],left,y,width,h,item[2],i==selected and C.bg or C.ink,pad,18)
  end
end

-- A dense map has one ordinary target. Only the app knows which landmarks
-- are eligible right now. Snapshot nearby choices when a tap is ambiguous.
local per_page=9

local function nearby(x,y,points,chooser)
  local first,near,closest
  local best,second=math.huge,math.huge
  for _,p in ipairs(points) do
    local dx,dy=x-p.x,y-p.y
    local distance=dx*dx+dy*dy
    if distance<=32*32 then
      if distance<best then
        second,best,closest=best,distance,p
      elseif distance<second then second=distance end
      if chooser and first then
        near=near or {first}
        near[#near+1]=p
      elseif not first then first=p end
    end
  end
  -- Board play stays on the board. An exact boundary has no unique target.
  if not chooser then
    if closest and best<second then return closest.id end
    return
  end
  if not near then return first and first.id end
  -- A near-center hit can be deliberate even when its neighbour lies inside
  -- the finger radius. Keep ties and boundary taps in the chooser.
  if best<=8*8 and math.sqrt(second)-math.sqrt(best)>=12 then return closest.id end
  for i,p in ipairs(near) do near[i]={id=p.id,x=p.x,y=p.y,label=p.label} end
  table.sort(near,function(a,b)
    if a.y~=b.y then return a.y<b.y end
    if a.x~=b.x then return a.x<b.x end
    return tostring(a.id)<tostring(b.id)
  end)
  return nil,near
end

-- Preserve the relative positions of nearby points on a grid. For an
-- irregular cluster, use reading order and keep every choice reachable.
local function picker_page(full,picker)
  local points,first=picker.choices,picker.first
  local last=math.min(first+per_page-1,#points)
  local xs,ys={},{}
  for i=first,last do xs[points[i].x]=true ys[points[i].y]=true end
  local function ranks(axis)
    local sorted={}
    for v in pairs(axis) do sorted[#sorted+1]=v end
    table.sort(sorted)
    for i,v in ipairs(sorted) do axis[v]=i end
    return #sorted
  end
  local cols,rows=ranks(xs),ranks(ys)
  local grid=cols<=3 and rows<=3
  for i=first+1,last do
    if points[i].x==points[i-1].x and points[i].y==points[i-1].y then grid=false end
  end
  if not grid then
    cols=math.min(3,last-first+1)
    rows=(last-first+cols)//cols
  end
  local w,h=240//cols,168//rows
  local pill_h=math.min(62,h-2)
  C.label(120,3,picker.title,C.ink,20,232)
  for i=first,last do
    local p=points[i]
    local col=grid and xs[p.x]-1 or (i-first)%cols
    local row=grid and ys[p.y]-1 or (i-first)//cols
    -- The whole cell accepts the choice, including the surrounding whitespace.
    -- Adjacent cells share a boundary but never overlap.
    local left,top=col*w,22+row*h
    C.target(left,top,w,h,p)
    C.pill(p,left+2,top+(h-pill_h)//2,w-4,pill_h,p.label or p.id,C.ink,nil,nil,22)
  end
  if #points<=per_page then
    C.text_action('cancel',0,190,240,50,'Cancel')
  else
    if first>1 then C.text_action('prev',0,190,72,50,'Prev') end
    C.text_action('cancel',72,190,96,50,'Cancel')
    if last<#points then C.text_action('next',168,190,72,50,'Next') end
  end
end

-- Direct manipulation uses the shell-routed contact stream (kernel ABI 9).
-- The same rectangles drive selection, preview and Studio's USB hit map.
local function live_picker(options)
  local screen={}
  local size=options.canvas or 240
  assert(size==240 or size==360,'picker canvas must be 240 or 360')
  local origin=size==360 and 60 or 0
  local area=options.area or {0,origin,size,240}
  local ax,ay,aw,ah=table.unpack(area)
  local points,press,focus,message={}
  local function paint(full)
    local source=type(options.points)=='function' and options.points() or options.points
    points={}
    for _,p in ipairs(source) do
      local w,h=p.w or 40,p.h or 40
      local l,t=math.max(ax,p.x-w/2),math.max(ay,p.y-h/2)
      local r,b=math.min(ax+aw,p.x+w/2),math.min(ay+ah,p.y+h/2)
      if r>l and b>t then
        assert((type(p.id)=='string' or type(p.id)=='number') and not points[p.id],'picker needs unique IDs')
        points[p.id]=p
        local register=size==360 and C.screen_target or C.target
        register(l,t,r-l,b-t,p,options.pad or 0)
      end
    end
    gfx.canvas(size)
    local held=focus and points[focus]
    options.paint(full,held,message or (held and held.reason))
    gfx.canvas(size)
    local p=focus and points[focus]
    if p then
      -- Under snap the focus ring stands clear of the cell's own marks (a
      -- piece, a target ring) so a glance shows what lifting will choose.
      local r=math.max(5,math.min(p.w or 40,p.h or 40)//2+(options.snap and 4 or -2))
      C.circle(p.x,p.y,r,p.reason and C.warn or C.accent,false,options.snap and 3 or 2)
    end
    local label=options.label~=false and (message or (p and (p.reason or p.label)))
    if label then
      local y=(p and p.y<ay+ah/2) and ay+ah-24 or ay
      local w=math.min(aw,180)
      C.box(ax+(aw-w)//2,y,w,24,C.surface,10)
      C.label(ax+aw//2,y+2,label,C.ink,16,w-8)
    end
  end
  local function render() C.render(screen,paint,true) end
  -- snap: a board touch goes to the nearest eligible point within options.snap
  -- pixels, so each choice owns everything closer to it than to another choice
  -- (often several cells), not just its drawn cell. A point with `own` (a piece
  -- the finger can cover) claims every touch within that radius, eligible or
  -- not: a touch on a piece means that piece, never a neighbouring dot. An
  -- unavailable point without `own` claims options.core (default 10 px). A
  -- board touch that reaches no point shows options.empty (a string, or a
  -- function returning one or nil): a piece only explains a touch on itself,
  -- so an empty square is never blamed on a neighbour.
  -- Near a boundary the current choice is kept unless another is clearly
  -- closer (options.hysteresis, default 6 px): no flicker between two choices.
  local function nearest(x,y,prefer)
    local best,bd,owner,od=nil,math.huge,nil,math.huge
    local core=options.core or 10
    for id,p in pairs(points) do
      local dx,dy=x-p.x,y-p.y
      local dd=dx*dx+dy*dy
      local claim=p.own or (p.reason and core)
      if claim and dd<=claim*claim and (dd<od or (dd==od and tostring(id)<tostring(owner))) then
        owner,od=id,dd
      end
      if not p.reason and (dd<bd or (dd==bd and tostring(id)<tostring(best))) then best,bd=id,dd end
    end
    if owner then return owner end
    local r=options.snap
    if not best or bd>r*r then return nil end
    local q=prefer and points[prefer]
    if q and prefer~=best and not q.reason then
      local dx,dy=x-q.x,y-q.y
      local dq=math.sqrt(dx*dx+dy*dy)
      if dq<=r and dq-math.sqrt(bd)<(options.hysteresis or 6) then return prefer end
    end
    return best
  end
  -- edge: a snapping board also takes touches up to options.edge px outside
  -- its area (a number, or {top=,bottom=,left=,right=}), moved onto the
  -- area's border first. A finger aimed at an edge row often lands beyond it:
  -- the bottom row sits beside the screen's rim. Leave a side without edge
  -- where sliding off the board should still cancel.
  local e=options.snap and options.edge or {}
  if type(e)=='number' then e={left=e,top=e,right=e,bottom=e} end
  local el,et,er,eb=e.left or 0,e.top or 0,e.right or 0,e.bottom or 0
  assert(el>=0 and et>=0 and er>=0 and eb>=0,'negative picker edge')
  local function onboard(x,y)
    if x<ax-el or x>=ax+aw+er or y<ay-et or y>=ay+ah+eb then return end
    return math.max(ax,math.min(ax+aw-1,x)),math.max(ay,math.min(ay+ah-1,y))
  end
  local function at(x,y,prefer)
    local hit=C.hit(x-origin,y-origin)
    if options.snap then
      -- Ordinary controls keep their rectangles; the board snaps.
      if hit~=nil and not (type(hit)=='table' and points[hit.id]==hit) then return nil,hit end
      local bx,by=onboard(x,y)
      if bx then return nearest(bx,by,prefer) end
      return
    end
    if type(hit)=='table' and points[hit.id]==hit then
      if x>=ax and x<ax+aw and y>=ay and y<ay+ah then return hit.id,nil end
      return
    end
    return nil,hit
  end
  function screen.cancel()
    local changed=focus~=nil or message~=nil
    if press and press.pan then options.pan(0,0,'cancel') changed=true end
    press,focus,message=nil,nil,nil
    if changed and view==screen then render() end
  end
  function screen.draw()
    if press and press.pan then options.pan(0,0,'cancel') end
    press,focus,message=nil,nil,nil
    render()
  end
  function screen.finger(state,x,y)
    if view~=screen or state=='cancel' then screen.cancel() return end
    local id,control=at(x,y,state~='down' and focus or nil)
    local function empty()
      if id~=nil or control~=nil or not options.snap or not onboard(x,y) then return nil end
      local e=options.empty
      if type(e)=='function' then return e() end
      return e
    end
    if state=='down' then
      local hint=empty()
      local changed=message~=hint or focus~=id
      message,focus=hint,id
      press={x=x,y=y,lastX=x,lastY=y,control=control,board=onboard(x,y)~=nil}
      if changed then render() end
      return
    end
    if not press then return end
    local p=press
    local dx,dy=x-p.x,y-p.y
    if p.control then
      if (control and control~=p.control) or dx*dx+dy*dy>=40*40 then p.cancel=true end
      if state=='up' then
        press=nil
        if control==p.control and not p.cancel and options.action and options.action(control)~=false then render() end
      end
      return
    end
    if not p.board then press=nil return end
    if options.pan and not p.pan and dx*dx+dy*dy>=48*48 then
      p.pan=true
      focus=nil
      options.pan(0,0,'start')
    end
    if p.pan then
      local changed=options.pan(x-p.lastX,y-p.lastY,state=='up' and 'end' or 'move')
      p.lastX,p.lastY=x,y
      if state=='up' then press=nil end
      if changed~=false then render() end
      return
    end
    -- A few fluctuating samples on a shared edge should not flicker.
    local old=not options.snap and focus and points[focus]
    if old and id and id~=focus and math.abs(x-old.x)<(old.w or 40)/2+3
       and math.abs(y-old.y)<(old.h or 40)/2+3 then id=focus end
    local hint=empty()
    local changed=focus~=id or message~=hint
    focus,message=id,hint
    if state=='up' then
      local item=id and points[id]
      press,focus=nil,nil
      if item then
        if item.reason then message=item.reason
        else options.select(id,item) end
      end
      if item or changed then render() end
    elseif changed then render() end
  end
  return screen
end

-- One controller owns both the painted view and its touch transitions.
-- Ordinary controls registered by paint take precedence over the pick area.
function C.picker(options)
  if options.live then return live_picker(options) end
  local area=options.area or {0,0,240,240}
  local picker={title=options.title or 'Choose'}
  local screen={}
  local closed=false
  local function board(full)
    C.target(area[1],area[2],area[3],area[4],picker)
    options.paint(full)
  end
  function screen.draw()
    if picker.choices then
      return C.render(picker.choices[picker.first],picker_page,false,nil,picker)
    end
    return C.render(screen,board,true)
  end
  function screen.cancel()
    if picker.choices then
      picker.choices=nil
      closed=true
      screen.draw()
    end
  end
  local function points()
    if type(options.points)=='function' then return options.points() end
    return options.points
  end
  function screen.touch(kind,x,y)
    if kind~='tap' and kind~='double_tap' then return end
    if closed then
      closed=false
      if kind=='double_tap' then return end
    end
    local hit=C.hit(x,y)
    if picker.choices then
      if kind=='double_tap' or view~=picker.choices[picker.first] then return end
      if hit=='prev' or hit=='next' then
        picker.first=picker.first+(hit=='next' and per_page or -per_page)
        screen.draw()
      elseif hit=='cancel' then screen.cancel()
      elseif type(hit)=='table' then
        picker.choices=nil
        closed=true
        for _,p in ipairs(points()) do
          if p.id==hit.id and p.x==hit.x and p.y==hit.y and p.label==hit.label then
            options.select(p.id)
            break
          end
        end
        screen.draw()
      end
    elseif view==screen then
      if hit==picker then
        local id,choices=nearby(x,y,points(),options.chooser)
        if choices then
          picker.choices,picker.first=choices,1
          screen.draw()
        elseif id~=nil and options.select(id)~=false then screen.draw() end
      elseif hit~=nil and options.action and options.action(hit)~=false then screen.draw() end
    end
  end
  return screen
end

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
  partial=false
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
