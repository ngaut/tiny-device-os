-- wifi: the shell's Wi-Fi screens, so the badge sets up its own Wi-Fi: the networks it hears (tap one),
-- a keypad for the password (a key holds a few characters: tap it, then the one you want), joining, and
-- the phone hotspot for those who would rather type on a phone. The kernel only scans, keeps and joins
-- (sys('wifi'), 'wifi_scan', 'wifi_join', 'wifi_forget', 'wifi_setup'); everything here is the shell's.
-- Coordinates are the shell's square (240 x 240).
local W = {}

local C = use 'chrome'
local DIM, RED, AMBER, CYAN, WHITE = C.dim, C.danger, C.warn, C.accent, C.ink
local ROWS, JOIN_MS = 4, 25000

local keyboard=use 'keyboard'
local st                                         -- nil: closed; else {screen, ...}
local caption                                    -- the shell's say_caption(text, rgb, ms)
local dirty = true

local function info() local s = sys('wifi') return type(s) == 'table' and s or {} end
local function touch() dirty = true end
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
function W.setup(say) caption = say end
function W.active() return st ~= nil end

function W.close(note)
  if not st then return end
  if st.timer then cancel(st.timer) end
  if st.hotspot then sys('wifi_setup', false) end
  st = nil
  if note and caption then caption(note, CYAN, 4000) end
end

local function network_key(s,n)
  return (n.open and 'open:' or kept(s,n.ssid) and 'saved:' or 'locked:')..n.ssid
end

