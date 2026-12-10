-- captions: the shell's lines of text over Home and over an app. A caption (the link's status, what
-- was heard, what Jarvis says), an app's show() line and a widget's line. shell.lua decides when.
local C=use 'chrome'
local Z=C.zones
local KEY=0xff00ff                     -- the shell layer's transparent colour over an app
local K={}
local caption, line, drawn             -- {text, rgb, until, status}; the app's show() line; what the overlay shows

local function over(t) return t and t['until'] and now()>t['until'] end

-- A caption for ms (none: until replaced). status: the link's, which stays while it lasts.
function K.say(text,rgb,ms,status)
  caption={text=text,rgb=rgb or C.dim,['until']=ms and now()+ms,status=status}
end
function K.fade(ms) if caption then caption['until']=now()+ms end end      -- the turn ended
function K.drop() caption=nil end
function K.show(text,ms,rgb)                                               -- an app's show(text,ms,rgb)
  line=text and {text=text,rgb=rgb or C.ink,['until']=ms and ms>0 and now()+ms or nil} or nil
end
function K.clear() caption,line=nil,nil end
function K.tick() if over(caption) then caption=nil end if over(line) then line=nil end end
function K.any() return caption~=nil or line~=nil end
-- Nothing on screen that should keep the badge awake (a lasting status may stay while it rests).
function K.idle() return (not caption or caption.status) and not line end
function K.redraw() drawn=nil end

-- Home: the status with a hint, or a caption in up to two lines, under the face; an app's line.
function K.face(stage)
  K.tick()
  if caption and caption.status then
    C.box(4,165,232,48,C.bg)
    C.label(120,170,stage,caption.rgb,16,224)
    C.label(120,191,'Swipe down for controls',C.dim,16,224)
  elseif caption then
    local lines=C.lines(caption.text,16,224,2)
    for i,l in ipairs(lines) do C.label(120,212-(#lines-i)*20,l,caption.rgb,16,236) end
  end
  if line then C.label(120,136,line.text,line.rgb,32,238) end
end

-- Text over an app sits on a solid backing. Drawn straight onto the shell layer's key colour, its
-- anti-aliased edges would show as a magenta fringe, and an app's own colours could hide it.
local function backed(cx,y,text,rgb,size,width)
  local s=C.fit(text,size,width)
  local w=math.min(width,gfx.text(0,-400,s,0,size))
  C.box(cx-w//2-8,y-3,w+16,size+6,C.bg,(size+6)//2)
  C.label(cx,y,s,rgb,size,width)
end

-- Over an app: only the lines it needs. widget: a widget's line and colour (above the square,
-- below the status pill; under the breathing glow while Jarvis is active, so lower then).
function K.overlay(widget,color,voice)
  local key=(line and line.text or '')..'|'..(widget or '')..'|'..(caption and caption.text or '')..'|'..tostring(voice)
  if key==drawn then return end
  drawn=key
  gfx.clear(KEY)
  if line then backed(120,136,line.text,line.rgb,32,222) end
  if widget then
    gfx.canvas(360)
    backed(180,voice and Z.square+4 or Z.status+2,widget,color or C.accent,16,176)
    gfx.canvas(240)
  end
  if caption then                      -- what was heard, then what Jarvis says: two lines
    local lines=C.lines(caption.text,16,206,2)
    for i,l in ipairs(lines) do backed(120,214-(#lines-i)*24,l,caption.rgb,16,222) end
  end
  gfx.present()
end

return K
