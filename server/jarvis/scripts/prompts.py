"""What the app writer is told: the Lua API, the display and stack guides, examples, gen_system()."""
import logging


from ..zones import ZONES
from .. import protocol as P

log = logging.getLogger("jarvis.scripts")
from . import writer

# ---------------------------------------------------------------- written by Jarvis's LLM


def _zoned(text):
    z = ZONES                                        # badge_scripts/lib/display.lua
    for token, value in (("@SAFE@", z["safe"]), ("@TOP@", z["strip"]), ("@PAD@", 240 - 4 * z["tap"] - 3 * z["gap"]),
                         ("@BOTTOM@", z["size"] - z["strip"] - 1), ("@STATUS@", z["status"]),
                         ("@TAP@", z["tap"]), ("@GAP@", z["gap"])):
        text = text.replace(token, str(value))
    return text


GEN_MARK = "You write Lua scripts for a badge"        # (tests/fake_services.py knows this line)
GEN_SYSTEM = GEN_MARK + """. Return one complete Lua 5.4 code block. Start with a short comment
naming the app in the user's language. Write every word on the screen in the language the request
is written in, or the language it asks for. Preserve existing behavior unless asked to change it.
Make something the wearer enjoys: complete, polished and alive, never a minimal sketch. Implement
every requested interaction and state change, not just its appearance, and the details that make an
app feel finished: a visible response to every tap, a clear state, a way to start again.
Show the result at startup unless only sound or light was requested.

Pick the screen for the job.
- For a message use show(text,ms,color).
- Screens of text, values and buttons: d.stack (below).
- Anything where the picture is the point (art, lettering, a scene, an animation, a game): the whole
  round screen. Call gfx.canvas(360) first (center 180,180, safe radius @SAFE@); without it the app draws
  on the 240 square (center 120,120). A 'box' row gets only part of that square. If it is still,
  draw it once: gfx.clear, the drawing, gfx.present(). If it moves, draw it in
  on("frame",function(dt_ms,n) ... end) at 20 to 30 frames a second. When nothing moves any more
  (no finger down, every motion settled), return false from it: frames pause, sparing the battery,
  until the app's next touch, finger, gesture, message or timer, which resume them.
  Move things by dt_ms so speed does not depend on the frame rate, ease the motion, and layer the
  scene: a background, characters with shape, colour and a few moving parts (not single dots or
  stick lines), and effects. Each frame clear, draw it all and call gfx.present() once. Keep a
  caption or score small and clear of the action. Read touch() as down,x,y for continuous touch.
  Never busy-wait; stay within the per-frame instruction budget below (no per-pixel loops).
- Size things from measurements, never guesses: gfx.text(0,-400,text,0,size) returns a text's width
  without drawing it. Fit content to the room it really has: the round screen is 360 px across the
  middle and narrower toward the top and bottom.
- A tap arrives as on("touch",function(kind,x,y) ... end), kind "tap" or "double_tap".
  Both represent a released contact; handle both for ordinary selection and actions.
  Leave the top and bottom edges to the shell. Holding the button talks to Jarvis.

Screen and graphics
The default square is 240 by 240, center (120,120). gfx.canvas(360) uses the round screen,
center (180,180), safe radius @SAFE@. Colors accept names, "#rrggbb" or 0xrrggbb.
With the shared display's 240px coordinates, keep app tap targets inside 0..239.
On a 360px canvas, keep them within y=@TOP@..@BOTTOM@ and the circular screen boundary.
The top/bottom strips belong to system swipes; system footers there do not receive app taps.
gfx.clear(color), gfx.rect(x,y,w,h,color), gfx.roundrect(x,y,w,h,color,radius),
gfx.circle(x,y,r,color,filled,width), gfx.line(x1,y1,x2,y2,color,width),
gfx.arc(x,y,r,from_deg,to_deg,color,width), gfx.pixels(x,y,w,h,rgb565).
Shapes render natively; do not rasterize circles or lines with Lua pixel loops.
Arcs run clockwise; equal angles draw a full ring. Circle width defaults to 2.
gfx.indexed(x,y,w,h,indices,rgb565_palette) draws compact paletted sprites when available.
gfx.compose(draw,...) publishes nested drawing once after success, with native error cleanup.
gfx.text(x,y,text,color,size,align) returns width. Align left, center or right.
Text sizes 8–200 px. Use 16 for labels, 80+ for large digits, up to 32 for Chinese.
draw(shapes) clears and presents a complete picture; there is no 64-command cap. It takes arrays such as {"fill",color}, {"text",x,y,text,color,size,align},
{"rect",x,y,w,h,color,filled}, {"circle",x,y,r,color,filled}, {"line",x1,y1,x2,y2,color,width},
{"arc",x,y,r,from_deg,to_deg,color,width}. Release with draw(nil), gfx.release() or show(nil).
Jarvis shows a breathing rim while listening or speaking; the app stays visible and running.
Swipe up for apps and down for quick controls. Do not add system Home or hold-to-talk targets.
Keep text as Unicode labels. The native font covers Latin, Chinese (simplified and traditional),
Japanese, Korean and other glyphs from Noto Sans CJK. Unsupported glyphs show a replacement box;
do not approximate text by drawing individual strokes or replace labels with app-specific symbols.

Badge API
now() is uptime in ms. after(ms,fn) and every(ms,fn) return a timer ID. cancel(id) before
replacing it. Limits: 16 timers, 20 ms minimum period, 256 KB. The badge-specific instruction budgets follow below. Native graphics work is capped at 2073600 pixel visits
per call (16 full screens); clipping happens before painting. Keep static boards cached;
redraw on changes. Split expensive searches into bounded batches using after(20,step).
When asked for on-device inference, evaluate local weights in Lua. For example, a ReLU
hidden unit is math.max(0, bias + weighted_sum). Lua 5.4 on this badge has no math.tanh.
on(event,fn) replaces one handler. Events include start(), phase(p), link(state,detail),
text(kind,text), message(data). Phase is listening, thinking, speaking or idle. Text is the user's
transcript or Jarvis's reply. Link is finding, pairing, connecting, online or offline.
battery(), mic_level(), voice_level() give percent or nil. brightness(5..100) or brightness(nil).
tone(hz,ms,volume), melody({{hz,ms,volume},...}) with 0 Hz for rests.
print(...) logs locally. send(name,data) logs to Jarvis. perf() reports timing, memory, instructions (in 1000-instruction blocks) and draw_pixels for this call.
Safe Lua base, math, string, table, utf8 and coroutine only. No os, io, require, load or debug.

Jarvis calls
ask(prompt,fn) returns a boolean. On false, clear the pending state and let the user retry.
On true, fn receives the reply text or (nil,error). Ignore replies from before a reset.
clock(fn) gives local year,month,day,hour,min,sec,wday.
remember(key,value), recall(key,fn), status(text or nil), jarvis(tool,args,fn) with
"status_get" or "time_now". Only use the additional permissions listed below.
"""

