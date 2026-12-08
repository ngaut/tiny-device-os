-- Shell-specific widgets share the public display library's drawing and hit map.
assert(gfx.compose,'System UI needs transactional rendering firmware')
local C={}
for k,v in pairs(use 'display') do C[k]=v end

-- The status pill: the top of the round display (zones.status) is the shell's.
function C.indicator(text,color)
  local Z=C.zones
  gfx.canvas(360)
  C.box(Z.pill_x,Z.pill_y,Z.pill_w,Z.pill_h,color or (text=='Mic on' and C.danger or C.warn),Z.pill_h//2)
  C.label(Z.pill_x+Z.pill_w//2,Z.pill_y+2,text,C.bg,14,Z.pill_w-6)
  gfx.canvas(240)
  gfx.present()
end

-- The system uses the same smooth glow available to every Lua app.
local colors={
  reconnecting={0xf2bc75,0xe9a65f,0xf6d5a0},
  error={0xee8f92,0xe77d88,0xf5b0a1},
}
local halo
function C.prepare_voice()
  if not halo then halo=C.halo() end
end
function C.voice_ring(state,t)
  if not halo then C.prepare_voice() end
  halo(t,colors[state])
  gfx.present()
end

function C.tick(x,y,color)
  for i=0,4 do gfx.rect(x-7+i,y+i-1,3,3,color) end
  for i=0,9 do gfx.rect(x-3+i,y+3-i,3,3,color) end
end

function C.symbol(y,kind)
  local color=kind=='!' and C.danger or C.accent
  C.box(98,y-22,44,44,kind=='!' and C.rose or C.surface,22)
  if kind=='ok' then C.tick(120,y,color)
  elseif kind=='apps' then
    for j=0,3 do C.box(110+j%2*11,y-10+j//2*11,9,9,color,3) end
  else C.label(120,y-12,kind,color,24) end
end

function C.tiles(tabs,filter,inbox_count)
  for n,label in ipairs(tabs) do
    local x=n*80-40
    C.text_action('tab'..n,x-40,-8,80,43,label,n==filter+1 and C.accent or C.ink,nil,20)
  end
  if inbox_count and inbox_count>0 then C.label(72,3,tostring(inbox_count),C.dim,12,20) end
  C.box(filter*80+23,28,34,3,C.accent,1)
end

-- Match the native thumbnail layout in thumbnail.h.
function C.tile(slot,id,picked,running,name,update)
  local col,row=slot%3*80,slot//3*83
  local x,y,size=col+11,row+40,58
  local marked=picked or running
  local color=picked and C.accent or running and C.warn
  -- Fill each occupied grid cell. The outer columns also get the adjoining rim.
  local left=col==0 and 12 or 0
  local right=col==160 and 12 or 0
  C.target(col-left,35+row,80+left+right,83,id)
  if marked then C.box(x-3,y-3,size+6,size+6,color,15) end
  C.box(x,y,size,size,C.surface,12)
  -- A monogram remains visible when a script has no first-frame preview.
  local first=name:sub(1,(utf8.offset(name,2) or (#name+1))-1)
  C.label(x+size//2,y+size//2-12,first,C.dim,24)
  if marked then
    local cx,cy=col+66,y+size-7
    C.box(cx-12,cy-12,24,24,C.bg,12)
    C.box(cx-10,cy-10,20,20,color,10)
    if picked then C.tick(cx-1,cy,C.bg)
    else
      for i=0,9 do gfx.rect(cx-3+i,cy-5+i//2,1,11-i//2*2,C.bg) end
    end
  end
  if update then C.box(col+2,row+103,5,5,C.accent,2) end
  C.label(col+40,row+101,update and C.fit(name,16,66) or name,update and C.accent or color or C.ink,16)
end

-- The arrows stay in place on every page, including the first and last.
local function arrow(x,direction,enabled)
  C.target(x-18,206,36,38,enabled and (direction<0 and 'prev' or 'next') or nil)
  C.chevron(x+direction*3,225,direction,enabled and C.accent or C.edge)
end
function C.pager(page,pages,trash,resume)
  if pages>1 then
    arrow(18,-1,page>0)
    arrow(222,1,page+1<pages)
  end
  if trash then
    local inset=pages>1 and 36 or 0
    C.footer('empty',inset,207,140-inset,36,'Empty Trash',C.danger,0,0,nil,
      {bg=C.bg,size=pages>1 and 16 or 18})
    C.footer('close',146,207,94-inset,36,'Close',nil,0,pages>1 and 0 or 12)
  else
    -- With just one action the whole footer can dismiss the grid, even
    -- at the rim. Leave room for arrows on a paginated grid.
    local side=pages==1 and 122 or 12
    C.footer('close',62,207,116,36,resume and 'Resume' or 'Close',resume and C.warn or C.ink,side,side,300)
  end
end

function C.selection(total,pages,restore)
  gfx.canvas(360)
  C.label(145,30,total..' selected'..pages,C.ink,16,139)
  -- Match both button sizes and allow the same small release margin
  -- below each. Edge swipes are handled before these targets activate.
  gfx.canvas(240)
  C.text_action('clear',148,-40,71,36,'Clear',nil,nil,16)
  C.pill('keep',18,212,98,44,restore and 'Restore' or 'Keep',C.accent,nil,
    {left=3,right=1,top=6,bottom=17})
  C.pill(restore and 'inbox' or 'trash',124,212,98,44,restore and 'To Inbox' or 'Remove',
    restore and C.ink or C.danger,C.surface,{left=1,right=3,top=6,bottom=17})
end

function C.progress(title,done,count)
  if C.region('title',0,70,240,28,title) then C.label(120,72,title,C.ink,22,234) end
  local pos=not count and math.abs(now()//7%260-130)
  if not C.changed('progress',pos,done,count) then return end
  C.box(30,121,180,6,C.surface,3)
  if count then
    if done>0 then C.box(30,121,math.max(6,180*done//count),6,C.accent,3) end
    gfx.rect(0,146,240,22,C.bg)
    C.label(120,148,done..' of '..count,C.dim)
  else C.box(30+pos,121,50,6,C.accent,3) end
end

return C