local function poll()
  if not st then return end
  local s = info()
  local before = st.seen
  st.seen = s
  if st.screen=='list' then
    for i,n in ipairs(s.nearby or {}) do
      local old=(before.nearby or {})[i]
      if not old or network_key(s,n)~=network_key(before,old) or strength(n.rssi)~=strength(old.rssi) then touch() break end
    end
  end
  if st.screen=='saved' then
    for i=1,math.max(#(before.networks or {}),#(s.networks or {})) do
      if (before.networks or {})[i]~=(s.networks or {})[i] then touch() break end
    end
  elseif st.screen=='removing' then
    if s.networks and not kept(s,st.ssid) then st.screen='saved' touch()
    elseif now()-st.since>5000 then st.screen,st.error='detail','Could not forget' touch() end
  elseif st.screen=='editing' then
    if s.edit=='saved' then W.close('Password updated') return end
    if s.edit=='failed' or s.edit=='storage' or now()-st.since>JOIN_MS then
      st.screen='keys'
      st.error=s.edit=='failed' and 'Join failed. Not saved.' or s.edit=='storage' and 'Could not save' or 'Check connection'
      touch()
    end
  elseif st.screen == 'joining' then
    local waited = now() - st.since
    if s.status == 'connected' and s.ssid == st.ssid then W.close('Wi-Fi: ' .. st.ssid) return end
    if waited > JOIN_MS or (waited > 4000 and s.status ~= 'joining') then
      st.screen, st.error = st.open and 'list' or 'keys', 'Could not join. Retry?'
      touch()
    end
  elseif st.screen == 'phone' then
    if not s.setup and now() - st.since > 3000 then W.close('Wi-Fi setup ended') return end
    if s.status == 'connected' and s.ssid ~= st.was then W.close('Wi-Fi: ' .. tostring(s.ssid)) return end
  end
  if not before or before.scanning ~= s.scanning or #(before.nearby or {}) ~= #(s.nearby or {})
     or before.ssid ~= s.ssid or before.status ~= s.status or before.setup ~= s.setup then touch() end
end

function W.open(view)
  if st then return end
  local s = info()
  if s.status == nil then if caption then caption('No Wi-Fi on this badge', DIM, 3000) end return end
  st = {screen = view=='saved' and 'saved' or 'list', parent=view, page = 1, seen = s, was = s.status == 'connected' and s.ssid or nil}
  if view~='saved' then sys('wifi_scan') end
  st.timer = every(500, poll)
  touch()
end

function W.phone()                               -- the hotspot, opened by the shell (left on by a shell before)
  if not st then W.open() end
  if not st then return end
  st.screen, st.hotspot, st.since = 'phone', true, now()
  sys('wifi_setup', true)
  touch()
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
  C.label(2,10,st.error or line,st.error and RED or rgb,16,157,'left')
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
      elseif tag then C.label(198,y+10,tag,DIM,14,46,'right') end
      local bars = strength(n.rssi)
      for b = 1, 3 do gfx.rect(202+b*7,y+24-b*5,5,b*5,b<=bars and CYAN or C.edge) end
    end
  end
  if #nets == 0 then
    C.label(120,91,s.scanning and 'Scanning...' or 'No networks',WHITE,22)
    if not s.scanning then C.label(120,133,'Scan again or use Phone',DIM) end
  end
  for i,label in ipairs(BOTTOM) do
    local title=label=='Close' and st.parent and 'Back' or label
    if pages>1 then C.footer(label,(i-1)*60+2,202,56,38,title,nil,1,1)
    elseif i>1 then C.footer(label,(i-2)*80+2,202,76,38,title,nil,1,1) end
  end
end

local function draw_saved()
  C.ring('Saved networks', st.error or 'Tap to manage')
  local s=st.seen
  local names=s.networks or {}
  if #names==0 then
    C.label(120,65,'No saved networks',WHITE,20,226)
    C.control('nearby',20,110,200,43,'Nearby Wi-Fi',CYAN)
  end
  -- Firmware keeps at most five networks. IDs use the full SSID, never an index.
  for i,name in ipairs(names) do
    local y=(i-1)*39
    C.box(0,y,240,36,C.surface,10)
    C.target(0,y,240,36,'net:'..name)
    C.label(12,y+10,name,WHITE,16,190,'left')
    if s.status=='connected' and name==s.ssid then C.tick(218,y+18,CYAN)
    else C.label(220,y+10,'>',DIM) end
  end
  C.footer('savedBack',60,201,120,39,'Back')
end

local function draw_detail()
  local confirm=st.screen=='confirm'
  C.ring(confirm and 'Forget network?' or 'Saved network')
  local name=st.ssid
  -- Show the full identity before a destructive action, even for wide glyphs.
  for y=0,38,19 do
    local part=C.fit(name,16,232,'')
    C.label(120,y,part,WHITE)
    name=name:sub(#part+1)
    if name=='' then break end
  end
  if confirm then
    C.label(120,79,'Removes this network',DIM)
    C.label(120,101,'and its password.',DIM)
    local current=st.seen.ssid==st.ssid
    if current then C.label(120,137,'Wi-Fi will disconnect',AMBER) end
    C.footer('cancel',0,192,116,46,'Cancel',CYAN,8,2)
    C.footer('forget',124,192,116,46,'Forget',RED,2,8)
  else
    local active=st.seen.status=='connected' and st.seen.ssid==st.ssid
    C.label(120,59,st.error or (active and 'Connected' or 'Saved'),st.error and RED or DIM,16,236)
    C.control('join',0,87,240,42,active and 'Reconnect' or 'Connect',CYAN)
    C.control('password',0,136,240,42,'Change password')
    C.footer('netBack',0,198,116,42,'Back',nil,8,2)
    C.footer('confirm',124,198,116,42,'Forget',RED,2,8)
  end
end

local function draw_joining(full)
  if full then
    C.ring('Wi-Fi',nil)
    C.label(120,31,st.ssid,DIM,16,226)
    C.footer('Close',62,202,116,38,'Close')
  end
  C.progress(st.screen=='editing' and 'Verifying' or st.screen=='removing' and 'Removing' or 'Connecting')
end

local function draw_phone()
  local s, su = st.seen or {}, type((st.seen or {}).setup) == 'table' and st.seen.setup or nil
  C.ring('Phone setup',su and '192.168.4.1' or nil)
  if su then
    C.label(120,46,'On your phone, join',DIM)
    C.label(120,68,su.name,WHITE,32,232)
    C.label(120,108,'password',DIM)
    C.label(120,128,su.password,WHITE,32,232)
    C.label(120,168,'then pick a network',DIM)
  else
    C.label(120,110,'Starting...',DIM)
  end
  local line, rgb = status_line(s)
  C.label(120,4,line,rgb,16,224)
  C.footer('Close',62,202,116,38,'Close')
end

local function draw_page()
  if st.screen=='list' then draw_list()
  elseif st.screen=='saved' then draw_saved()
  elseif st.screen=='detail' or st.screen=='confirm' then draw_detail()
  elseif st.screen=='keys' then keyboard.draw(st,true)
  else draw_phone() end
end

function W.draw(force)
  if not st then return false end
  local busy=st.screen=='joining' or st.screen=='editing' or st.screen=='removing'
  local key="wifi"..st.screen..st.page..(st.group or "")..(st.mode or "")
  local painted=C.render(key,busy and draw_joining or draw_page,force or dirty,busy and 100 or nil)
  dirty=false
  return painted
end

-- ------------------------------------------------------------------ taps
local function join(ssid, password, open)
  st.ssid, st.open, st.error = ssid, open, nil
  if not sys('wifi_join', ssid, password or '') then st.error = 'Badge busy. Try again.' touch() return end
  st.reveal=false
  st.screen, st.since = 'joining', now()
  touch()
end

function W.activate(id)
  if not st or not id then return end
  touch()
  if id=='Close' then W.close() return end
  if st.screen=='saved' then
    st.error=nil
    if id=='savedBack' and not st.from_list then W.close()
    elseif id=='savedBack' or id=='nearby' then
      st.screen='list'
      if id=='nearby' then sys('wifi_scan') end
    elseif id:sub(1,4)=='net:' then
      st.seen=info()
      local name=id:sub(5)
      if name~='' and kept(st.seen,name) then st.ssid,st.screen=name,'detail'
      else st.error='List changed' end
    end
  elseif st.screen=='detail' or st.screen=='confirm' then
    st.seen,st.error=info(),nil
    if not kept(st.seen,st.ssid) then st.screen,st.error='saved','List changed' return end
    if id=='netBack' then st.screen='saved'
    elseif id=='cancel' then st.screen='detail'
    elseif id=='confirm' then st.screen='confirm'
    elseif id=='forget' and st.screen=='confirm' then
      if sys('wifi_forget',st.ssid) then st.screen,st.since='removing',now()
      else st.screen,st.error='detail','Busy. Try again.' end
    elseif id=='join' or id=='password' then
      st.text,st.mode,st.group,st.reveal,st.edit='',1,nil,false,true
      if id=='join' then join(st.ssid,'',false) else st.screen='keys' end
    end
  elseif st.screen=='list' then
    if id=='Saved' then st.screen,st.from_list,st.error='saved',true,nil
    elseif id=='Next' then st.page=st.page+1
    elseif id=='Scan' then st.error=nil sys('wifi_scan')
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
        local ok=sys('wifi_edit',st.ssid,st.text)
        st.reveal=false
        if ok then st.screen,st.since='editing',now()
        else st.error=ok==false and 'Busy. Check network.' or 'Update badge firmware' end
      else join(st.ssid,st.text,false) end
    end
  end
end
function W.tap(x,y)
  W.draw(true)
  W.activate(C.hit(x,y))
end
return W