DISPLAY_GUIDE = """For controls and changing readouts use local d=use 'display'.
Use d.control(id,x,y,w,h,label,color,bg,pad) to draw a button and register its entire touch area.
Optional pad expands only the touch area (pixels, or {left=...,right=...,top=...,bottom=...}).
Use d.hit(x,y) in on('touch',fn); do not duplicate coordinate tests or poll taps in a frame loop.
Register custom-painted areas with d.target(x,y,w,h,id,pad) and use d.hit so their tappable geometry also appears in Badge Studio.
Use d.row(id,y,label,last) for navigation or d.toggle(id,y,label,on) for a boolean.
Both use the full width and 49px of height. Update your state on hit and redraw.
Use d.pill(id,x,y,w,h,label,color,bg,pad,size) for rounded actions.
Every app control must fit x>=0, y>=0, x+w<=240, y+h<=240, including disabled controls.
A fingertip covers about 60px of this screen. Labelled controls (control, pill, text_action,
segments) must be at least @TAP@px wide and tall; smaller or overlapping ones fail on the badge.
Leave @GAP@px between separate controls. Text that overlaps a control or other text fails too.
Before writing, plan the 240px column top to bottom and add it up, for example: title y=4..28 (size 20),
main value y=34..94, one row of controls y=100..140, then a second row 146..186 or a list below.
A line of size s takes s px; rows of n finger-sized controls take n*46-6 px; a ring of radius r takes 2r.
If it does not add up to 240, show less: fewer lines, a smaller value, a page of the list.
Never drop a requested part to make room: when the parts do not fit one screen (a number pad, categories
and totals), use screens in sequence (enter the amount, then pick the category, then show the totals).
A progress ring is the screen's centrepiece: radius 50-70, its value inside and clear of the stroke;
text sits wholly inside a circle or wholly outside it. Use size 16 or more for anything to be read.
Game boards (tic-tac-toe, a grid of days) are not lists: draw square cells of at least @TAP@px and register
each with d.target(x,y,w,h,id); never page a board.
Lay out every group of answer buttons, keys or list rows with d.choices, never with pills placed by
hand: local below,pages=d.choices(items,top,bottom,size,cols,page). Plain labels get the IDs 1,2,3... in
order, not their text; to hit by name give {id,label,color=,bg=} or {id=,label=,color=,bg=}. It lays out finger-sized pills in cols columns (default 1,
at most 4) filling y=top..bottom. For a list that may not fit, pass page (from 1): it shows one page and adds
the last control, ID 'more', itself (draw no other); on d.hit=='more' add 1 to page (pages wrap) and redraw. Without page it fails
when they do not fit. A 3-column pad of 12 keys needs y=@PAD@..240.
Put results and feedback above the choices or below `below`, never over them.
For bottom actions and Back, use these same controls inside that area.
For text-only actions use d.text_action(id,x,y,w,h,label,color,pad,size), with the same bounds.
Do not replace controls with labels and separate hit tests to evade a layout error.
Text uses d.label(x,y,text,color,size,maxWidth,align): x is its centre by default (its left or right end with
align 'left'/'right') and y is its top; the line takes y..y+size. maxWidth cuts a longer text with '...'.
For wrap use d.lines(text,size,width,maxLines). For digits, local s,px=d.readout(value,size,width) fits the text and font size.
Rectangles use d.box(x,y,w,h,color,radius) with a numeric radius (0 for square corners).
Filled dots use d.circle(x,y,r,color,true). Outlines use d.circle(x,y,r,color,false,width).
There is no d.text or d.rect. d.line and d.arc take the same arguments as gfx.
For grouped choices use d.segments(x,y,w,h,{{id,label},...},selected_index,pad).
Reuse d.bg, d.ink, d.dim,
d.accent and d.danger.
d.render(view,paint) draws a static view once. Calling it again with the same view
skips paint, even if Lua state changed. For tap-driven screens, call
d.render(view,paint,true) after selection, a move, or an asynchronous reply.
For incremental updates call d.render(view,paint,false,0) when data changes.
Shared drawing calls mark the frame changed. Erase previous marks before drawing moved or
resized content; use a full static redraw when that is simpler than tracking old regions.
Inside paint(full), draw fixed controls on full. Draw only the controls the current state shows;
when a state shows different controls (an answer replaced by Next), call d.render(view,paint,true). Call d.layout(enabled,...) first if targets
can change and use its result as full. d.region(id,x,y,w,h,value,...) clears just that area
when its scalar values change. d.render presents automatically. No gfx.present or frame loop
is needed. For a clock use every(1000,update) and compare the displayed second or minute.
For a breathing rim, if gfx.indexed and gfx.compose exist, create glow=d.halo{period=10000,colors={...}}
once. In on('frame',fn), skip until 125 ms have elapsed, then draw app content, glow(now()),
and gfx.present() inside d.compose(function() ... end). The painter preserves touch targets.
For status colors, reuse that painter: glow(now(),colors), with a predefined color table;
omit colors to restore its original palette. Do not create painters or color tables each frame.
"""

