-- wifi: the shell's Wi-Fi screens, so the badge sets up its own Wi-Fi: the networks it hears (tap one),
-- a keypad for the password (a key holds a few characters: tap it, then the one you want), joining, and
-- the phone hotspot for those who would rather type on a phone. The kernel only scans, keeps and joins
-- (rt.sys('wifi'), 'wifi_scan', 'wifi_join', 'wifi_forget', 'wifi_setup'); everything here is the shell's.
-- Coordinates are the shell's square (240 x 240).
local _, rt = ...
local W = {}

local C = use 'chrome'
local T = use 'lang'                       -- the words drawn here, in the wearer's language
local DIM, RED, AMBER, CYAN, WHITE = C.dim, C.danger, C.warn, C.accent, C.ink
local ROWS, JOIN_MS = 4, 25000

local keyboard=use 'keyboard'
local st                                         -- nil: closed; else {screen, ...}
local captions = use 'captions'                  -- the shell's lines of text

local function info() local s = rt.sys('wifi') return type(s) == 'table' and s or {} end
local function strength(rssi)
  rssi=rssi or -100
  return rssi > -60 and 3 or rssi > -72 and 2 or 1
end

local function kept(s, ssid)
  for _, n in ipairs(type(s.networks) == 'table' and s.networks or {}) do if n == ssid then return true end end
  return false
end

local function status_line(s)
  if s.status == 'connected' then return 'On ' .. (s.ssid or ''), CYAN end
  if s.status == 'joining' then return 'Joining ' .. (s.ssid or ''), AMBER end
  return 'Not connected', DIM
end

-- ------------------------------------------------------------------ opening and closing
function W.active() return st ~= nil end
-- Work under way that the wearer is waiting on: a join, a password check, a forget, the phone hotspot.
-- It keeps the screen awake; an open list or keypad left alone rests like any panel.
function W.busy()
  return st ~= nil and (st.screen == 'joining' or st.screen == 'editing' or st.screen == 'removing' or st.screen == 'phone')
end

function W.close(note)
  if not st then return end
  if st.timer then rt.cancel(st.timer) end
  if st.hotspot then rt.sys('wifi_setup', false) end
  st = nil
  if note then captions.say(T(note), CYAN, 4000) end
end

local function network_key(s,n)
  return (n.open and 'open:' or kept(s,n.ssid) and 'saved:' or 'locked:')..n.ssid
end

-- Scan results are partial. Absence never invalidates a password.
local function in_use(s,name)
  return s.ssid==name and (s.status=='connected' or s.status=='joining')
end
local function availability(s,name)
  if in_use(s,name) then
    return s.status=='connected' and 'Connected' or 'Joining',CYAN
  end
  if s.scanning then return 'Scanning',DIM end
  if not s.nearby then return 'Saved',DIM end
  for _,n in ipairs(s.nearby) do
    if n.ssid==name then return 'Nearby',WHITE end
  end
  return 'Not seen',DIM
end
local function saved_list(note)
  st.screen,st.error,st.note='saved',nil,note
  st.selected,st.review=nil,nil
