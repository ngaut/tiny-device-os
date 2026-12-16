local C=use 'chrome'
local T=use 'lang'                       -- the words drawn here, in the wearer's language
local K={}
local MODES = {
  {name = 'abc', next = 'ABC', keys = {'abc', 'def', 'ghi', 'jkl', 'mno', 'pqrs', 'tuv', 'wxyz', ' .-_'}},
  {name = 'ABC', next = '123', keys = {'ABC', 'DEF', 'GHI', 'JKL', 'MNO', 'PQRS', 'TUV', 'WXYZ', ' .-_'}},
  {name = '123', next = '#+=', keys = {'123', '456', '789', '0.-_', '!@#$', '%&*+', '=?/:', '()[]', '\'"`~'}},
  {name = '#+=', next = 'abc', keys = {',;', '<>', '{}', '|\\', '^', ' '}},
}

-- Keep the insertion point and the newest complete characters in view.
-- Field values can be passwords. Measure here without retaining them in
-- the shared fitted-label cache.
local function field_text(text,secret,reveal)
  if text=='' then return T(secret and 'Password' or 'App name') end
  if secret and not reveal then
    text=string.rep('*',math.min(utf8.len(text) or #text,14))
  end
  local width,size=154,16
  if #text<255 and gfx.measure(text..'_',size)<=width then return text..'_' end
  local function tail(bytes)
    local first=#text-bytes+1
    while first<=#text and text:byte(first)&0xc0==0x80 do first=first+1 end
    return '...'..text:sub(first)..'_'
  end
  local lo,hi=0,math.min(#text,251) -- reserve four bytes for the ellipsis and cursor
  while lo<hi do
    local mid=(lo+hi+1)//2
    if gfx.measure(tail(mid),size)<=width then lo=mid else hi=mid-1 end
  end
  return tail(lo)
end

-- The same keypad edits an app label or a network password.
function K.draw(st,secret)
  local mode=MODES[st.mode]
  C.ring(nil,st.group and 'Pick a character' or 'Tap a letter group')
  C.text_action('back',24,-42,192,40,secret and (st.edit and '< Saved network' or '< Networks') or '< Cancel',nil,nil,16)
  C.label(120,0,secret and st.ssid or T'App name',C.ink,16,224)
  C.box(6,20,228,30,C.surface,8)
  C.label(13,27,field_text(st.text,secret,st.reveal),C.ink,16,nil,'left')
  C.text_action('field',171,20,63,30,secret and (st.reveal and 'Hide' or 'Show') or 'Clear',nil,nil,16)
  if st.error then C.label(120,52,T(st.error),C.danger,16,234) end
  if st.group then
    for i=1,#st.group do
      local c=st.group:sub(i,i)
      local row,col=(i-1)//4,(i-1)%4
      local n=math.min(4,#st.group-row*4)
      C.control('char'..c,120-n*29+col*58,72+row*62,54,56,c==' ' and 'sp' or c)
    end
    if #st.group<=4 then C.control('groups',68,143,104,38,'Back') end
  else
    for i,g in ipairs(mode.keys) do
      C.control('group'..g,6+(i-1)%3*77,70+(i-1)//3*42,74,38,g==' ' and 'space' or (g:gsub('^ ','sp ')))
    end
  end
  C.footer('mode',6,198,74,38,mode.next,C.warn,1,1)
  C.footer('del',83,198,74,38,'Del',nil,1,1)
  C.footer('submit',160,198,74,38,secret and 'Join' or 'Save',C.accent,1,1)
end
function K.tap(st,id,secret)
  st.error=nil
  if id=='back' or id=='submit' then return id end
  if id=='field' then
    if secret then st.reveal=not st.reveal else st.text='' end
  elseif id=='mode' then st.mode,st.group=st.mode%#MODES+1,nil
  elseif id=='del' then
    local last=utf8.offset(st.text,-1)
    st.text=last and st.text:sub(1,last-1) or ''
  elseif id=='groups' then st.group=nil
  else
    local g=id:match('^group(.+)$') or id:match('^char(.)$')
    if g and #g>1 then st.group=g
    elseif g then
      st.group=nil
      if #st.text<(secret and 64 or 16) then st.text=st.text..g
      else st.error='Character limit reached' end
    end
  end
end
return K