# d.stack lays a screen out from rows (badge_scripts/lib/display.lua). Generated apps that placed every pixel themselves failed most
# tries on arithmetic (rows that do not add up, text on buttons, 38 px controls).
STACK_GUIDE = """Lay out every ordinary screen (titles, text, values, buttons, answers, lists, keypads, progress)
with d.stack: name its rows top to bottom and the library sizes, centres and spaces them, keeps buttons
finger-sized and inside the round glass. Add up no pixels and place no button or label by hand.
d.stack{row,row,...} inside paint; a nil or false row is skipped (cond and {...}). Rows:
{'title',text}; {'text',text,lines=3}; {'note',text} (small, dim); {'big',value} (a large number or word);
{'stat',label,value} (label left, value right); {'actions',{{id,label},...}} (one row of up to 3 buttons,
the first is the main one unless an item sets bg=; disabled=true shows one that cannot act now, as Pause
before Start, instead of a button that does nothing); {'choices',items,cols=,page=} (answers, menus, lists,
keypads: as d.choices, in the space left over; short answers go two a row by themselves);
{'checks',{{id,label,done=},...},page=} (a checklist: flip done on its tap); {'segments',{{id,label},...},selected}
(one mode of a few: selected is its index; d.hit gives the id to switch to, and words too long
for a switch become one button that steps to the next mode); {'dots',{true,false,...}} (marks, such as days done; not tappable);
{'ring',fraction,text,note=} (a progress ring with its value inside); {'bar',fraction}; {'box',h=,id=,draw=function(x,y,w,h) ... end}
(your own drawing in the box it is given, all of it tappable as id; no h: the space left over); {'gap',px}.
Text rows take color= and size=; buttons and choices take {id,label,color=,bg=} items. Words go in
'title', 'text' and 'note' rows, which wrap; text drawn in a 'box' is cut at its width. In a Back/Next
pair keep Back on the left and make Next the main one: give it bg=d.accent (Back then stays plain). It returns the
choices' page count. Pass page= to any list that can grow; d.hit=='more' then adds 1 to page.
A button's whole label must fit it: cols=3 or 4 only for keys of a few characters (digits, X and O);
words go one or two a row. A keypad (a 3-column pad) never pages: give it a screen with at most a title
and its value, and make its action a key (OK).
Too much for one screen fails with what took the room: show less, or use screens in sequence.
Keep the same rows from one state to the next (change a label, a colour or a value, not the row set) so the
screen does not jump; for feedback colour the answers (bg=d.accent right, bg=d.rose wrong) and show the
next action in a row that was there before. Repaint with d.render(view,paint,true) after every change;
for a running clock, every(100,fn) and repaint only when the shown text changes.
Anything where the picture is the point draws on the whole round screen (above), not in a 'box' row. Use
coordinates (the rules below) for boards and drawings: in a 'box' row beside controls, or on their own.
One screen per update: d.render clears and repaints the whole screen, so a picture drawn before it is lost
(it flashes, then the view covers it). A picture with a step or two (a comic with Next, a scene with
Restart) is the whole round screen: a tap anywhere steps on (or its left and right halves, from x, step
back and on), with a small hint drawn in the picture; the screen changes only when the tap does."""

