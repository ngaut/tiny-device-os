-- settings: quick controls (the top rim's panel), the connection's status, and the settings menus.
local _, rt = ...
local C=use 'chrome'
local S={}
local CYAN,AMBER,RED,DIM,WHITE=C.accent,C.warn,C.danger,C.dim,C.ink
local G=use 'gestures'
local T=use 'lang'                       -- the words drawn here, in the wearer's language
-- The Jarvis link as the shell keeps it (gestures.lua's G.link); this panel only shows it.
local L,screen=G.unlinked(now()),nil
local function text_line(t,y,color) C.label(120,y,T(t),color,16,238) end
local parents,notice,notice_end={},nil,0
local function elapsed()
  return math.max(0,(now()-L.since)//1000)..'s'
end

local function connection_panel()
  local link,detail,endpoint,route,stage,failure=L.link,L.detail,L.endpoint,L.route,L.stage,L.failure
  local net=rt.sys('wifi') or {}
  local host=endpoint~='' and endpoint or net.jarvis or ''
  local color=link=='online' and CYAN or link=='offline' and RED or AMBER
  local waiting=link=='offline' and detail=='no_wifi'
  if waiting and net.status=='joining' then color=AMBER end
  local title=waiting and G.wifi_stage(net) or stage
  local needs_pair=stage=='Badge not registered'
  local progress=link=='pairing' and ('Request '..L.requests..' / '..elapsed())
    or (link=='offline' and 'Retrying / ' or 'Connected / ')..elapsed()
  if link=='finding' or link=='connecting' then progress='Waiting / '..elapsed() end
  if needs_pair then progress='Saved key rejected'
  elseif waiting and net.status=='off' then progress='No saved networks'
  elseif waiting and net.retry_ms then progress=(net.status=='not here' and 'Next scan in ' or 'Next try in ')..math.ceil(net.retry_ms/1000)..'s'
  elseif waiting and net.status=='joining' then progress='Waiting / '..elapsed() end
  progress=notice and now()<notice_end and notice or progress
  C.label(120,25,T(progress),DIM,16,236)
  C.ring(route..' connection','Swipe up to close')
  C.label(120,0,T(title),color,18,240)
  C.box(0,51,240,87,C.surface)
  C.label(120,57,T('Wi-Fi '..(net.status or 'unknown')),WHITE)
  C.label(120,78,net.ssid,DIM,16,220)
  if host=='' then host=T'Local discovery' end
  local cut=host:sub(1,25):match('.*()%.')
  if gfx.measure(host,15)>222 then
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
      text_line(G.wifi_problem(net.problem),169,DIM)
    elseif net.status=='joining' then text_line('Apps work offline',158,DIM)
    else text_line('Choose a Wi-Fi network',158,WHITE) end
  elseif link=='pairing' and detail=='approval' then text_line('Check Jarvis admin',158,WHITE)
  elseif failure and link~='offline' and link~='online' then
    text_line('Previous error',148,DIM)
    C.label(120,169,T(failure),DIM,16,236)
  elseif link=='online' then text_line(rt.sys('wake_word') and 'Say "Jarvis"' or 'Jarvis connected',158,WHITE)
  else text_line('Apps work offline',158,DIM) end
  C.footer('wifi',0,201,70,39,'Wi-Fi',CYAN,8,1)
  if link=='offline' and not needs_pair then C.footer('retry',74,201,91,39,'Retry now',nil,1,1)
  end
  C.footer('back',169,201,71,39,#parents>0 and 'Back' or 'Close',nil,0)
end


local presets={20,60,100}
local light_choices={{'light1','Low'},{'light2','Mid'},{'light3','High'}}
local prefs=use 'prefs'                          -- the wearer's settings, kept
local function volume()
  local v=rt.sys('volume')
  return type(v)=='number' and v or nil
end
local function quick()
  local link,detail,route,stage=L.link,L.detail,L.route,L.stage
  local net=rt.sys('wifi') or {}
  local level=battery()
  local light=prefs.light()
  local status=link=='online' and 'Jarvis online' or stage
  if link=='offline' and detail=='no_wifi' then
    status=net.retry_ms and ((net.status=='not here' and 'Next scan in ' or 'Wi-Fi retry in ')..math.ceil(net.retry_ms/1000)..'s') or G.wifi_stage(net)
  end
  local vol=volume()
  local online,ssid=link=='online',net.ssid or T'Networks'
  C.ring('Quick controls',level and level>=0 and 'Battery '..level..'%' or 'Battery --')
  C.target(0,0,240,45,'connection')
  local via=(route=='Cloud via USB' or route=='Mac via USB') and 'USB' or 'Wi-Fi'
  C.circle(12,22,5,online and CYAN or link=='offline' and RED or AMBER,true)
  C.label(26,12,T(status),WHITE,20,online and 138 or 190,'left')
  if online then C.label(211,14,T(via),DIM,16,48,'right') end
  C.chevron(229,22,1)
  C.target(0,52,147,55,'wifi')
  C.box(0,52,147,55,C.surface)
  C.label(13,57,T'Wi-Fi',CYAN,18,114,'left')
  C.label(13,81,ssid,WHITE,16,121,'left')
  C.target(154,52,86,55,'sound')
  C.box(154,52,86,55,C.surface)
  C.label(197,57,T'Speaker',CYAN,18)
  C.label(197,81,vol==0 and T'Muted' or vol and vol..'%' or '--',WHITE)
  C.label(4,115,T'Brightness',WHITE,18,nil,'left')
  C.label(236,115,light..'%',WHITE,18,nil,'right')
  local selected
  for i,pct in ipairs(presets) do if light==pct then selected=i end end
  C.segments(0,142,240,42,light_choices,selected,{top=3,bottom=3})
  C.footer('settings',0,198,77,40,'Settings',WHITE,8,1)
  C.footer(vol and 'mute' or nil,82,198,76,40,vol==0 and 'Unmute' or 'Mute',vol==0 and AMBER or vol and WHITE or DIM,1,1)
  C.footer('close',163,198,77,40,'Close',nil,0)
end

-- The shell's link status changed (and once when this panel loads).
function S.link(status) L=status end
function S.active() return screen~=nil end
local function root(view) parents,screen,notice={},view,nil end
function S.open() root('connection') end
function S.quick() root('quick') end
function S.is_quick() return screen=='quick' end
function S.close() root(nil) end

local menus={
  settings={{'network','Wi-Fi & Jarvis'},{'sound','Sound & voice'},{'language','Language'},{'apps','Apps'},
            {'help','Controls & Help'}},
  network={{'jarvis','Jarvis'},{'wifi','Nearby Wi-Fi'},{'saved','Saved networks'}}
}
local function back()
  C.footer('back',60,199,120,41,'Back')
end
local function speaker()
  C.ring('Sound & voice')
  local v=volume() or 0
  local replies=rt.sys('voice_replies')
  if type(replies)=='boolean' then
    C.toggle('replies',-2,'Voice replies',replies)
  else text_line('Speaker',8,DIM) end
  C.label(120,53,v==0 and T'Muted' or v..'%',WHITE,26)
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
    local h=#menus[screen]>4 and 39 or 49            -- (five rows fit above Back at 39 px)
    for i,row in ipairs(menus[screen]) do
      C.row(row[1],(i-1)*h-2,row[2],i==#menus[screen],h)
    end
    back()
  elseif screen=='language' then                   -- each language named in itself, two to a row
    C.ring('Language',T.ready() and 'Swipe up to close' or 'Words come from Jarvis')
    for i,c in ipairs(T.CODES) do                  -- choices: a tick on the one in use, no chevron
      local x,y=(i-1)%2*120,(i-1)//2*39-2
      C.target(x,y,120,39,'lang_'..c,{left=4,right=4})
      C.label(x+10,y+9,T.NAMES[c],c==T.code() and CYAN or WHITE,20,c==T.code() and 84 or 104,'left')
      if c==T.code() then C.tick(x+106,y+19,CYAN) end
      if i<#T.CODES-1 then C.rect(x+10,y+38,100,1,C.edge) end
    end
    back()
  elseif screen=='sound' then speaker()
  elseif screen=='help' then
    C.ring('Controls & Help')
    text_line(rt.sys('wake_word') and '1 click   Screen off' or '1 click   Sleep',8,WHITE)
    text_line('2 clicks   Home',36,WHITE)
    text_line('3 clicks   Power off',64,WHITE)
    text_line(rt.sys('wake_word') and 'Say "Jarvis"' or 'Hold button to talk',92,CYAN)
    if rt.sys('wake_word') then text_line('Or hold the button',114,DIM) end
    text_line('Swipe up for Kept',138,DIM)
    text_line('Down for controls',164,DIM)
    back()
  elseif screen=='jarvis' then          -- which Jarvis: this Mac's (USB, else the network) or Cloud
    local net=rt.sys('wifi') or {}
    C.ring('Jarvis','Swipe up to close')
    C.label(120,2,T'Talk to Jarvis on',DIM,16,220)
    C.segments(8,26,224,48,{{'jarvis_mac','This Mac'},{'jarvis_cloud','Cloud'}},(net.jarvis or '')=='' and 1 or 2)
    local status=notice and now()<notice_end and notice or (L.link=='online' and L.route..' online' or L.stage)
    C.label(120,84,T(status),L.link=='online' and CYAN or AMBER,16,224)
    C.row('connection',108,'Connection')
    C.row('advanced',157,'Advanced',true)
    back()
  elseif screen=='advanced' then
    C.ring('Advanced')
    C.label(120,14,T'Jarvis pairing',WHITE,22)
    text_line('For connection issues,',62,DIM)
    text_line('try Retry now first.',86,DIM)
    C.control('reset',0,134,240,45,'Reset pairing',RED)
    back()
  elseif screen=='reset' then
    C.ring('Jarvis pairing')
    C.symbol(23,'!')
    C.label(120,58,T'Reset pairing?',WHITE,25)
    text_line('Erases the saved key.',96,WHITE)
    text_line('Pair with Jarvis again.',120,AMBER)
    -- Reset ends at y=179. Even a repeated tap at its lower edge must
    -- land above the destructive confirmation, including its padding.
    C.footer('back',0,198,116,42,'Cancel',CYAN,8,2)
    C.footer('forget',124,198,116,42,'Erase key',RED,2,8,nil,{bg=C.rose})
  end
end
-- What the panel shows now (chrome's nodes), or nil when it is closed.
function S.view()
  if not screen then return nil end
  return C.build(screen=='quick' and quick or screen=='connection' and connection_panel or menu)
end
function S.tap(id)
  if id:match('^lang_') then
    if T.set(id:sub(6)) then rt.send('language',{lang=T.code(),words=T.have()}) end   -- (Jarvis speaks it too)
  elseif id:match('^light') then
    prefs.set_light(presets[tonumber(id:sub(6))])
  elseif id=='mute' or id=='quieter' or id=='louder' then
    local v=volume()
    if v then
      if id=='mute' then v=v==0 and prefs.unmute() or 0
      else v=math.max(0,math.min(100,v+(id=='louder' and 10 or -10))) end
      prefs.set_volume(v)
    end
  elseif id=='replies' and screen=='sound' then
    prefs.set_replies(not rt.sys('voice_replies'))
  elseif id=='retry' and screen=='connection' and L.link=='offline' then
    local net=rt.sys('wifi') or {}
    if L.detail=='no_wifi' and #(net.networks or {})==0 and net.status~='connected' then return 'wifi' end
    local ok=rt.sys('retry')
    notice=ok and 'Retry requested' or 'Busy. Try again.'
    notice_end=now()+1800
  elseif id=='jarvis_mac' or id=='jarvis_cloud' then
    local net=rt.sys('wifi') or {}
    local host=id=='jarvis_cloud' and (net.cloud or '') or ''
    if host==(net.jarvis or '') then return end
    local ok=rt.sys('jarvis_host',host)
    notice=ok and (host=='' and 'Switching to this Mac' or 'Switching to Cloud') or 'Could not switch'
    notice_end=now()+4000
  elseif id=='wifi' or id=='saved' then return id
  elseif id=='back' then screen=table.remove(parents) notice=nil
  elseif id=='apps' or id=='close' then S.close() return id
  elseif id=='forget' then
    if screen=='reset' then rt.sys('forget') S.close() end
  elseif id=='reset' and screen~='advanced' and not (screen=='connection' and L.stage=='Badge not registered') then return
  else
    parents[#parents+1]=screen
    screen=id
  end
end
return S