end
local function choices()
  local ids={}
  for _,name in ipairs(st.seen.networks or {}) do
    if st.selected[name] then ids[#ids+1]=name end
  end
  return ids
end

-- Freeze the exact identities at review. Never look up a selected row number
-- after a refresh. Only the single-network flow may disconnect current Wi-Fi.
local function review(names,single)
  local pages={{}}
  for _,name in ipairs(names) do
    local parts={}
    local rest=name
    while rest~='' do
      local part=C.fit(rest,16,218,'')
      if part=='' then saved_list('Check network name') return end
      parts[#parts+1]=part
      rest=rest:sub(#part+1)
    end
    local page=pages[#pages]
    if #page+#parts>5 then page={} pages[#pages+1]=page end
    for j,part in ipairs(parts) do page[#page+1]={part,j==1} end
  end
  st.review={names=names,single=single,current=single and in_use(st.seen,names[1]),
             pages=pages,page=1,index=1}
  st.screen='confirm'
end

local function stop_forgetting(why)
  local done=st.review.index-1
  saved_list(done>0 and ('Forgot '..done..'. '..why) or why)
end
local function forget_next(s)
  local r=st.review
  if r.index>#r.names then
    saved_list(#r.names==1 and 'Network forgotten' or 'Forgot '..#r.names..' networks')
    return
  end
  -- Recheck the entire remaining batch, including before the first write.
  for i=r.index,#r.names do
    local name=r.names[i]
    if not kept(s,name) or (in_use(s,name) and not r.current) then
      stop_forgetting('List changed')
      return
    end
  end
  st.ssid=r.names[r.index]
  if not rt.sys('wifi_forget',st.ssid) then stop_forgetting('Busy') return end
  st.screen,st.since='removing',now()
end

local function poll()
  if not st then return end
  local s = info()
  st.seen = s
  if st.screen=='saved' or st.screen=='manage' or st.screen=='detail' then
    if st.selected then
      for name in pairs(st.selected) do
        if in_use(s,name) or not kept(s,name) then
          saved_list('List changed')
          return
        end
      end
    end
    if st.screen=='detail' and not kept(s,st.ssid) then saved_list('List changed') end
  elseif st.screen=='removing' then
    -- The firmware publishes the new list only after a successful write.
    if s.networks and not kept(s,st.ssid) then
      st.review.index=st.review.index+1
      forget_next(s)
    elseif now()-st.since>5000 then stop_forgetting('Timed out') end
  elseif st.screen=='editing' then
    if s.edit=='saved' then W.close('Password updated') return end
    if s.edit=='failed' or s.edit=='storage' or now()-st.since>JOIN_MS then
      st.screen='keys'
      st.error=s.edit=='failed' and 'Join failed. Not saved.' or s.edit=='storage' and 'Could not save' or 'Check connection'
    end
  elseif st.screen == 'joining' then
    local waited = now() - st.since
    if s.status == 'connected' and s.ssid == st.ssid then W.close('Wi-Fi: ' .. st.ssid) return end
    if waited > JOIN_MS or (waited > 4000 and s.status ~= 'joining') then
      st.screen, st.error = st.open and 'list' or 'keys', 'Could not join. Retry?'
    end
  elseif st.screen == 'phone' then
    if not s.setup and now() - st.since > 3000 then W.close('Wi-Fi setup ended') return end
    if s.status == 'connected' and s.ssid ~= st.was then W.close('Wi-Fi: ' .. tostring(s.ssid)) return end
  end
end

function W.open(view)
  if st then return end
  local s = info()
  if s.status == nil then captions.say(T'No Wi-Fi on this badge', DIM, 3000) return end
  st = {screen = view=='saved' and 'saved' or 'list', parent=view, page = 1, seen = s, was = s.status == 'connected' and s.ssid or nil}
  if not s.scanning then rt.sys('wifi_scan') end
  st.timer = rt.every(500, poll)
end

function W.phone()                               -- the hotspot, opened by the shell (left on by a shell before)
  if not st then W.open() end
  if not st then return end
  st.screen, st.hotspot, st.since = 'phone', true, now()
  rt.sys('wifi_setup', true)
end

-- ------------------------------------------------------------------ drawing
local BOTTOM={'Next','Scan','Phone','Close'}

local function draw_list()
  local s = st.seen or {}
  local line, rgb = status_line(s)
  local nets = s.nearby or {}
  local pages = math.max(1, (#nets + ROWS - 1) // ROWS)
  st.paged=pages>1
  if st.page > pages then st.page = 1 end
  C.ring('Wi-Fi   '..st.page..'/'..pages,s.scanning and 'Scanning...' or 'Tap a network')
  C.label(2,10,T(st.error or line),st.error and RED or rgb,16,157,'left')
  C.control('Saved',164,0,76,37,'Saved')
  st.rows={}
  for i = 1, ROWS do
    local n = nets[(st.page - 1) * ROWS + i]
    if n then
      local y = 44 + (i - 1) * 38
      local key=network_key(s,n)
      st.rows[key]=(st.page-1)*ROWS+i
      C.target(0,y,240,35,key)
      C.box(0,y,240,35,C.surface,10)
      local active=s.status=='connected' and s.ssid==n.ssid
      local tag=n.open and 'Open' or kept(s,n.ssid) and 'Saved'
      C.label(10,y+9,n.ssid,active and CYAN or WHITE,16,(tag or active) and 138 or 186,'left')
      if active then C.tick(185,y+18,CYAN)
      elseif tag then C.label(198,y+10,T(tag),DIM,14,46,'right') end
      local bars = strength(n.rssi)
      for b = 1, 3 do C.rect(202+b*7,y+24-b*5,5,b*5,b<=bars and CYAN or C.edge) end
    end
  end
  if #nets == 0 then
    C.label(120,91,T(s.scanning and 'Scanning...' or 'No networks'),WHITE,22)
    if not s.scanning then C.label(120,133,T'Scan again or use Phone',DIM) end
  end
  for i,label in ipairs(BOTTOM) do
    local title=label=='Close' and st.parent and 'Back' or label
    if pages>1 then C.footer(label,(i-1)*60+2,202,56,38,title,nil,1,1)
    elseif i>1 then C.footer(label,(i-2)*80+2,202,76,38,title,nil,1,1) end
  end
end

local function draw_saved()
  local s=st.seen
  local names=s.networks or {}
  local edit=st.screen=='manage'
  local total=edit and #choices() or 0
  local hint=edit and (total>0 and total..' selected' or 'Tap to select') or 'Tap for details'
  C.ring(edit and 'Select networks' or 'Saved networks',st.note or ((edit or #names>1) and hint or nil))
  if #names==0 then
    C.label(120,65,T'No saved networks',WHITE,20,226)
    C.control('nearby',20,110,200,43,'Nearby Wi-Fi',CYAN)
    C.footer('savedBack',60,201,120,39,'Back')
    return
  end
  if #names==1 and not edit then
    local name=names[1]
    local status,color=availability(s,name)
    C.target(-6,0,252,186,'net:'..name)
    C.box(0,12,240,160,C.surface,22)
    C.label(120,35,T(status),color,16)
    C.label(120,67,name,WHITE,22,218)
    C.label(120,124,T'Manage',CYAN,18)
    C.footer('savedBack',0,201,116,39,'Back',nil,8,2)
    C.footer('nearby',124,201,116,39,'Nearby',CYAN,2,8)
    return
  end
  local compact=#names>3
  local h=compact and 39 or 62
  for i,name in ipairs(names) do
    local y=(i-1)*h
    local active=in_use(s,name)
    local status,color=availability(s,name)
    local selected=edit and st.selected[name]
    local left=edit and 30 or 10
    C.target(-6,y,252,h,(edit and 'pick:' or 'net:')..name)
    if edit and not active then
      C.box(4,y+h//2-10,20,20,selected and CYAN or C.edge,10)
      if selected then C.tick(14,y+h//2,C.bg)
      else C.box(6,y+h//2-8,16,16,C.bg,8) end
    end
    C.label(left,y+(compact and 10 or 8),name,selected and CYAN or WHITE,
            compact and 16 or 20,(compact and 151 or 232)-left,'left')
    if compact then C.label(235,y+11,T(status),color,14,78,'right')
    else C.label(left,y+34,T(status),color,16,204,'left') end
    if i<#names then C.rect(left,y+h-1,234-left,1,C.edge) end
  end
  if edit then
    C.footer('exitEdit',0,201,116,39,'Cancel',nil,8,2)
    C.footer(total>0 and 'review' or nil,124,201,116,39,
             total>0 and 'Review '..total or 'Review',total>0 and CYAN or DIM,2,8)
  else
    C.footer('savedBack',0,201,116,39,'Back',nil,8,2)
    C.footer('edit',124,201,116,39,'Edit',CYAN,2,8)
  end
end

local function draw_confirm()
  local r=st.review
  local count=#r.names
  local page=r.pages[r.page]
  C.ring(count==1 and 'Forget network?' or 'Forget '..count..' networks?',
         #r.pages>1 and ('Page '..r.page..' of '..#r.pages) or nil)
  local y=(5-#page)*10
  for _,row in ipairs(page) do
    if count>1 and row[2] then C.box(5,y+8,4,4,DIM,2) end
    C.label(count>1 and 17 or 120,y,row[1],WHITE,16,nil,count>1 and 'left' or 'center')
    y=y+20
  end
  C.label(120,r.current and 91 or 109,T(count==1 and 'Password will be erased' or 'Passwords will be erased'),DIM)
  if r.current then C.label(120,115,T'Wi-Fi will disconnect',AMBER) end
  -- No overlap with either entry button, including its touch margins.
  if r.page<#r.pages then
    C.footer('cancel',0,201,116,39,'Cancel',nil,8,2)
    C.footer('nextReview',124,201,116,39,'Next',CYAN,2,8)
  else
    C.pill('cancel',0,144,116,42,'Cancel',CYAN,C.surface,4,18)
    C.pill('forget',124,144,116,42,'Forget',RED,nil,4,18)
  end
end

local function draw_detail()
  C.ring('Saved network')
  local name=st.ssid
  for y=0,38,19 do
    local part=C.fit(name,16,232,'')
    C.label(120,y,part,WHITE)
    name=name:sub(#part+1)
    if name=='' then break end
  end
  local status,color=availability(st.seen,st.ssid)
  if in_use(st.seen,st.ssid) then
    C.label(120,77,T(status),CYAN,22)
  else
    C.label(120,59,T(st.error or (status=='Not seen' and 'Not seen in last scan' or status)),
            st.error and RED or color,16,236)
    C.control('join',0,87,240,42,status=='Not seen' and 'Try anyway' or 'Connect',CYAN)
  end
  C.control('password',0,136,240,42,'Change password')
  C.footer('netBack',0,198,116,42,'Back',nil,8,2)
  C.footer('confirm',124,198,116,42,'Forget',RED,2,8)
end

local function draw_joining()
  C.ring('Wi-Fi',nil)
  C.label(120,31,st.ssid,DIM,16,226)
  if st.screen~='removing' then C.footer('Close',62,202,116,38,'Close') end
  if st.screen=='removing' then C.progress('Forgetting',st.review.index-1,#st.review.names)
  else C.progress(st.screen=='editing' and 'Verifying' or 'Connecting') end
end

local function draw_phone()
  local s, su = st.seen or {}, type((st.seen or {}).setup) == 'table' and st.seen.setup or nil
  C.ring('Phone setup',su and '192.168.4.1' or nil)
  if su then
    C.label(120,46,T'On your phone, join',DIM)
    C.label(120,68,su.name,WHITE,32,232)
    C.label(120,108,T'password',DIM)
    C.label(120,128,su.password,WHITE,32,232)
    C.label(120,168,T'then pick a network',DIM)
  else
    C.label(120,110,T'Starting...',DIM)
  end
  local line, rgb = status_line(s)
  C.label(120,4,T(line),rgb,16,224)
  C.footer('Close',62,202,116,38,'Close')
end

local function draw_page()
  if st.screen=='list' then draw_list()
  elseif st.screen=='saved' or st.screen=='manage' then draw_saved()
  elseif st.screen=='confirm' then draw_confirm()
  elseif st.screen=='detail' then draw_detail()
  elseif st.screen=='keys' then keyboard.draw(st,true)
  else draw_phone() end
end

-- What the Wi-Fi screens show now (chrome's nodes), or nil when they are closed.
function W.view()
  if not st then return nil end
  local busy=st.screen=='joining' or st.screen=='editing' or st.screen=='removing'
  return C.build(busy and draw_joining or draw_page)
end

-- ------------------------------------------------------------------ taps
local function join(ssid, password, open)
  st.ssid, st.open, st.error = ssid, open, nil
  if not rt.sys('wifi_join', ssid, password or '') then st.error = 'Badge busy. Try again.' return end
  st.reveal=false
  st.screen, st.since = 'joining', now()
end

function W.activate(id)
  if not st or not id then return end
  if id=='Close' then W.close() return end
  if st.screen=='saved' or st.screen=='manage' then
    st.error,st.note=nil,nil
    local s=info()
    st.seen=s
    if id=='savedBack' and not st.from_list then W.close()
    elseif id=='savedBack' or id=='nearby' then
      st.screen='list'
      if id=='nearby' then rt.sys('wifi_scan') end
    elseif id=='edit' then st.screen,st.selected='manage',{}
    elseif id=='exitEdit' then saved_list()
    elseif id=='review' and st.selected then
      for name in pairs(st.selected) do
        if not kept(s,name) or in_use(s,name) then saved_list('List changed') return end
      end
      local ids=choices()
      if #ids>0 then review(ids,false) end
    elseif id:sub(1,5)=='pick:' and st.selected then
      local name=id:sub(6)
      if not kept(s,name) then saved_list('List changed')
      elseif in_use(s,name) then st.note='In use. Open details.'
      else st.selected[name]=not st.selected[name] or nil end
    elseif id:sub(1,4)=='net:' then
      local name=id:sub(5)
      if name~='' and kept(s,name) then st.ssid,st.screen=name,'detail'
      else saved_list('List changed') end
    end
  elseif st.screen=='confirm' then
    local r=st.review
    if id=='cancel' then st.screen=r.single and 'detail' or 'manage' st.review=nil
    elseif id=='nextReview' and r.page<#r.pages then r.page=r.page+1
    elseif id=='forget' and r.page==#r.pages then
      st.seen=info()
      forget_next(st.seen)
    end
  elseif st.screen=='detail' then
    st.seen,st.error=info(),nil
    if not kept(st.seen,st.ssid) then saved_list('List changed') return end
    if id=='netBack' then saved_list()
    elseif id=='confirm' then review({st.ssid},true)
    elseif id=='join' or id=='password' then
      st.text,st.mode,st.group,st.reveal,st.edit='',1,nil,false,true
      if id=='join' then join(st.ssid,'',false) else st.screen='keys' end
    end
  elseif st.screen=='list' then
    if id=='Saved' then st.screen,st.from_list,st.error='saved',true,nil
    elseif id=='Next' then st.page=st.page+1
    elseif id=='Scan' then st.error=nil rt.sys('wifi_scan')
    elseif id=='Phone' then W.phone()
    else
      -- Resolve by the rendered row's full identity, including security mode.
      local s=info()
      local n
      for _,candidate in ipairs(s.nearby or {}) do
        if network_key(s,candidate)==id then n=candidate break end
      end
      st.seen=s
      if not n or network_key(s,n)~=id then st.error='List changed. Tap again.' return end
      st.text,st.mode,st.group,st.error,st.reveal='',1,nil,nil,false
      st.edit=kept(s,n.ssid)
      st.from_list=true
      if n.open or st.edit then join(n.ssid,'',n.open)
      else st.screen,st.ssid='keys',n.ssid end
    end
  elseif st.screen=='keys' then
    local action=keyboard.tap(st,id,true)
    if action=='back' then
      st.text,st.reveal='',false
      st.screen=st.edit and 'detail' or 'list'
    elseif action=='submit' then
      if #st.text<8 then st.error='Use at least 8 characters'
      elseif st.edit then
        local ok=rt.sys('wifi_edit',st.ssid,st.text)
        st.reveal=false
        if ok then st.screen,st.since='editing',now()
        else st.error='Busy. Check network.' end
      else join(st.ssid,st.text,false) end
    end
  end
end
return W