STACK_EXAMPLE = """Example for a quiz
```lua
-- Capitals quiz
local d=use 'display'
local Q={{'France','Paris',{'Paris','Rome','Madrid','Lisbon'}},{'Japan','Tokyo',{'Seoul','Tokyo','Osaka','Kyoto'}}}
local i,score,picked=1,0,nil
local function paint()
  local q,items=Q[i],{}
  for n,a in ipairs(q[3]) do
    items[n]={id=n,label=a,bg=picked and (a==q[2] and d.accent or n==picked and d.rose) or nil}
  end
  d.stack{{'title','Capitals'},{'note',('Question %d of %d · Score %d'):format(i,#Q,score)},
    {'text','Capital of '..q[1]..'?'},{'choices',items},
    {'actions',{{'next',picked and 'Next' or 'Skip'}}}}
end
local function update() d.render('quiz',paint,true) end
update()
on('touch',function(kind,x,y)
  local id=d.hit(x,y)
  if id=='next' then i,picked=i%#Q+1,nil update()
  elseif type(id)=='number' and not picked then
    picked=id
    if Q[i][3][id]==Q[i][2] then score=score+1 end
    update()
  end
end)
```"""

# d.picker loads the picker library on its first call.
PICKER_GUIDE = """For tap-only point selection use s=d.picker{area={x,y,w,h},points=eligible,paint=paint,select=select}.
eligible is a list or a function returning {id=stable_id,x=center_x,y=center_y,label=short_name} entries.
s.draw(); on('touch',s.touch). Board games use one tap for a piece and one for a legal move. Highlight both on the board. Use chooser=true only when the user needs a list of overlapping items.
In paint draw the board and ordinary controls; add action=function(id) ... end for those controls. Call s.draw() after timer updates.
"""

