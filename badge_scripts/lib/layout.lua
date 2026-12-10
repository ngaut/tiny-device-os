-- The layout rules for an app's view: labelled controls finger-sized and apart, text off controls,
-- off other text, inside the round glass and wholly on one side of a drawn circle. display.lua
-- loads this only while Jarvis tries an app on (or display_strict): an app launched from Kept never
-- pays for it. use 'layout'(zones) returns the checker for one app; flaws are errors while `raise`
-- (display.lua sets it: before the first tap, in the first 10 s), and logged once afterwards.
return function(Z)
local K = {raise = true}
local texts, chips, rings, told = {}, {}, {}, {}

-- Boxes a and {x,y,w,h} cover each other by more than slack px both ways.
local function covers(a,x,y,w,h,slack)
  return math.max(a[1]-(x+w),x-(a[1]+a[3]),a[2]-(y+h),y-(a[2]+a[4]))<-slack
end
-- Box {x,y,w,h} lies wholly inside box c (give or take e px).
local function inside(c,x,y,w,h,e) return x>=c[1]-e and y>=c[2]-e and x+w<=c[1]+c[3]+e and y+h<=c[2]+c[4]+e end
local function whole(v) return type(v)=='number' and math.floor(v+0.5) or v end
local function span(r) return ('(x %d..%d, y %d..%d)'):format(whole(r[1]),whole(r[1]+r[3]),whole(r[2]),whole(r[2]+r[4])) end

-- The writer re-plans the whole column better from everything already placed than from one clash.
local function so_far()
  local out={}
  for _,c in ipairs(chips) do out[#out+1]={c[2],('control %s y %d..%d x %d..%d'):format(tostring(c[5]),whole(c[2]),whole(c[2]+c[4]),whole(c[1]),whole(c[1]+c[3]))} end
  for _,t in ipairs(texts) do out[#out+1]={t[2],('text %q y %d..%d'):format(t[5],whole(t[2]),whole(t[2]+t[4]))} end
  if #out==0 then return '' end
  table.sort(out,function(a,b) return a[1]<b[1] end)
  local lines={}
  for i=1,math.min(#out,14) do lines[i]=out[i][2] end
  return '. Placed so far, top to bottom: '..table.concat(lines,'; ')
end

-- `level` counts from the caller of K.flaw, as error's does.
function K.flaw(level,msg,...)
  local args=table.pack(...)
  for i=1,args.n do args[i]=whole(args[i]) end
  msg='layout: '..msg:format(table.unpack(args,1,args.n))
  if K.raise then error(msg..so_far(),level+1) end
  if not told[msg] then told[msg]=true print('display: '..msg:sub(9)) end
end
local flaw=K.flaw

function K.reset() texts,chips,rings={},{},{} end

-- Labelled app controls are finger-sized and never overlap. Smaller, a tap lands on the
-- neighbour; the app fails here instead, so Jarvis lays it out again before installing it.
-- Neighbours may touch, as segments, keys and chooser cells do. (Called through display's chip.)
function K.control(x,y,w,h,id,labelled)
  if w<Z.tap or h<Z.tap then
    flaw(4,'control %s at %s is %dx%d px; make labelled controls at least %d px each way (a fingertip covers about 60): show fewer at once',
      tostring(id),span{x,y,w,h},w,h,Z.tap)
  end
  for _,c in ipairs(chips) do
    if (c[5]~=id or id==nil) and covers(c,x,y,w,h,0) then
      flaw(4,'controls %s %s and %s %s overlap; give each its own space and draw no text over them',
        tostring(c[5]),span(c),tostring(id),span{x,y,w,h})
    end
  end
  for _,t in ipairs(texts) do      -- (a control paints over text drawn before it)
    if covers(t,x,y,w,h,3) then
      flaw(4,'control %s %s covers the text %q %s; move one of them',tostring(id),span{x,y,w,h},t[5],span(t))
    end
  end
  chips[#chips+1]={x,y,w,h,id,labelled}
end

-- A label sits wholly inside a circle (a value in a ring) or wholly outside it; across the stroke it
-- is unreadable. Glyph boxes have empty corners: test them inset by a fifth.
local function across(c,x,y,w,h)
  local cx,cy,r,band=c[1],c[2],c[3],c[4]
  local ix,iy=w//5,h//5
  local x0,y0,x1,y1=x+ix,y+iy,x+w-ix,y+h-iy
  local nx,ny=math.max(x0,math.min(cx,x1)),math.max(y0,math.min(cy,y1))
  local near=math.sqrt((nx-cx)^2+(ny-cy)^2)
  local fx,fy=math.max(math.abs(x0-cx),math.abs(x1-cx)),math.max(math.abs(y0-cy),math.abs(y1-cy))
  local far=math.sqrt(fx*fx+fy*fy)
  return not (far<=r-band+2 or near>=r-2)
end

-- App text never lands on a control or on other text: both happen when a layout runs out of
-- room, and both read as broken on the badge. Lines may touch; a label drawn again at the same
-- place with the same text is the same label, and a few px off its shadow. `owned`: a control
-- drawing its own label.
function K.label(x,y,w,h,t,owned)
  for _,c in ipairs(chips) do
    -- A mark wholly inside a control (a tick in a row) belongs to it; one across its edge does not. A
    -- control with its own label has no slack: a question sitting on an answer's top edge is not a tick.
    if not owned and covers(c,x,y,w,h,3) and not inside(c,x,y,w,h,c[6] and 0 or 3) then
      flaw(3,'text %q %s is drawn over control %s %s; move it off the control or show less',
        t,span{x,y,w,h},tostring(c[5]),span(c))
    end
  end
  local near=math.max(3,h//8)       -- the same text a few px off is its shadow or outline, not a clash
  for _,o in ipairs(texts) do
    if covers(o,x,y,w,h,1) and not (o[5]==t and math.abs(o[1]-x)<=near and math.abs(o[2]-y)<=near) then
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

function K.ring(x,y,r,band)
  local c={x,y,r,math.min(band,r)}
  for _,t in ipairs(texts) do
    if across(c,t[1],t[2],t[3],t[4]) then
      flaw(3,'the circle at (%d,%d) r=%d crosses the text %q %s; put the text wholly inside or outside',x,y,r,t[5],span(t))
    end
  end
  rings[#rings+1]=c
end

return K
end
