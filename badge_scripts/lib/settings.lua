local C=use 'chrome'
local S={}
local CYAN,AMBER,RED,DIM,WHITE=C.accent,C.warn,C.danger,C.dim,C.ink
local link,detail,screen='finding','',nil
local function text_line(t,y,color) C.label(120,y,t,color,16,238) end
local endpoint, route, stage, failure = '', 'Jarvis', 'Finding Jarvis', nil
local since, requests = now(), 0
local parents,notice,notice_end={},nil,0
local function elapsed()
  return math.max(0,(now()-since)//1000)..'s'
end
local function wifi_stage(net)
  if net.waiting_ip then return 'Getting IP address' end
  if net.status=='joining' then return 'Joining Wi-Fi' end
  return net.problem or (net.status=='searching' and 'Finding Wi-Fi') or 'no Wi-Fi'
end
local function update_link(previous)
  local net=sys('wifi') or {}
  if link=='connecting' or link=='online' or link=='finding' then
    endpoint=detail
  end
  if endpoint=='' then endpoint=net.jarvis or '' end
  route=endpoint:sub(1,4)=='usb:' and 'Cloud via USB' or endpoint=='usb' and 'USB' or
    (net.jarvis and net.jarvis~='' and endpoint==net.jarvis and 'Cloud' or 'LAN')
  if previous~=link then since=now() end
  if link=='pairing' then
    if previous~=link then requests=requests+1 end
    stage=detail=='approval' and (route..' wants approval') or (route..': waiting for key')
  elseif link=='offline' then
    stage=detail=='no Wi-Fi' and wifi_stage(net)
      or detail:find('does not know',1,true) and 'Badge not registered'
      or detail:find('pretends',1,true) and 'Server key mismatch'
      or detail:find('took over',1,true) and 'Session replaced'
      or detail=='Jarvis not found on this network' and 'No LAN server found'
      or detail~='' and detail or 'Offline'
    if detail~='no Wi-Fi' then failure=stage else failure=net.problem end
  elseif link=='online' then stage=route..' online' failure=nil
  elseif link=='finding' and route=='LAN' then stage='Searching LAN'
  else stage='Connecting to '..route end
  if screen=='quick' or screen=='connection' then C.refresh(screen) end
end

local function connection_panel()
  local net=sys('wifi') or {}
  local host=endpoint~='' and endpoint or net.jarvis or ''
  local color=link=='online' and CYAN or link=='offline' and RED or AMBER
  local waiting=link=='offline' and detail=='no Wi-Fi'
  if waiting and net.status=='joining' then color=AMBER end
  local title=waiting and wifi_stage(net) or stage
  local needs_pair=stage=='Badge not registered'
  local full=C.layout(link=='offline',needs_pair,#parents)
  if C.changed('status',route,title,color,stage,link,detail,failure,net.status,net.problem,net.ssid,host) and not full then
    gfx.clear(C.bg)
    full=true
  end
  local progress=link=='pairing' and ('Request '..requests..' / '..elapsed())
    or (link=='offline' and 'Retrying / ' or 'Connected / ')..elapsed()
  if link=='finding' or link=='connecting' then progress='Waiting / '..elapsed() end
  if needs_pair then progress='Saved key rejected'
  elseif waiting and net.status=='off' then progress='No saved networks'
  elseif waiting and net.retry_ms then progress=(net.status=='not here' and 'Next scan in ' or 'Next try in ')..math.ceil(net.retry_ms/1000)..'s'
  elseif waiting and net.status=='joining' then progress='Waiting / '..elapsed() end
  progress=notice and now()<notice_end and notice or progress
  if C.region('progress',0,24,240,23,progress) or full then C.label(120,25,progress,DIM,16,236) end
  if not full then return end
  C.ring(route..' connection','Swipe up to close')
  C.label(120,0,title,color,18,240)
  C.box(0,51,240,87,C.surface)
  C.label(120,57,'Wi-Fi '..(net.status or 'unknown'),WHITE)
  C.label(120,78,net.ssid,DIM,16,220)
  if host=='' then host='Local discovery' end
  local cut=host:sub(1,25):match('.*()%.')
  if gfx.text(0,-400,host,0,15)>222 then
    cut=cut or 23
    C.label(120,98,host:sub(1,cut),DIM,15,222)
    C.label(120,116,host:sub(cut+1),DIM,15,222)
  else C.label(120,106,host,DIM,15,222) end
  if needs_pair then
    C.control('reset',0,142,240,42,'Pair again',CYAN)
  elseif stage=='Server key mismatch' then
    text_line('Verify your server',150,WHITE)
    text_line('before pairing again.',170,WHITE)
  elseif waiting then
    if net.problem and net.status=='joining' then
      text_line('Previous attempt',148,DIM)
      text_line(net.problem,169,DIM)
    elseif net.status=='joining' then text_line('Apps work offline',158,DIM)
    else text_line('Choose a Wi-Fi network',158,WHITE) end
  elseif link=='pairing' and detail=='approval' then text_line('Check Jarvis admin',158,WHITE)
  elseif failure and link~='offline' and link~='online' then
    text_line('Previous error',148,DIM)
    C.label(120,169,failure,DIM,16,236)
  elseif link=='online' then text_line(sys('wake_word') and 'Say "Jarvis"' or 'Jarvis connected',158,WHITE)
  else text_line('Apps work offline',158,DIM) end
  C.footer('wifi',0,201,70,39,'Wi-Fi',CYAN,8,1)
  if link=='offline' and not needs_pair then C.footer('retry',74,201,91,39,'Retry now',nil,1,1)
  end
  C.footer('back',169,201,71,39,#parents>0 and 'Back' or 'Close',nil,0)
end


local presets={20,60,100}
local light_choices={{'light1','Low'},{'light2','Mid'},{'light3','High'}}
local last_light,last_volume=60,nil
local function volume()
  local v=sys('volume')
  if type(v)~='number' then return nil end
  if v>0 then last_volume=v end
  return v
end
local function quick()
  local net=sys('wifi') or {}
  local level=battery()
  local light=sys('backlight') or last_light
  local status=link=='online' and 'Jarvis online' or stage
  if link=='offline' and detail=='no Wi-Fi' then
    status=net.retry_ms and ((net.status=='not here' and 'Next scan in ' or 'Wi-Fi retry in ')..math.ceil(net.retry_ms/1000)..'s') or wifi_stage(net)
  end
  local vol=volume()
  local online,ssid=link=='online',net.ssid or 'Networks'
  local full=C.layout(vol~=nil)
  if full then
    C.target(0,0,240,45,'connection')
    C.target(0,52,147,55,'wifi')
    C.target(154,52,86,55,'sound')
    C.label(4,115,'Brightness',WHITE,18,nil,'left')
    C.footer('settings',0,198,77,40,'Settings',WHITE,8,1)
    C.footer('close',163,198,77,40,'Close',nil,0)
  end
  if C.changed('battery',level) then
    C.ring(full and 'Quick controls',level and level>=0 and 'Battery '..level..'%' or 'Battery --')
  end
  if C.changed('status',link,status,route) then
    gfx.rect(0,0,240,45,C.bg)
    local via=route=='Cloud via USB' and 'USB' or route=='Cloud' and 'Wi-Fi' or route
    C.circle(12,22,5,online and CYAN or link=='offline' and RED or AMBER,true)
    C.label(26,12,status,WHITE,20,online and 138 or 190,'left')
    if online then C.label(211,14,via,DIM,16,48,'right') end
    C.chevron(229,22,1)
  end
  if C.changed('ssid',ssid) then
    C.box(0,52,147,55,C.surface)
    C.label(13,57,'Wi-Fi',CYAN,18,114,'left')
    C.label(13,81,ssid,WHITE,16,121,'left')
  end
  if C.changed('speaker',vol) then
    C.box(154,52,86,55,C.surface)
    C.label(197,57,'Speaker',CYAN,18)
    C.label(197,81,vol==0 and 'Muted' or vol and vol..'%' or '--',WHITE)
    if C.changed('muted',vol==0) then
      gfx.rect(82,198,76,40,C.bg)
      C.footer(vol and 'mute' or nil,82,198,76,40,vol==0 and 'Unmute' or 'Mute',vol==0 and AMBER or vol and WHITE or DIM,1,1)
    end
  end
  if C.region('light',160,113,80,25,light) then
    C.label(236,115,light..'%',WHITE,18,nil,'right')
    local selected
    for i,pct in ipairs(presets) do if light==pct then selected=i end end
    C.segments(0,142,240,42,light_choices,selected,{top=3,bottom=3})
  end
end

function S.link(state,why)
  local previous=link
  link,detail=state,why or ''
  update_link(previous)
  return stage,route
end
S.elapsed=elapsed
-- Keep the same severity through automatic retries. A lost connection can
-- recover on its own; identity/approval failures need the wearer's attention.
function S.signal()
  if link=='online' then return nil end
  if failure=='Badge not registered' or failure=='Server key mismatch' or
    failure=='Badge proof rejected' or (link=='pairing' and detail=='approval') then return 'error' end
  return 'reconnecting'
end
function S.active() return screen~=nil end
local function root(view)
  parents,screen,notice={},view,nil
  if view then C.refresh(view) end
end
function S.open() root('connection') end
function S.quick() root('quick') end
function S.is_quick() return screen=='quick' end
function S.close() root(nil) end

local menus={
  settings={{'network','Wi-Fi & Jarvis'},{'sound','Sound & voice'},{'apps','Apps'},{'help','Controls & Help'}},
  network={{'connection','Jarvis connection'},{'wifi','Nearby Wi-Fi'},{'saved','Saved networks'},{'advanced','Advanced'}}
}
local function back()
  C.footer('back',60,199,120,41,'Back')
end
local function speaker()
  C.ring('Sound & voice')
  local v=volume()
  if not v then text_line('Update badge firmware',90,AMBER) back() return end
  local replies=sys('voice_replies')
  if type(replies)=='boolean' then
    C.toggle('replies',-2,'Voice replies',replies)
  else text_line('Speaker',8,DIM) end
  C.label(120,53,v==0 and 'Muted' or v..'%',WHITE,26)
  C.box(10,86,220,6,C.edge,3)
  if v>0 then C.box(10,86,math.max(6,220*v//100),6,CYAN,3) end
  C.control(v>0 and 'quieter' or nil,0,104,114,40,'- 10%',v==0 and DIM or WHITE)
  C.control(v<100 and 'louder' or nil,126,104,114,40,'+ 10%',v==100 and DIM or WHITE)
  C.control('mute',0,154,240,35,v==0 and 'Unmute speaker' or 'Mute speaker',v==0 and CYAN or WHITE)
  back()
end

local function menu()
  if menus[screen] then
    C.ring(screen=='settings' and 'Settings' or 'Wi-Fi & Jarvis','Swipe up to close')
    for i,row in ipairs(menus[screen]) do
      C.row(row[1],(i-1)*49-2,row[2],i==#menus[screen])
    end
    back()
  elseif screen=='sound' then speaker()
  elseif screen=='help' then
    C.ring('Controls & Help')
    text_line(sys('wake_word') and '1 click   Screen off' or '1 click   Sleep',8,WHITE)
    text_line('2 clicks   Home',36,WHITE)
    text_line('3 clicks   Power off',64,WHITE)
    text_line(sys('wake_word') and 'Say "Jarvis"' or 'Hold button to talk',92,CYAN)
    if sys('wake_word') then text_line('Or hold the button',114,DIM) end
    text_line('Swipe up for Kept',138,DIM)
    text_line('Down for controls',164,DIM)
    back()
  elseif screen=='advanced' then
    C.ring('Advanced')
    C.label(120,14,'Jarvis pairing',WHITE,22)
    text_line('For connection issues,',62,DIM)
    text_line('try Retry now first.',86,DIM)
    C.control('reset',0,134,240,45,'Reset pairing',RED)
    back()
  elseif screen=='reset' then
    C.ring('Jarvis pairing')
    C.symbol(23,'!')
    C.label(120,58,'Reset pairing?',WHITE,25)
    text_line('Erases the saved key.',96,WHITE)
    text_line('Pair with Jarvis again.',120,AMBER)
    -- Reset ends at y=179. Even a repeated tap at its lower edge must
    -- land above the destructive confirmation, including its padding.
    C.footer('back',0,198,116,42,'Cancel',CYAN,8,2)
    C.footer('forget',124,198,116,42,'Erase key',RED,2,8,nil,{bg=C.rose})
  end
end
function S.draw(force)
  if not screen then return end
  local live=screen=='quick' and quick or screen=='connection' and connection_panel
  C.render(screen,live or menu,force,live and 1000 or nil)
end
function S.tap(id)
  C.refresh(screen)
  if id:match('^light') then
    last_light=presets[tonumber(id:sub(6))]
    if not sys('backlight',last_light) then brightness(last_light) end
  elseif id=='mute' or id=='quieter' or id=='louder' then
    local v=volume()
    if v then
      if id=='mute' then v=v==0 and (last_volume or sys('volume','previous') or 30) or 0
      else v=math.max(0,math.min(100,v+(id=='louder' and 10 or -10))) end
      sys('volume',v)
    end
  elseif id=='replies' and screen=='sound' then
    sys('voice_replies',not sys('voice_replies'))
  elseif id=='retry' and screen=='connection' and link=='offline' then
    local net=sys('wifi') or {}
    if detail=='no Wi-Fi' and #(net.networks or {})==0 and net.status~='connected' then return 'wifi' end
    local ok=sys('retry')
    notice=ok and 'Retry requested' or (ok==false and 'Busy. Try again.' or 'Update badge firmware')
    notice_end=now()+1800
  elseif id=='wifi' or id=='saved' then return id
  elseif id=='back' then screen=table.remove(parents) notice=nil
  elseif id=='apps' or id=='close' then S.close() return id
  elseif id=='forget' then
    if screen=='reset' then sys('forget') S.close() end
  elseif id=='reset' and screen~='advanced' and not (screen=='connection' and stage=='Badge not registered') then return
  else
    parents[#parents+1]=screen
    screen=id
  end
end
return S