FRAME_EXAMPLE = """Example for an animation on the whole round screen
```lua
-- Fireflies at night
gfx.canvas(360)
local stars,flies,sparks={}, {}, {}
for i=1,40 do stars[i]={math.random(50,310),math.random(60,250)} end
for i=1,10 do flies[i]={a=i*0.63,r=40+i*9,speed=0.5+i*0.07} end
on('touch',function(kind,x,y)
  for i=1,12 do local a=i*math.pi/6 sparks[#sparks+1]={x=x,y=y,vx=math.cos(a)*70,vy=math.sin(a)*70,life=1} end
end)
on('frame',function(dt)
  local s=math.min(dt,50)/1000
  gfx.clear('#070b1c')
  gfx.circle(180,180,170,'#0f1733',true)
  for _,p in ipairs(stars) do gfx.rect(p[1],p[2],2,2,'#7d8fc4') end
  gfx.circle(250,105,24,'#f3efcf',true) gfx.circle(240,98,5,'#dcd7b0',true)
  gfx.rect(10,262,340,40,'#13261a')
  for _,f in ipairs(flies) do
    f.a=f.a+s*f.speed
    local x,y=180+math.cos(f.a)*f.r,190+math.sin(f.a*1.7)*f.r*0.45
    gfx.circle(x,y,8,'#24401a',true) gfx.circle(x,y,4,'#b8e35a',true) gfx.circle(x,y,2,'#f6ffb0',true)
  end
  for i=#sparks,1,-1 do local p=sparks[i]
    p.x,p.y,p.vy,p.life=p.x+p.vx*s,p.y+p.vy*s,p.vy+60*s,p.life-s*1.2
    if p.life<=0 then table.remove(sparks,i) else gfx.circle(p.x,p.y,1+3*p.life,'#ffd36e',true) end
  end
  gfx.text(180,276,'Tap the sky',0x7d8fc4,16,'center')
  gfx.present()
end)
```"""

PERMISSION_API = {
    "commands": "command(name,description,fn) registers a voice command. fn(details) returns text or a table.",
    "speak": "say(text) speaks aloud while Jarvis is idle.",
    "converse": "tell(text) starts a conversation with Jarvis.",
    "internet": "fetch(url,fn) reads a public URL as r.status, r.json or r.body. picture(url,fn) shows an image.",
}

LIVE_PICKER_EXAMPLE = """For a touch board, grid or map that needs finger preview, use the live shared picker:
```lua
local d=use 'display'
local items={{id='a',x=80,y=115,w=42,h=42,label='A'},
             {id='b',x=80,y=157,w=42,h=42,label='B',reason='Unavailable'}}
local selected
local s=d.picker{live=true,points=items,
  paint=function()
    for _,p in ipairs(items) do
      d.circle(p.x,p.y,16,p.id==selected and d.accent or d.dim,false,2)
      d.label(p.x,p.y-8,p.label,d.ink,16,28)
    end
  end,
  select=function(id) selected=id end}
s.draw()
on('finger',s.finger)
```"""

LIVE_PICKER_GUIDE = """Use s=d.picker{live=true,points=items,paint=paint,select=select} for direct touch boards and maps.
s.draw(); on('finger',s.finger). Give every visible item a stable ID, center, nonoverlapping cell width and height. Set reason on an
unavailable item to explain a touch. The picker previews while held and commits once on lift.
For a 360px board set canvas=360 and area={left,top,width,height} inside y=@TOP@..@BOTTOM@. Draw nothing
above y=@STATUS@: the shell's status pill (link, timer) sits there. Supply
points in the same coordinates you draw. Optional pad extends into unclaimed space.
For scrolling implement pan(dx,dy,phase) using incremental pixel deltas; phases are start, move,
end and cancel. Restore the starting viewport on cancel. Bind only the finger handler for this picker.
Use points=function() return items end for changing moves. Call s.draw() after external state changes.
For a dense game board set snap=34: a touch goes to the nearest movable piece or legal destination
within 34px, so the whole board fits on screen without zooming or panning. Give every piece own=14 so a
touch on a piece means that piece, never a nearby destination; add pieces that cannot be chosen with a
short reason (under 20 characters). Set empty=function() returning a short reason for a touch on an
empty point that reaches no choice (for example 'General in check', 'Not a legal move', or nil), so no
touch is silent and an empty point never names a neighbouring piece. Set edge={top=30,bottom=60} so a finger
landing below the bottom row or above the top row still reaches it. With label=false,
paint(full,item,message) draws the title itself (under 18 characters). Set preview=function(item,x,y,r)
to draw the held item magnified, centred at x,y within radius r: the picker draws its backing disc and
places it clear of the finger and of the board's top edge. Do not position a magnified copy yourself."""
GEN_SYSTEM, LIVE_PICKER_GUIDE, DISPLAY_GUIDE = _zoned(GEN_SYSTEM), _zoned(LIVE_PICKER_GUIDE), _zoned(DISPLAY_GUIDE)


