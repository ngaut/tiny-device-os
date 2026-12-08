-- The board picker: d.picker{...} (display.lua) loads this library on its first call, so the system
-- shell, which never picks points, does not carry it. Coordinates and targets are display's.
local C=use 'display'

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

-- The magnified preview (options.preview): the app draws one item, the picker places it.
-- LOUPE px is its radius; it stands FINGER px clear of the item, where the fingertip is.
-- Straight above is first. Elsewhere (the top rows) it takes the slot that hides the
-- fewest choices: degrees from straight up, positive toward the screen's centre. It stays
-- on the canvas, inside the safe circle, and never rises above the board's top edge,
-- where the app's title says what lifting will do.
local LOUPE,FINGER=27,27
local SLOTS={0,30,-30,60,-60,90,-90,120,-120}
local function place(p,points,size,ax,ay)
  local mid=size/2                                -- the screen's centre on either canvas
  local limit=C.zones.safe-LOUPE
  local side=p.x<mid and 1 or -1
  local reach=LOUPE+FINGER
  local best,bx,by
  for i,deg in ipairs(SLOTS) do
    local a=math.rad(deg)
    local x=math.floor(p.x+side*reach*math.sin(a)+0.5)
    local y=math.floor(p.y-reach*math.cos(a)+0.5)
    local dx,dy=x-mid,y-mid
    if y-LOUPE>=ay and math.min(x,y)>=LOUPE and math.max(x,y)<=size-LOUPE
       and dx*dx+dy*dy<=limit*limit then
      local hidden=0
      for _,q in pairs(points) do
        local r=LOUPE+math.min(q.w or 40,q.h or 40)/2
        local qx,qy=q.x-x,q.y-y
        if q~=p and not q.reason and qx*qx+qy*qy<r*r then hidden=hidden+1 end
      end
      if i==1 and hidden==0 then return x,y end
      if not best or hidden<best then best,bx,by=hidden,x,y end
    end
  end
  if best then return bx,by end
  -- Nothing fits (a board at the rim): above, pulled onto the board and inside the circle.
  local x,y=p.x,math.max(ay+LOUPE,p.y-reach)
  local dx,dy=x-mid,y-mid
  local d=math.sqrt(dx*dx+dy*dy)
  if d>limit then x,y=mid+dx*limit/d,mid+dy*limit/d end
  return math.floor(x+0.5),math.floor(y+0.5)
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
      local tone=p.reason and C.warn or C.accent
      C.circle(p.x,p.y,r,tone,false,options.snap and 3 or 2)
      if options.preview then
        local x,y=place(p,points,size,ax,ay)
        C.circle(x,y,LOUPE,C.surface,true)
        C.circle(x,y,LOUPE,tone,false,3)
        options.preview(p,x,y,LOUPE-5)
        gfx.canvas(size)
      end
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
    if changed and C.showing(screen) then render() end
  end
  function screen.draw()
    if press and press.pan then options.pan(0,0,'cancel') end
    press,focus,message=nil,nil,nil
    render()
  end
  function screen.finger(state,x,y)
    if not C.showing(screen) or state=='cancel' then screen.cancel() return end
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
return function(options)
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
      if kind=='double_tap' or not C.showing(picker.choices[picker.first]) then return end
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
    elseif C.showing(screen) then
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
