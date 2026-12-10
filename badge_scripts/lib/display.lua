-- Shared drawing and hit targets in coordinates relative to the central square.
local C = {
  bg=0x09111e, surface=0x1d3047, edge=0x415873, ink=0xf3f8ff,
  dim=0xb2c5dd, accent=0x68e3ce, warn=0xffcc71, danger=0xff9eab, rose=0x502538
}

-- The screen contract, defined once, in full-screen pixels. The shell routes touches and
-- places its status by it; server/jarvis/scripts/prompts.py quotes it in the app guide; tests check
-- against it. Keep it a flat table of whole numbers: those tools read this literal.
C.zones={
  size=360,     -- the round display
  square=60,    -- a 240 px app spans square..size-square-1 both ways; its corners reach r=170
  strip=40,     -- over an app that takes touch, only a press this close to the top or bottom rim may
                -- become a system swipe (elsewhere: anywhere outside the square). Not less: a finger
                -- on this round screen's bottom edge lands 28-49 px in from the rim (recorded taps)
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
C.box=drawing(gfx.roundrect)
local circle=drawing(gfx.circle)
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

-- While a view is being built (d.begin to the end of its d.render paint, on a cleared screen): a
-- control drawing its own label is `owned`. Text drawn outside a view is not checked.
local owned, tracking = false, false
local system=type(sys)=='function'   -- the shell's VM: its own screens are not checked
local fields, sampled, partial, unfinished
-- Layout rules fail an app only while Jarvis tries it on (loaded as new@, edit@ or save@, or an
-- update applied from Kept), before its first tap and for its first 10 s: the writer lays it out
-- again. layout.lua holds the rules and is loaded only then; anywhere else nothing is checked (an
-- error in a running app would leave a half-drawn screen on every tap, and the checks cost every app
-- memory and time); after the first tap a try-on logs its flaws once. Jarvis sets display_lenient
-- when its last try still had a flaw (an app with a flaw beats none); display_strict makes host
-- tests and the app lab strict.
local born, live, chunk_tried, checker = now(), false, nil, nil
local TRIED={new=true,edit=true,save=true,update=true}
local function app_tried(level)    -- the first frame outside the libraries is the app's chunk
  for l=level,level+12 do
    local _,where=pcall(error,'',l)
    local chunk=type(where)=='string' and where:match('^%[string "([^"@]*)')
    if chunk and not chunk:find('^lib:') then return TRIED[chunk]==true end
  end
  return false
end
-- The checker while this app's layout is checked, else nil.
local function checking(level)
  if system then return nil end
  if rawget(_G,'display_strict')~=true then
    if rawget(_G,'display_lenient')==true then return nil end
    if chunk_tried==nil then chunk_tried=app_tried(level+2) end
    if not chunk_tried then return nil end
  end
  checker=checker or use 'layout'(C.zones)
  checker.raise=not live and now()-born<10000
  return checker
end
local function flaw(level,msg,...)
  local k=checking(level+1)
  if k then k.flaw(level+1,msg,...) end
end
function C.circle(x,y,r,color,fill,width,...)
  local result=circle(x,y,r,color,fill,width,...)
  if tracking and not partial and gfx.canvas()~=360 then
    local k=checking(2)                   -- (text on a filled disc is inside it: no band)
    if k then k.ring(x,y,r,fill and 0 or (width or 1)) end
  end
  return result
end
function C.label(x,y,s,color,size,width,align)
  size,align=size or 16,align or 'center'
  local t=C.fit(s,size,width)
  if width and width>0 and t~=s and t:gsub('%.+$','')=='' and tostring(s or ''):gsub('%.+$','')~='' then
    -- Not one character fits (a big letter in a narrow column): dots or nothing would stand where the
    -- app meant text, so it is drawn smaller instead, as wide as maxWidth allows.
    s=tostring(s)
    local full=gfx.text(0,-400,s,0,size)
    local smaller=math.max(8,size*width//math.max(1,full))
    -- While tried on, the writer hears the size that fits (one size for a word's letters reads better
    -- than each shrunk on its own); elsewhere, and in a relaxed install, it is drawn at that size.
    flaw(2,'the text %q at size %d is %d px wide but maxWidth is %d, so not one character fits: at most size %d fits. '..
      'Measure each text with gfx.text(0,-400,text,0,size) and use one size that fits them all',s,size,full,width,smaller)
    y,size=y+size-smaller,smaller       -- on the same baseline as its full-size neighbours
    t=C.fit(s,size,width)
  end
  local w=gfx.text(x,y,t,color or C.ink,size,align)
  dirty=true
  -- The full 360 canvas is for boards and their overlays (a lifted piece, a magnifier), which overlap
  -- on purpose: only a control's own label there is tracked.
  local wide=gfx.canvas()==360
  if tracking and not partial and type(w)=='number' and w>0 and (owned or not wide) then
    local k=checking(2)
    if k then
      local left=align=='left' and x or align=='right' and x-w or x-w//2
      if wide then left,y=left-60,y-60 end
      -- Ink runs from about size/8 below y to y+size (measured: kana, digits, descenders).
      k.label(left,y+size//8,w,size-size//8,t,owned)
    end
  end
  return w
end

-- Every interactive view rebuilds its map alongside its pixels. A press keeps
-- the view generation and control ID, never a row number resolved on release.
local controls, margins, view, epoch = {}, {}, nil, 0
local captured
function C.begin(key)
  fields,sampled,partial=nil,nil,false
  if key~=view then epoch=epoch+1 view=key captured=nil end
  controls,margins,tracking={},{},true
  local k=checking(2)
  if k then k.reset() end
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
local function span(r)
  local f=function(v) return type(v)=='number' and math.floor(v+0.5) or v end
  return ('(x %d..%d, y %d..%d)'):format(f(r[1]),f(r[1]+r[3]),f(r[2]),f(r[2]+r[4]))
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

-- Labelled app controls are finger-sized and never overlap (layout.lua, while tried on).
local function chip(x,y,w,h,id,labelled)
  if system or partial then return end
  local k=checking(3)
  if k then k.control(x,y,w,h,id,labelled) end
end

-- Full-canvas boards can use the sides of the round screen. The global top
-- and bottom gesture strips still belong to the shell. C.hit stays square-relative.
function C.screen_target(x,y,w,h,id,pad)
  local Z=C.zones
  assert(x>=0 and y>=Z.strip and w>0 and h>0 and x+w<=Z.size and y+h<=Z.size-Z.strip,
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

-- A whole screen as rows (title, text, big value, buttons, answers, ring...): stack.lua lays them out,
-- loaded on the first call, so an app that draws its own screen does not carry it.
function C.stack(rows,top,bottom)
  local pages,below=use 'stack'(rows,top,bottom)
  return pages,below
end
-- For libraries that lay out for the app (stack.lua): a layout flaw, failing or logged as here, and
-- whether a view is being built (outside one, drawing never shows).
function C.flaw(level,msg,...) flaw(level+1,msg,...) end
function C.building() return tracking or system end

-- Point pickers for boards and maps live in picker.lua, loaded on the first call: the
-- system shell never picks points and does not carry them.
function C.picker(options) return use 'picker'(options) end
function C.showing(key) return key~=nil and view==key end

function C.chevron(x,y,dir,color)
  C.line(x-6*dir,y-6,x,y,color or C.dim,2)
  C.line(x,y,x-6*dir,y+6,color or C.dim,2)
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

-- A breathing glow on the round display: halo.lua, loaded on the first call.
function C.halo(options) return use 'halo'(options) end

return C