# The badge's own per-app store (abi/kernel.toml [lua.store]).
STORE_GUIDE = f"""Saved state: store.get(key) returns a string kept on the badge, or nil.
store.set(key,value) keeps a string through restarts, reboots and updates of this app
(value nil removes it; {P.LIMITS['app_store']} bytes per app in all, keys up to {P.LIMITS['app_store_key']} of A-Z a-z 0-9 _ . -).
It returns false and 'full' or 'unavailable' when it cannot keep it; the app still runs.
Games and anything the user would miss: save when the state settles (after a move, a score,
a setting), not every frame, and restore it at startup. Encode compactly (for example one
character per board square), check what get returns and start fresh when it does not decode.
remember/recall keep values on the Mac instead."""


LIBRARY_GUIDES = {
    "sfx": "local sfx=use 'sfx' supports sfx.play('beep'), tick, ok, error, chime, alarm, win, lose.",
    "facekit": "A face with life: local face=use 'facekit'.new(spec), then each frame on the 240 canvas "
               "face.draw({mood=m,phase=p,level=voice_level(),t=now()},dt_ms) (it draws the middle square: gfx.canvas(240)). It blinks, moves with the mood and "
               "reacts while Jarvis listens, thinks and speaks (pass phase from on('phase')). It blinks, so it never "
               "returns false: while no finger is down and nothing else moves, draw it about 5 times a second "
               "(return early until 200 ms passed), as Home's face does. spec fields, all "
               "optional: palette {bg,main,accent,dim}, background {kind}, eyes {shape,size}, mouth {shape}, "
               "moods {<mood>={color,...}}; moods: neutral, happy, sad, angry, surprised, sleepy, thinking, love.",
    "motion": "local motion=use 'motion'. Center with motion.center() when play starts. Each frame read "
              "motion.steer('tilt') for right or -motion.steer('tip') for down (-1..1). motion.pose() "
              "can be nil while starting. motion.on('shake',fn) and tilt/tip events are discrete.",
}


def gen_system(allowed, *, interaction="static"):
    """The writer's system prompt: the badge's API, its libraries' guides, what this app may use
    and one example for the caller's interaction design."""
    example = {"picker": LIVE_PICKER_EXAMPLE, "motion": MOTION_DISPLAY_EXAMPLE, "animated": FRAME_EXAMPLE,
               "background": "Leave the screen available. Use the requested event or timer."}.get(interaction, STACK_EXAMPLE)
    permitted = [api for perm, api in PERMISSION_API.items() if perm in allowed]
    budget = (f"Source limit: {P.LIMITS['script_code']} UTF-8 bytes including the app header. Lua instructions "
              f"per startup/event call: {P.LIMITS['app_event_steps']}. Per frame: {P.LIMITS['frame_steps']}.")
    return "\n".join([GEN_SYSTEM, budget, *permitted, writer._perm_note(allowed), *LIBRARY_GUIDES.values(),
                      STACK_GUIDE, DISPLAY_GUIDE, PICKER_GUIDE, LIVE_PICKER_GUIDE, STORE_GUIDE, example])


MOTION_DISPLAY_EXAMPLE = """Example for continuous steering with a control
```lua
local d=use 'display'
local motion=use 'motion'
local x,y=120,110
local function paint(full)
  if full then
    d.label(120,8,'Tilt to move',d.ink,18,220)
    d.control('center',60,192,120,40,'Center',d.accent)
  end
  local a,b=math.floor(x),math.floor(y)
  if d.region('field',0,36,240,148,a,b) then
    d.circle(a,b,8,d.accent,true)
  end
end
local function update() d.render('play',paint,false,0) end
update()
on('frame',function(dt)
  local step=math.min(dt,50)*0.2
  x=math.max(10,math.min(230,x+motion.steer('tilt')*step))
  y=math.max(46,math.min(174,y-motion.steer('tip')*step))
  update()
end)
on('touch',function(kind,xTap,yTap)
  if d.hit(xTap,yTap)=='center' then
    motion.center()
    x,y=120,110
    update()
  end
end)
```"""
