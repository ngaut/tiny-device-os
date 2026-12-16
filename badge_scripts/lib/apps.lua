-- apps: the screens of Kept, the Inbox and Trash. What the folders are and which moves are allowed is
-- library.lua's; tile icons are the firmware's pictures (image nodes), drawn as the sandbox makes them.
local C,keyboard,ui,lib=use 'chrome',use 'keyboard',use 'ui',use 'library'
local T=use 'lang'                       -- the words drawn here, in the wearer's language
local A={}
local tabs={'Inbox','Kept','Trash'}
local screen,folder,idx,page,pages,revision,notice,editor
local tiles,selected,labels,job,active
local editing=false
local undo,inbox_count
local prepare_labels
-- Fit the actual title in the tile. Keep the full title in details and
-- give user-assigned names first choice when several labels fit alike.
local function build_labels()
  labels={}
  local order,others={},{}
  for i=1,lib.count() or 0 do
    if lib.folder(i)==3 then labels[i]=false
    else
      local custom=lib.name(i)
      local named=type(custom)=='string' and custom~=''
      local title=named and custom or table.concat(lib.title(i) or {},' ')
      labels[i]={name=title~='' and title or ('App '..i)}
      local group=named and order or others
      group[#group+1]=i
    end
  end
  for _,id in ipairs(others) do order[#order+1]=id end
  local used,next_number={},{}
  local function fit(i,e)
    -- Resolve collisions after fitting to the actual font, across all
    -- pages and folders. A user's label gets first choice of the space.
    -- A name too long at 16 px is shown smaller, down to 13, before it is cut: most were cut
    -- ("Tip Calc...", "Habits ...") that fit whole a little smaller.
    local size=16
    while size>13 and (gfx.measure(e.name,size))>76 do size=size==16 and 14 or 13 end
    local label=C.fit(e.name,size,76)
    local key=label:lower()
    local n=i
    while used[label:lower()] do
      label=C.fit(e.name,size,76,' '..n)
      n=math.max(n+1,next_number[key] or 0)
      next_number[key]=n
    end
    used[label:lower()]=true
    e.short,e.size=label,size
  end
  -- Measuring long names needs several font calls each. Bound that work
  -- when a revision or rename rebuilds the directory on a frame callback.
  local n=0
  prepare_labels=function()
    local stop=math.min(#order,n+(#order<=24 and 24 or 12))
    while n<stop do
      n=n+1
      local id=order[n]
      fit(id,labels[id])
    end
    if n==#order then prepare_labels=nil end
    return n
  end
end
local function show(s,msg)
  screen,notice=s,msg
end
local function grid(focus,msg)
  tiles={}
  inbox_count=0
  for i=1,lib.count() or 0 do
    local state=lib.folder(i)
    if state==0 then inbox_count=inbox_count+1 end
    if state==folder then
      tiles[#tiles+1]=i
      if i==focus then page=(#tiles-1)//6 end
    end
  end
  pages=math.max(1,(#tiles+5)//6)
  page=math.min(page,pages-1)
  show('grid',msg)
end
local function picks()
  local ids={}
  for _,id in ipairs(tiles) do if selected[id] then ids[#ids+1]=id end end
  return ids
end
function A.is_grid() return screen=='grid' end
function A.active() return screen~=nil end
function A.open(kept)
  if screen=='working' then return end
  local current=lib.revision()
  if not labels or revision~=current then build_labels() end
  editing,undo=false,nil
  selected,page,folder,revision={},0,kept and 1 or 0,current
  grid(lib.active())
end
function A.close()
  if screen~='working' then screen=nil end
end
function A.swipe(dx)
  if screen=='grid' then
    page=math.max(0,math.min(pages-1,page+(dx<0 and 1 or -1)))
    show('grid')
  elseif screen=='details' then A.tap(dx<0 and 'next' or 'prev') end
end
local function grid_page()
  local total=#picks()
  local position=pages>1 and ('  '..(page+1)..'/'..pages) or ''
  if folder==1 and #tiles>0 then
    C.ring(nil,nil,true)
    C.wide(true)
    C.label(159,28,editing and T(total..' selected') or (T(notice or 'Tap to run')..position),C.dim,16,127)
    C.wide(false)
    C.text_action(editing and 'done_edit' or 'edit',148,-40,71,36,editing and 'Done' or 'Edit',C.accent,nil,16)
  elseif total==0 then
    local action=notice or (#tiles==0 and 'Apps' or 'Tap to select')
    C.ring(T(action)..position,nil,true)
  else C.ring(nil,nil,true) end
  C.tiles(tabs,folder,inbox_count)
  for slot=0,5 do
    local id=tiles[page*6+slot+1]
    if id then C.tile(slot,id,selected[id],id==active,labels[id].short,folder==1 and lib.update(id),labels[id].size) end
  end
  if #tiles==0 then
    C.symbol(82,'apps')
    C.label(120,118,T(({'Inbox empty','No kept apps','Trash is empty'})[folder+1]),C.ink,25)
    if folder==1 then C.control('tab1',45,156,150,37,'Open Inbox',C.accent)
    else C.label(120,153,T'Choose another folder',C.dim) end
  end
  if undo then
    C.footer('undo',44,207,152,36,'Undo move',C.accent,6,6)
  elseif editing and total>0 then
    C.footer('trash',44,207,152,36,selected[active] and 'Move to Trash' or 'Trash selection',C.danger,6,6)
  elseif total>0 then
    C.selection(total,position,folder==2)
  else C.pager(page,pages,folder==2 and #tiles>0,folder==1 and (active or 0)>0) end
end
local function begin(ids,op,value,confirm)
  job={ids=ids,op=op,value=value,done=0}
  show(confirm and 'confirm' or 'working')
end

local function verb()
  if job.op=='run' then return 'Opened' end
  if job.op=='apply' then return 'Applied' end
  if job.op=='discard' then return 'Discarded' end
  if job.op=='rename' then return 'Renamed' end
  if job.value==lib.GONE then return 'Deleted' end
  if job.value==lib.TRASH then return 'Trashed' end
  if job.value==lib.INBOX then return 'Moved to Inbox' end
  return folder==2 and 'Restored' or 'Kept'
end

local function result_text()
  return verb()..' '..job.done..' of '..#job.ids
end

local function reload_catalog(current,report)
  editing,undo=false,nil
  revision,selected,idx=current,{},nil
  build_labels()
  grid(nil,'Apps updated')
  if report then show('outcome') else job=nil end
end

-- Consume the native acknowledgement before reconciling a new catalog.
-- Slot numbers from the old revision must never start another write.
local function advance_job(current)
  local id=job.ids[job.done+1]
  if job.wait then
    local pending=lib.pending()
    if pending and pending>0 then return end
    job.wait=false
    if pending==0 then
      job.done=job.done+1
      selected[id]=nil
      if job.op=='apply' then
        labels,screen,job=nil,nil,nil
        return
      elseif job.op=='discard' then
        reload_catalog(current,false)
        grid(id,'Update discarded')
        return
      end
    elseif current==revision then
      show('failed')
      return
    end
  end
  if current~=revision then
    reload_catalog(current,true)
  elseif job.done<#job.ids then
    local target=job.ids[job.done+1]
    local op=job.op
    if op=='move' and target==job.stops and lib.active()==target then op='stop_trash' end
    if lib.start(op,target,job.value) then job.wait=true
    else show('failed') end
  elseif job.op=='run' then screen=nil
  elseif job.op=='rename' then build_labels() show('details','Name saved')
  elseif job.quick then
    undo,editing=job.ids,false
    grid(nil,'Moved to Trash')
  elseif job.value==lib.TRASH then editing=false show('removed')
  else grid(nil,verb()..' '..job.done) end
end

function A.update()
  if not screen then return end
  local current=lib.revision()
  if screen=='working' then
    advance_job(current)
  elseif current~=revision then
    reload_catalog(current,screen=='failed' or screen=='confirm' or screen=='outcome')
  end
end

local function details()
  local running=active==idx
  local paused=lib.paused(idx)
  C.back('grid',tabs[folder+1])
  local update=folder==1 and lib.update(idx)
  local status=notice or (update and 'Update ready') or (running and 'Running') or (paused and 'Startup paused')
  local name=labels[idx].name
  C.label(120,status and 36 or 49,name,C.ink,28,238)
  if status then C.label(120,70,T(status),C.warn,18,234) end
  local main=folder==0 and 'Keep' or folder==2 and 'Restore' or
             update and 'Apply & open' or running and 'Resume' or paused and 'Retry' or 'Run'
  C.pill(folder==1 and 'run' or 'keep',20,104,200,48,main,C.accent,nil,6,24)
  if update then
    C.text_action('discard',24,162,192,62,'Discard update',C.ink,nil,22)
    return
  end
  C.text_action('more',0,162,116,62,'More',C.ink,{left=8,bottom=16},22)
  C.rect(120,181,1,22,C.edge)
  C.text_action(folder==2 and 'inbox' or 'trash',124,162,116,62,folder==2 and 'To Inbox' or 'Remove',
    folder==2 and C.ink or C.danger,{right=8,bottom=16},22)
end
local function more()
  C.back('details',labels[idx].name)
  local move=folder==1 and active~=idx
  local y=move and 37 or 54
  C.row('preview',y,'Preview')
  if move then C.row('inbox',y+49,'Move to Inbox') end
  C.row('rename',y+(move and 98 or 49),'Rename')
  C.row('info',y+(move and 147 or 98),'App info',true)
end
local function info()
  C.back('more','More')
  local name=labels[idx].name
  local first=C.fit(name,22,238,'')
  if first==name then C.label(120,48,name,C.ink,22)
  else
    C.label(120,33,first,C.ink,22)
    C.label(120,58,name:sub(#first+1),C.ink,22,238)
  end
  for i,line in ipairs(lib.title(idx) or {}) do
    C.label(120,94+(i-1)*22,line,C.ink,16,238)
  end
  local hash=lib.id(idx)
  C.label(120,187,T('App '..idx)..(type(hash)=='string' and ('  '..hash:sub(1,8)) or ''),C.dim,18)
end
-- Extend toward the rim only. Each target covers the visible button and
-- a margin for off-center contacts, leaving an 8px inactive center gap.
local function dialog_button(id,x,y,height,label,color)
  local top=(height-44)//2
  C.pill(id,x+4,y+top,108,44,label,color,nil,
    {left=x==0 and 12 or 4,right=x==0 and 4 or 12,top=top,bottom=height-44-top},id=='view' and 18 or 20)
end
local function dialog()
  local empty=job.value==lib.GONE and job.op=='move'
  local left=#job.ids-job.done
  local failed=screen=='failed'
  if screen=='outcome' then
    C.label(120,45,T'Apps updated',C.ink,24)
    C.label(120,90,T(result_text()),C.accent,20,234)
    C.label(120,124,T(left>0 and 'Review remaining apps' or 'Complete'),C.dim,16,232)
    C.control('grid',50,184,140,44,left>0 and 'Review apps' or 'Done',C.accent)
    return
  end
  if screen=='removed' then
    C.symbol(36,'ok')
    C.label(120,69,T'Moved to Trash',C.ink,25)
    C.label(120,102,#job.ids==1 and labels[job.ids[1]].short or T(#job.ids..' apps'))
    dialog_button('grid',0,132,84,'Done',C.accent)
    dialog_button('view',124,132,84,'View Trash')
    return
  end
  local noun=left..(left==1 and ' app' or ' apps')
  if failed then
    local title=job.single and 14 or 45
    C.label(120,title,T'Action failed',C.ink,25)
    C.label(120,title+34,T(result_text()),C.dim,16,232)
  elseif empty then
    C.label(120,18,T'Empty Trash?',C.ink,25)
    C.label(120,54,T(noun..' to delete'))
    C.label(120,78,T'Cannot restore on badge',C.warn)
    C.label(120,99,T'Badge copies only',C.dim)
  elseif job.single then
    C.label(120,12,labels[job.ids[1]].name,C.dim,20,232)
    C.label(120,44,T(job.op=='stop_trash' and 'Stop this app?' or 'Move to Trash?'),C.ink,26,238)
    C.label(120,177,T'Restore later from Trash',C.dim,18,236)
  else
    C.label(120,54,T('Remove '..noun..'?'),C.ink,25,238)
    C.label(120,88,T(job.stops and 'Running app will stop' or 'Restore later from Trash'),C.dim)
  end
  -- Stop the touch areas above the previous Remove row (details 161,
  -- grid 206) so a repeated tap cannot confirm.
  local y=job.single and 74 or empty and 123 or 112
  local height=(job.single and 156 or 196)-y
  dialog_button('cancel',0,y,height,failed and 'Back' or 'Cancel')
  dialog_button('confirm',124,y,height,failed and 'Retry' or empty and 'Empty' or 'To Trash',C.danger)
end
-- Keep keyboard input out of the log.
function A.trace_dialog(p,x,y)
  if screen=='grid' and p.y0>=201 then
    print('Apps: footer',p.x0,p.y0,x,y,not p.id and 'no target' or p.cancel and 'cancelled' or p.drag and 'drag' or p.id)
  elseif (screen=='grid' or screen=='details') and (not p.id or p.cancel) then
    print('Apps: miss',screen,folder,p.x0,p.y0,x,y)
  end
  if screen~='confirm' and screen~='failed' and screen~='removed' then return end
  print('Apps: dialog',screen,job.single and 'details' or 'grid',p.x0,p.y0,x,y,
        p.cancel and 'cancelled' or p.drag and 'drag' or p.id or 'miss')
end
local function preview_page()
  C.target(-60,-60,360,360,'details')
  C.add(ui.icon{x=0,y=0,w=360,h=360,key='preview'})      -- the whole screen: a dark app is no square on ours
end
local function app_page()
  if screen=='working' then C.progress(job.op=='run' and 'Opening app' or 'Saving',job.done,#job.ids)
  elseif screen=='details' then details()
  elseif screen=='more' then more()
  elseif screen=='info' then info()
  elseif screen=='rename' then keyboard.draw(editor,false)
  else dialog() end
end
-- What Kept shows now (chrome's nodes), or nil when it is closed.
function A.view()
  if not screen then return nil end
  if prepare_labels then
    local done=prepare_labels()
    if prepare_labels then return C.build(C.progress,'Loading apps',done,#labels) end
  end
  if screen=='grid' or screen=='details' or screen=='more' then active=lib.active() end
  if screen=='grid' then return C.build(grid_page) end
  if screen=='preview' then return C.build(preview_page) end
  return C.build(app_page)
end
-- Work under way: the shell keeps its frames coming.
function A.fast() return prepare_labels~=nil or screen=='working' end
local function launch()
  if lib.active()==idx then screen=nil
  else begin({idx},'run',nil,false) end
end
function A.tap(id,held)
  if revision~=lib.revision() then return end
  if id=='undo' and undo then
    for _,slot in ipairs(undo) do
      if lib.folder(slot)~=2 then undo=nil grid(nil,'Apps updated') return end
    end
    begin(undo,'move',lib.KEPT)
    undo=nil
    return
  end
  undo=nil
  if screen=='rename' then
    local action=keyboard.tap(editor,id,false)
    if action=='back' then show('details')
    elseif action=='submit' then
      local value=editor.text:match('^%s*(.-)%s*$')
      if value=='' then editor.error='Enter a name'
      else begin({idx},'rename',value) end
    end
  elseif type(id)=='number' then
    idx=id
    if editing then selected[id]=not selected[id] show('grid')
    elseif held>=500 then print('Apps: details',idx,lib.active()==idx and 'running' or 'stopped') show('details')
    elseif folder==1 and lib.update(idx) then show('details')
    elseif folder==1 then launch()
    else selected[id]=not selected[id] show('grid') end
  elseif id=='edit' or id=='done_edit' then
    editing=id=='edit'
    for _,i in ipairs(tiles) do selected[i]=nil end
    show('grid')
  elseif id:match('^tab') then
    if editing then for _,i in ipairs(tiles) do selected[i]=nil end end
    editing=false
    folder,page=tonumber(id:sub(4))-1,0
    grid(lib.active())
  elseif id=='close' then A.close()
  elseif id=='grid' then grid(screen=='details' and idx or nil)
  elseif id=='clear' then for _,i in ipairs(tiles) do selected[i]=nil end show('grid')
  elseif id=='preview' then
    if lib.preview(idx) then show('preview') else show('details','No visual preview') end
  elseif id=='details' or id=='more' or id=='info' then show(id)
  elseif id=='rename' then
    local value=lib.name(idx)
    editor={mode=1,text=type(value)=='string' and value or ''}
    show('rename')
  elseif id=='discard' then begin({idx},'discard')
  elseif id=='run' then
    if lib.update(idx) then begin({idx},'apply') else launch() end
  elseif id=='prev' or id=='next' then
    local step=id=='next' and 1 or -1
    if screen=='grid' then A.swipe(-step)
    else
      for k,v in ipairs(tiles) do
        if v==idx then idx=tiles[(k-1+step)%#tiles+1] break end
      end
      show('details')
    end
  elseif id=='view' then folder=2 grid(job.ids[#job.ids])
  elseif id=='cancel' then
    if job.single then show('details') else grid() end
  elseif id=='confirm' then
    -- A failed folder write may have stopped the session already.
    if job.op=='stop_trash' and lib.active()~=idx then job.op='move' end
    show('working')
  elseif id=='empty' then
    begin(tiles,'move',lib.GONE,true)
    print('Apps: awaiting Empty Trash confirmation')
  elseif id=='keep' or id=='inbox' or id=='trash' then
    local single=screen=='details' or screen=='more'
    local stop=single and id=='trash' and lib.active()==idx
    local quick=editing and folder==1 and id=='trash' and not selected[lib.active()]
    begin(single and {idx} or picks(),stop and 'stop_trash' or 'move',({keep=lib.KEPT,inbox=lib.INBOX,trash=lib.TRASH})[id],id=='trash' and not quick)
    job.single,job.quick=single,quick
    local running=lib.active()
    job.stops=not quick and editing and id=='trash' and selected[running] and running
    if id=='trash' then print('Apps: awaiting Trash confirmation') end
  end
end
return A
