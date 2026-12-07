-- Timers update state only. The controller decides when widgets may paint.
local C,ui,sfx=use 'chrome',use 'ui',use 'sfx'
local W={}
local w,question,timer,timeout,stay,done_until
local dirty,serial=true,0
local function stop()
  if timer then cancel(timer) timer=nil end
  if timeout then cancel(timeout) timeout=nil end
  stay=nil
end
local function close(why)
  if w then send('widget_closed',{id=w.id,why=why}) end
  stop()
  w=nil
end
function W.cancel(why)
  if question then
    send('widget_closed',{id=question.id,why=why or 'cancel'})
    question=nil
    dirty=true
  end
end
function W.idle()
  if stay then
    timeout=after(stay*1000,function() timeout=nil close('timeout') end)
    stay=nil
  end
end
function W.open(d,idle)
  if d.kind=='clear' then
    if question then W.cancel('jarvis') else close('jarvis') end
    return
  end
  if d.kind=='ask' then
    serial=serial+1
    question=d
    d.checked,d.lines,d.failed,d.answered={},nil,nil,nil
    dirty=true
    return
  end
  if not ({card=true,countdown=true,list=true,counter=true,progress=true})[d.kind] then return end
  stop()
  w,dirty=d,true
  if w.kind=='countdown' then
    w.total=(d.total or d.seconds or 0)*1000
    w.left=(d.seconds or 0)*1000
    w.ends=now()+w.left
    timer=every(1000,function()
      dirty=true
      w.left=math.max(0,w.ends-now())
      if w.left==0 then
        stop()
        w.done=d.done or 'Done'
        done_until=now()+4000
        sfx.play('chime')
        if d.say and d.say~='' then say(d.say) end
        send('widget_done',{id=w.id,kind='countdown',title=w.title})
        timeout=after(60000,function() timeout=nil close('timeout') end)
      end
    end)
  elseif d.for_seconds and d.for_seconds>0 then stay=d.for_seconds end
  if idle then W.idle() end
end
function W.alert() return done_until and now()<done_until end
function W.asking() return question end
function W.current() return w end

local function ask()
  local q=question
  C.ring(q.page or 'Jarvis',q.failed and 'Send failed. Tap again' or
         (not q.answered and q.multi and 'Select any' or nil))
  if not q.lines then q.lines=C.lines(q.question,16,230,3) end
  local lines=q.lines
  local start=math.max(0,(53-#lines*18)//2)
  for i,line in ipairs(lines) do C.label(120,start+(i-1)*18,line,C.ink) end
  if q.answered then
    C.label(120,106,'Answer sent',C.accent,22)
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
    if q.multi then C.footer('submit',124,208,116,38,q.ok or 'OK',C.accent,2,8) end
  end
  C.footer('cancel',q.multi and 0 or 62,208,116,38,'Cancel',nil,q.multi and 8 or 12,q.multi and 2 or 12)
end
local function widget()
  C.target(0,0,240,240,'dismiss')
  draw(ui[w.kind](w))
  C.ring(nil,w.kind=='countdown' and w.left>0 and 'Tap center to stop' or 'Tap center to close')
end
function W.draw(force)
  if question then C.render("question"..serial..tostring(question.answered),ask,force or dirty)
  elseif w then C.render('widget'..tostring(w.id),widget,force or dirty) end
  dirty=false
end
function W.tap(id)
  local q=question
  if not q then close('tap') return end
  dirty=true
  if id=='cancel' then W.cancel() return end
  if q.answered then return end
  local picked={}
  if id=='submit' then
    for i,v in ipairs(q.options) do if q.checked[i] then picked[#picked+1]=v end end
  elseif q.multi then q.checked[id]=not q.checked[id] return
  else picked[1]=q.options[id] end
  q.failed=send('ask_answer',{id=q.id,picked=picked})==false
  if not q.failed then q.answered=true end
end
return W
