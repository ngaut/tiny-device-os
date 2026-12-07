-- Exercise catalog acknowledgements and the actual Apps and Wi-Fi hit maps.
-- Storage is simulated so an unexpected write fails the test immediately.
local apps,wifi,ui=use 'apps',use 'wifi',use 'chrome'
local revision,active,pending=1,0,0
local marks,writes,reads={0,0},{},0
local net={status='offline',networks={'guest','other'},nearby={}}
local forgets=0
local native=sys
sys=function(op,key,id,value)
  if op=='wifi' then return net end
  if op=='wifi_scan' then return true end
  if op=='wifi_forget' then forgets=forgets+1 return true end
  if op~='catalog' then return native(op,key,id,value) end
  if key=='revision' then return revision end
  if key=='active' then return active end
  if key=='pending' then return pending end
  if key=='count' then return #marks end
  if key=='state' then return marks[id] end
  if key=='name' then return 'App '..id end
  if key=='cached' then reads=reads+1 return true end
  if key=='mark' then
    assert(pending<=0,'second write before acknowledgement')
    writes[#writes+1]=id
    pending=1
    return true
  end
end

local seen={}
local label=ui.label
ui.label=function(x,y,text,...)
  seen[text]=true
  return label(x,y,text,...)
end
local tiles=0
local tile=ui.tile
ui.tile=function(...) tiles=tiles+1 return tile(...) end
local function frame()
  coroutine.yield()
  apps.update()
  apps.draw()
end

-- A deferred forced render must retry the grid before requesting thumbnails.
apps.open(false)
frame()
local held,epoch=ui.capture(40,65)
assert(held==1)
reads,tiles=0,0
active=2
frame()
assert(reads==0 and tiles==0 and ui.retains(held,epoch,40,65))
ui.release()
frame()
assert(reads==2 and tiles==2 and ui.hit(40,65)==1)
frame()
assert(reads==2 and tiles==2)
active=0

local function interrupted_batch(result,acknowledged)
  marks={0,0}
  writes={}
  pending=0
  apps.open(false)
  frame()
  apps.tap(1,0)
  apps.tap(2,0)
  apps.tap('keep',0)
  frame()
  assert(#writes==1 and writes[1]==1)
  revision=revision+1
  frame()
  assert(#writes==1 and not apps.is_grid())
  pending=result
  if result==0 then marks[1]=1 end
  seen={}
  frame()
  assert(#writes==1 and seen['Kept '..acknowledged..' of 2'] and seen['Review remaining apps'])
  revision=revision+1
  frame()
  assert(ui.hit(120,200)=='grid' and #writes==1)
  apps.tap('grid',0)
  frame()
  assert(apps.is_grid() and ui.hit(40,65)==(result==0 and 2 or 1))
end
interrupted_batch(0,1)
interrupted_batch(-1,0)

-- Retrying a storage failure in the same catalog must resume at the failed
-- item. A successful final acknowledgement still counts after a revision.
marks,writes,pending={0,0},{},0
apps.open(false)
frame()
apps.tap(1,0)
apps.tap(2,0)
apps.tap('keep',0)
apps.draw(true)
assert(#writes==0,'a repaint submitted a write')
frame()
pending,marks[1]=0,1
frame()
assert(#writes==2 and writes[2]==2)
pending=-1
seen={}
frame()
assert(seen['Kept 1 of 2'] and ui.hit(180,160)=='confirm')
apps.tap('confirm',0)
frame()
assert(#writes==3 and writes[3]==2)
revision=revision+1
pending,marks[2]=0,1
seen={}
frame()
assert(seen['Kept 2 of 2'] and ui.hit(120,200)=='grid' and #writes==3)

-- A catalog change before submission must leave the original folder open
-- for review, including Trash, with no outstanding selection or write.
marks,writes={2,2},{}
apps.open(false)
apps.tap('tab3',0)
frame()
apps.tap('empty',0)
apps.tap('confirm',0)
revision=revision+1
seen={}
frame()
assert(seen['Deleted 0 of 2'] and #writes==0)
apps.tap('grid',0)
frame()
assert(ui.hit(60,222)=='empty' and ui.hit(40,65)==1)

-- Use identical captured down/release and repeated-coordinate checks for both
-- managers. Verify the resulting confirmation and that neither backend wrote.
local function tap(x,y,dispatch)
  local id,generation=ui.capture(x,y)
  local retained=ui.retains(id,generation,x,y)
  ui.release()
  if retained then dispatch(id,0) end
  return id
end
local function repeat_entry(x,y,entry,confirm,confirm_y,dispatch,draw)
  local before=#writes
  assert(tap(x,y,dispatch)==entry)
  draw()
  assert(ui.hit(183,confirm_y)==confirm,'first tap must open confirmation')
  tap(x,y,dispatch)
  draw()
  assert(ui.hit(183,confirm_y)==confirm and ui.hit(56,confirm_y)=='cancel')
  assert(#writes==before and forgets==0,'repeated entry tap submitted a write')
  assert(tap(56,confirm_y,dispatch)=='cancel')
  draw()
  assert(ui.hit(x,y)==entry and #writes==before and forgets==0,'cancel must preserve data')
end
repeat_entry(56,245,'empty','confirm',160,apps.tap,frame)
marks={0,0}
apps.open(false)
apps.tap(1,0)
frame()
repeat_entry(183,225,'trash','confirm',160,apps.tap,frame)
apps.close()

-- Kept edit is discoverable. A tap selects without launching, and Cancel
-- leaves the running app and both folder records alone.
marks,active,writes={1,1},1,{}
apps.open(true)
frame()
assert(tap(182,-21,apps.tap)=='edit')
frame()
assert(tap(40,65,apps.tap)==1)
frame()
assert(tap(120,225,apps.tap)=='trash')
seen={}
frame()
assert(seen['Running app will stop'] and #writes==0)
assert(tap(56,160,apps.tap)=='cancel')
frame()
assert(tap(182,-21,apps.tap)=='done_edit')
frame()
assert(ui.hit(182,-21)=='edit' and active==1 and #writes==0)
apps.close()

-- Inactive selection moves directly and the same grid offers Undo.
apps.open(true)
frame()
apps.tap('edit',0)
apps.tap(2,0)
apps.tap('trash',0)
frame()
assert(#writes==1 and writes[1]==2)
pending,marks[2]=0,2
frame()
frame()
assert(ui.hit(120,225)=='undo' and active==1)
apps.tap('undo',0)
frame()
assert(#writes==2 and writes[2]==2)
pending,marks[2]=0,1
frame()
apps.close()

local function wifi_frame() coroutine.yield() wifi.draw(true) end
wifi.open('saved')
wifi.activate('net:guest')
wifi_frame()
repeat_entry(180,221,'confirm','forget',165,wifi.activate,wifi_frame)
wifi.activate('netBack')
wifi.activate('edit')
wifi.activate('pick:guest')
wifi_frame()
repeat_entry(180,221,'review','forget',165,wifi.activate,wifi_frame)
wifi.close()
