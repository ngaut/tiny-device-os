-- Jarvis's screens (badge_show) and questions (badge_ask). Timers update state only; the shell
-- decides when they show. A screen is data Jarvis checked (server/jarvis/scripts/screens.py), drawn by
-- screen.lua as a data app draws it: rows into a ui page, or shapes on the whole round screen.
local _, rt = ...
local C,sfx,ui,layout,Screen=use 'chrome',use 'sfx',use 'ui',use 'layout',use 'screen'
local W={}

-- "m:ss" (or "h:mm:ss") for ms
function W.clock(ms)
  local s=math.max(0,(ms+999)//1000)
  if s>=3600 then return ('%d:%02d:%02d'):format(s//3600,s//60%60,s%60) end
  return ('%d:%02d'):format(s//60,s%60)
end

-- One line for a screen while an app holds the screen (lasting status: a countdown).
function W.line(t)
  local title=t.title and t.title~='' and t.title or nil
  if t.left then return (title and title..' ' or '')..W.clock(t.left) end
  local first=t.rows and t.rows[1]
  return title or first and (first.text or first.label) or ''
end
local w,question,timer,timeout,stay,done_until
local function stop()
  if timer then rt.cancel(timer) timer=nil end
  if timeout then rt.cancel(timeout) timeout=nil end
  stay=nil
end
local function close(why)
  if w then rt.send('widget_closed',{id=w.id,why=why}) end
  stop()
  w=nil
end
function W.cancel(why)
  if question then
    rt.send('widget_closed',{id=question.id,why=why or 'cancel'})
    question=nil
  end
end
function W.idle()
  if stay then
    timeout=rt.after(stay*1000,function() timeout=nil close('timeout') end)
    stay=nil
  end
end
function W.open(d,idle)
  if d.kind=='clear' then
    if question then W.cancel('jarvis') else close('jarvis') end
    return
  end
  if d.kind=='ask' then
    question=d
    d.checked,d.lines,d.failed_now,d.answered={},nil,nil,nil
    return
  end
  if d.kind~='screen' then return end
  stop()
  w=d
  if d.seconds then
    w.total=(d.total or d.seconds or 0)*1000
    w.left=(d.seconds or 0)*1000
    w.ends=now()+w.left
  end
  -- Built and laid out once here, protected: a screen that cannot be shown closes, saying why, and
  -- never stops the shell's frames (they build it again each time, as an app's view).
  local ok,err=pcall(function()
    if d.picture then d.group=Screen.picture(d) end
    layout.place(d.group or W.page(),360,{})
  end)
  if not ok then
    rt.send('widget_closed',{id=d.id,why='error',error=tostring(err)})
    w=nil
    return
  end
  if d.seconds then
    timer=rt.every(1000,function()
      w.left=math.max(0,w.ends-now())
      if w.left==0 then
        stop()
        w.done=d.done or 'Done'
        done_until=now()+4000
        sfx.play('chime')
        if d.say and d.say~='' then rt.say(d.say) end
        rt.send('widget_done',{id=w.id,kind='countdown',title=w.title})
        timeout=rt.after(60000,function() timeout=nil close('timeout') end)
      end
    end)
  elseif d.for_seconds and d.for_seconds>0 then stay=d.for_seconds end
  if idle then W.idle() end
end
function W.alert() return done_until and now()<done_until end
function W.asking() return question end
function W.current() return w end
-- An answer covers an app until it is tapped or times out: a line at the top has no room for its
-- words. Lasting status (a countdown) stays a line.
function W.covers() return w~=nil and not w.seconds and not w.under end
function W.under() if w then w.under=true end end

-- A reminder or an alarm the badge rings by itself (reminders.lua): its time and words over whatever
-- shows, until tapped. A reminder chimes three times; an alarm sounds until a hand or the voice stops it,
-- RING_MS at most, and is heard though the speaker is muted or low, as a phone's is.
local bell
local ALARM_VOLUME, ALARM_EVERY, CHIME_EVERY, RING_MS = 30, 3500, 10000, 180000
function W.hush()
  if not bell or not bell.sounding then return end
  rt.cancel(bell.sounding)
  bell.sounding=nil
  if bell.raised and rt.sys('volume')==ALARM_VOLUME then rt.sys('volume',bell.raised) end
  bell.raised=nil
end
function W.ring(e)
  local alarm=e.alarm or bell and bell.sounding and bell.alarm   -- (a chime never replaces an alarm)
  W.hush()
  bell=bell or {}
  bell.time,bell.words,bell.more,bell.alarm=e.time or '',e.words or '',bell.words,alarm
  local since=now()
  if alarm then
    local v=rt.sys('volume')
    if type(v)=='number' and v<ALARM_VOLUME then bell.raised=v rt.sys('volume',ALARM_VOLUME) end
  end
  local sound=alarm and 'alarm' or 'chime'
  bell.sounding=rt.every(alarm and ALARM_EVERY or CHIME_EVERY,function()
    if ((now()-since)&0xffffffff)>=(alarm and RING_MS or 2*CHIME_EVERY+500) then W.hush() return end
    sfx.play(sound)
  end)
  sfx.play(sound)
end
function W.ringing() return bell end
function W.sounding() return bell and bell.sounding end
function W.unring() W.hush() bell=nil end
local function ringing()
  C.target(0,0,240,240,'dismiss')
  C.label(120,30,bell.time,C.accent,48)
  local lines=C.lines(bell.words,24,226,4)
  for i,line in ipairs(lines) do C.label(120,96+(i-1)*30,line,C.ink,24) end
  if bell.more and #lines<4 then C.label(120,104+#lines*30,bell.more,C.dim,16,220) end
  C.ring(nil,'Tap center to close')
end

local function ask()
  local q=question
  -- (its words are Jarvis's, in the wearer's language: badge_ask's words)
  C.ring(q.page or 'Jarvis',q.failed_now and q.failed or (not q.answered and q.multi and q.any or nil))
  if not q.lines then q.lines=C.lines(q.question,16,230,3) end
  local lines=q.lines
  local start=math.max(0,(53-#lines*18)//2)
  for i,line in ipairs(lines) do C.label(120,start+(i-1)*18,line,C.ink) end
  if q.answered then
    C.label(120,106,q.sent or '',C.accent,22)
  else
    local top=math.max(55,18*#lines)
    local h=math.min(45,(205-top)//#q.options)
    for i,opt in ipairs(q.options) do
      local y=top+(i-1)*h
      local width=q.multi and 190 or 220
      local label,px=C.readout(opt,16,width,14)
      local selected=q.checked[i] or not q.multi and q.rec==i
      C.pill(i,0,y,240,h-3,label==opt and label or '',selected and C.accent or C.ink,nil,nil,px)
      if label~=opt then
        -- Keep a distinguishing suffix visible even on wide choices.
        for j,line in ipairs(C.lines(opt,14,width,2)) do
          C.label(120,y+(h-3)//2+(j-2)*16,line,selected and C.bg or C.ink,14)
        end
      end
      if q.checked[i] then C.tick(15,y+h//2,C.bg) end
    end
    if q.multi then C.footer('submit',124,208,116,38,q.ok or '',C.accent,2,8) end
  end
  C.footer('cancel',q.multi and 0 or 62,208,116,38,q.cancel or '',nil,q.multi and 8 or 12,q.multi and 2 or 12)
end
-- The page of the screen shown (screen.lua's rows; a countdown is this shell's ring).
function W.page()
  return (Screen.page(w, nil, function(r)
    local frac=w.total>0 and math.max(0,math.min(1,w.left/w.total)) or 0
    return ui.ring(frac,w.left>0 and W.clock(w.left) or (w.done or '0:00'),{color=r.color})
  end))
end
local function picture()
  C.wide(true)
  w.group.x,w.group.y=0,0
  C.add(w.group)
  C.wide(false)
end
local function widget()
  C.target(0,0,240,240,'dismiss')
  if w.picture then picture() else C.page(W.page()) end
  -- (a picture is the wearer's to look at whole: no hint across its bottom)
  C.ring(nil,not w.picture and (w.left and w.left>0 and 'Tap center to stop' or 'Tap center to close') or nil)
end
-- What the question or widget shows now (chrome's nodes), or nil.
function W.view()
  if bell then return C.build(ringing) end
  if question then return C.build(ask) end
  if w then return C.build(widget) end
end
function W.tap(id)
  if bell then W.unring() return end
  local q=question
  if not q then close('tap') return end
  if id=='cancel' then W.cancel() return end
  if q.answered then return end
  local picked={}
  if id=='submit' then
    for i,v in ipairs(q.options) do if q.checked[i] then picked[#picked+1]=v end end
  elseif q.multi then q.checked[id]=not q.checked[id] return
  else picked[1]=q.options[id] end
  q.failed_now=rt.send('ask_answer',{id=q.id,picked=picked})==false
  if not q.failed_now then q.answered=true end
end
return W
