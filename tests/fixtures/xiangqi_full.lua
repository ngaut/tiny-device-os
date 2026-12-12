-- Jade Xiangqi Full: the whole board, a touch goes to the nearest legal choice
local ui=use 'ui'
local C=ui.colors
local names={R="車",H="馬",E="相",A="仕",K="帥",C="炮",P="兵",
             r="車",h="馬",e="象",a="士",k="將",c="砲",p="卒"}
local red={R=true,H=true,E=true,A=true,K=true,C=true,P=true}
local function isred(p) return p and red[p] or false end
-- A board is b[rank from the top][file]: a letter (upper case Red) or nil. The game in progress
-- survives restarts, reboots and updates: the badge keeps it in the app's store, 90 characters a
-- board ('.' empty), saved whenever Red is to move.
local function encode(b)
 local s={}
 for y=1,10 do for x=1,9 do s[#s+1]=b[y][x] or '.' end end
 return table.concat(s)
end
local function decode(s)
 if type(s)~='string' or #s~=90 or s:find('[^.rheakcpRHEAKCP]') then return nil end
 local b={}
 for y=1,10 do b[y]={} for x=1,9 do local c=s:sub(y*9-9+x,y*9-9+x) if c~='.' then b[y][x]=c end end end
 return b
end
local START='rheakaehr'..'.........'..'.c.....c.'..'p.p.p.p.p'..'.........'..
 '.........'..'P.P.P.P.P'..'.C.....C.'..'.........'..'RHEAKAEHR'
local function palace(x,y,side)
 return x>=4 and x<=6 and (side and y>=8 or not side and y<=3)
end
-- How many pieces stand between two points of a file or rank (nil off one).
local function between(b,x,y,nx,ny)
 if x~=nx and y~=ny then return nil end
 local sx,sy=nx>x and 1 or nx<x and -1 or 0,ny>y and 1 or ny<y and -1 or 0
 local n,cx,cy=0,x+sx,y+sy
 while cx~=nx or cy~=ny do
  if b[cy][cx] then n=n+1 end
  cx,cy=cx+sx,cy+sy
 end
 return n
end
local function pseudo(b,x,y,nx,ny)
 if nx<1 or nx>9 or ny<1 or ny>10 or x==nx and y==ny then return false end
 local p,q=b[y][x],b[ny][nx]
 if not p or q and isred(p)==isred(q) then return false end
 local dx,dy=nx-x,ny-y
 local ax,ay=math.abs(dx),math.abs(dy)
 local side,k=isred(p),p:upper()
 if k=='R' then return between(b,x,y,nx,ny)==0
 elseif k=='C' then return between(b,x,y,nx,ny)==(q and 1 or 0)
 elseif k=='H' then
  return (ax==2 and ay==1 or ax==1 and ay==2) and not b[y+(ay==2 and dy//2 or 0)][x+(ax==2 and dx//2 or 0)]
 elseif k=='E' then
  return ax==2 and ay==2 and not b[y+dy//2][x+dx//2] and (side and ny>=6 or not side and ny<=5)
 elseif k=='A' then return ax==1 and ay==1 and palace(nx,ny,side)
 elseif k=='K' then
  -- The Generals never face each other on an open file: each one "attacks" the other along it.
  if q and q:upper()=='K' and dx==0 then return between(b,x,y,nx,ny)==0 end
  return ax+ay==1 and palace(nx,ny,side)
 end
 local forward=side and -1 or 1
 return dx==0 and dy==forward or (side and y<=5 or not side and y>=6) and ax==1 and dy==0
end
local function king(b,side)
 for y=1,10 do for x=1,9 do
  if b[y][x]==(side and 'K' or 'k') then return x,y end
 end end
end
local function safe(b,side)
 local x,y=king(b,side)
 if not x then return false end
 for yy=1,10 do for xx=1,9 do
  local p=b[yy][xx]
  if p and isred(p)~=side and pseudo(b,xx,yy,x,y) then return false end
 end end
 return true
end
local function legal(b,x,y,nx,ny)
 if not pseudo(b,x,y,nx,ny) then return false end
 local old,p=b[ny][nx],b[y][x]
 b[ny][nx],b[y][x]=p,nil
 local ok=safe(b,isred(p))
 b[y][x],b[ny][nx]=p,old
 return ok
end
-- Every legal move of a side, {x, y, nx, ny}: each of its pieces tried on every point.
local function moves(b,side)
 local out={}
 for y=1,10 do for x=1,9 do
  local p=b[y][x]
  if p and isred(p)==side then
   for ny=1,10 do for nx=1,9 do
    if legal(b,x,y,nx,ny) then out[#out+1]={x,y,nx,ny} end
   end end
  end
 end end
 return out
end
local value={K=1000,R=9,C=4.8,H=4.3,E=2,A=2,P=1}
local english={K='General',R='Chariot',C='Cannon',H='Horse',E='Elephant',A='Advisor',P='Pawn'}
local wood,rule,redink,dark,disc=0xead8b6,0x927453,0xad3028,0x243944,0xffefcd
local teal=0x036d66

-- Squares are named by file A-I (left to right) and rank 1-10 (bottom to top).
local function sq(x,y) return string.char(64+x)..(11-y) end
local function move(b,m) b[m[4]][m[3]]=b[m[2]][m[1]]; b[m[2]][m[1]]=nil end
-- A small hand-weighted ReLU network scores material, pawn progress,
-- piece activity and exposure. Black maximizes its own side's evaluation.
local weights={{1,.18,.08,-.7},{-1,-.18,-.08,.7},{.16,.65,.25,-.4},{-.16,-.65,-.25,.4}}
local outputs={1,-1,.22,-.22}
local function net(b)
 local f={0,0,0,0}
 for y=1,10 do for x=1,9 do
  local p=b[y][x]
  if p then
   local t=p:upper();local side=isred(p) and -1 or 1
   local advance=side==1 and y-1 or 10-y
   f[1]=f[1]+side*value[t]
   if t=='P' then f[2]=f[2]+side*advance end
   if t=='H' or t=='C' or t=='R' then f[3]=f[3]+side*(4-math.abs(x-5)) end
   if t=='K' then f[4]=f[4]+side*advance end
  end
 end end
 local out=0
 for i,w in ipairs(weights) do
  local z=0;for j=1,4 do z=z+w[j]*f[j] end
  out=out+outputs[i]*math.max(0,z)
 end
 return out
end
-- ---------------------------------------------------------------- the whole board, always
-- 9 x 10 points at 27 x 23 px, inside the round screen and the app's input area.
-- No panning and no overview: every piece and every destination is on screen at once.
local SX,SY,X0,Y0=27,23,72,80
local function pos(x,y) return X0+SX*(x-1),Y0+SY*(y-1) end
-- The wood, and the board's touch area: the wood and the band below it down to the shell's strip,
-- where a finger aimed at the bottom row lands (28-49 px below it on the badge); its padding takes
-- presses 30 px above the wood and in the bottom strip too.
local BX,BY,BW,BH=58,66,244,236
local TX,TY,TW,TH,TOP,BOTTOM=58,66,244,254,30,40

local function ready(s)
 s.turn=1;s.selected=nil;s.targets={}
 s.inCheck=not safe(s.board,true)
 s.legal=king(s.board,true) and moves(s.board,true) or {}
 if #s.legal==0 then s.winner='Black wins' end
end
local function computer(s)
 local options=king(s.board,false) and moves(s.board,false) or {}
 if #options==0 then s.winner='Red wins';s.turn=1;return end
 -- Each option is tried on the board itself and taken back: a copy per option would leave
 -- the app's 256 KB of Lua memory full of garbage.
 local b,best,score=s.board,nil,-math.huge
 for _,m in ipairs(options) do
  local taken=b[m[4]][m[3]]
  move(b,m)
  local v=net(b)
  b[m[2]][m[1]],b[m[4]][m[3]]=b[m[4]][m[3]],taken
  if v>score then best,score=m,v end
 end
 move(s.board,best);s.last=best;ready(s)
end
local function piece_name(b,x,y) return english[b[y][x]:upper()] end
local function save(s)
 store.set('board',encode(s.board))
 store.set('undo',s.previous)
end
local function fresh()
 return {board=decode(START),turn=1,targets={},legal={}}
end
local function resume(s)
 local kept,undo=decode(store.get('board')),store.get('undo')
 if kept then s.board=kept;s.previous=decode(undo) and undo end
end

-- What a touch can choose now: your movable pieces; once one is selected, its destinations
-- too (and the other pieces, to switch). A touch goes to the nearest of them within SNAP px.
-- A piece owns every touch within OWN px of its centre: touching a piece means that piece,
-- never a neighbouring dot. One that cannot be chosen says why (reason).
local OWN,SNAP=14,34
local function items(s)
 local out={}
 if s.winner or s.turn~=1 then return out end
 local b,sel=s.board,s.selected
 local movable,dest={},{}
 for _,m in ipairs(s.legal) do movable[m[1]+10*m[2]]=true end
 for _,m in ipairs(s.targets) do dest[m[3]+10*m[4]]=m end
 for y=1,10 do for x=1,9 do
  local key,p=x+10*y,b[y][x]
  local px,py=pos(x,y)
  local m=dest[key]
  if m then
   local what=piece_name(b,sel[1],sel[2])..' '..sq(sel[1],sel[2])
   -- The round screen's title fits about 18 characters: a capture names only its prey.
   local label=p and ('Take the '..english[p:upper()]) or (what..' to '..sq(x,y))
   out[#out+1]={x=px,y=py,cell={x,y},label=label,move=m,own=p and OWN or nil}
  elseif p and not isred(p) then
   out[#out+1]={x=px,y=py,cell={x,y},own=OWN,reason="Black's "..english[p:upper()]}
  elseif p then
   local it={x=px,y=py,at={x,y},cell={x,y},own=OWN}
   if not movable[key] then
    it.reason=s.inCheck and 'General in check' or (english[p:upper()]..' is blocked')
   elseif sel and sel[1]==x and sel[2]==y then
    it.label='Put the '..english[p:upper()]..' down'
   else
    it.label=english[p:upper()]..' '..sq(x,y)
   end
   out[#out+1]=it
  end
 end end
 return out
end

-- The choice for a touch at screen x, y: an item (with a reason when it cannot be chosen), or
-- nil and why. A touch beyond the board's edges is nothing; one in its margins or below it counts
-- at the nearest row or file, so a finger landing low on the bottom row still reaches it.
local function resolve(s,x,y)
 if x<TX or x>=TX+TW or y<TY-TOP or y>=TY+TH+BOTTOM then return nil end
 local L,T=pos(1,1)
 local R,B=pos(9,10)
 x,y=math.max(L,math.min(R,x)),math.max(T,math.min(B,y))
 local list=items(s)
 local best,bd=nil,math.huge
 for _,it in ipairs(list) do
  local d=(it.x-x)^2+(it.y-y)^2
  if it.own and d<=it.own^2 and d<bd then best,bd=it,d end
 end
 if best then return best end
 for _,it in ipairs(list) do
  local d=(it.x-x)^2+(it.y-y)^2
  if not it.reason and d<=SNAP^2 and d<bd then best,bd=it,d end
 end
 if best then return best end
 -- A touch on an empty point that reaches no choice says why, never naming a neighbour.
 if s.winner or s.turn~=1 then return nil end
 if s.inCheck then return nil,'General in check' end
 if s.selected then return nil,'Not a legal move' end
end

local function choose(s,it,fx)
 if it.move then
  s.previous=encode(s.board)
  move(s.board,it.move)
  s.turn=0;s.selected=nil;s.targets={};s.last=nil
  fx.after(250,'reply')
 elseif s.selected and s.selected[1]==it.at[1] and s.selected[2]==it.at[2] then
  s.selected=nil;s.targets={}
 else
  s.selected={it.at[1],it.at[2]};s.targets={}
  for _,m in ipairs(s.legal) do if m[1]==it.at[1] and m[2]==it.at[2] then s.targets[#s.targets+1]=m end end
 end
end

-- While the finger is down the title says what lifting it will do (the finger hides the board).
local function preview(s,x,y)
 local it,why=resolve(s,x,y)
 s.focus,s.message=it,it and it.reason or why
end
-- Lifting chooses what was previewed there; a reason or an empty point's answer stays on screen.
local function lift(s,x,y,fx)
 local it,why=resolve(s,x,y)
 s.focus,s.message=nil,it and it.reason or why
 if it and not it.reason then choose(s,it,fx) end
end

-- The board: wood, lines, pieces and marks. Painted again only when one of them changes.
local function paint(s)
 local b=s.board
 local function at(x,y) local px,py=pos(x,y) return px-BX,py-BY end
 gfx.rect(0,0,BW,BH,wood,14)
 local L,T=at(1,1)
 local R,B=at(9,10)
 for y=1,10 do local _,yy=at(1,y);gfx.line(L,yy,R,yy,rule,1) end
 local _,r5=at(1,5)
 local _,r6=at(1,6)
 for x=1,9 do
  local xx=at(x,1)
  if x==1 or x==9 then gfx.line(xx,T,xx,B,rule,1)
  else gfx.line(xx,T,xx,r5,rule,1);gfx.line(xx,r6,xx,B,rule,1) end
 end
 for _,c in ipairs({{4,1,6,3},{6,1,4,3},{4,8,6,10},{6,8,4,10}}) do
  local ax,ay=at(c[1],c[2]);local bx,by=at(c[3],c[4]);gfx.line(ax,ay,bx,by,rule,1)
 end
 gfx.text(126-BX,r5+3,'楚 河',rule,16,'center');gfx.text(234-BX,r5+3,'汉 界',rule,16,'center')
 -- the opponent's last move: where it came from and where it went
 if s.last then
  local fx,fy=at(s.last[1],s.last[2]);gfx.circle(fx,fy,5,rule,false,2)
  local tx,ty=at(s.last[3],s.last[4]);gfx.circle(tx,ty,13,rule,false,2)
 end
 for y=1,10 do for x=1,9 do
  local p=b[y][x]
  if p then
   local xx,yy=at(x,y);local ink=isred(p) and redink or dark
   gfx.circle(xx,yy,11,disc,true);gfx.circle(xx,yy,11,ink,false,2)
   gfx.text(xx,yy-8,names[p],ink,16,'center')
  end
 end end
 -- In check, the General in danger is ringed so the reason is on the board.
 if s.inCheck and not s.winner then
  local kx,ky=king(b,true)
  if kx then local xx,yy=at(kx,ky);gfx.circle(xx,yy,15,0xe0201a,false,3) end
 end
 if s.selected then local xx,yy=at(s.selected[1],s.selected[2]);gfx.circle(xx,yy,13,teal,false,3) end
 for _,m in ipairs(s.targets) do
  local xx,yy=at(m[3],m[4])
  if b[m[4]][m[3]] then gfx.circle(xx,yy,13,teal,false,2) else gfx.circle(xx,yy,5,teal,true) end
 end
end
-- What the board shows, as text: the canvas repaints when it changes.
local function rev(s)
 local r={encode(s.board),s.inCheck and 'c' or '',s.winner or ''}
 if s.selected then r[#r+1]=sq(s.selected[1],s.selected[2]) end
 for _,m in ipairs(s.targets) do r[#r+1]=sq(m[3],m[4]) end
 if s.last then r[#r+1]=table.concat(s.last,',') end
 return table.concat(r,' ')
end

-- The held choice: a ring on the board and a magnified copy where the finger cannot hide it,
-- 54 px above it, or beside or below it on the top rows (clear of the title above the board and
-- inside the round screen).
local LOUPE,AWAY=27,54
local function loupe_at(x,y)
 local toward=x<=180 and 1 or -1
 local spots={{0,-AWAY},{toward*41,-41},{-toward*41,-41},{toward*58,0},{-toward*58,0},
  {toward*41,41},{-toward*41,41},{0,58}}
 for _,d in ipairs(spots) do
  local cx,cy=x+d[1],y+d[2]
  if cy-LOUPE>=BY and (cx-180)^2+(cy-180)^2<=(170-LOUPE)^2 then return cx,cy end
 end
 return x,y-AWAY
end
local function held(s,out)
 local it=s.focus
 local color=it.reason and C.warn or C.accent
 out[#out+1]=ui.circle{x=it.x,y=it.y,r=19,color=color,width=3}
 local cx,cy=loupe_at(it.x,it.y)
 out[#out+1]=ui.circle{x=cx,y=cy,r=LOUPE-3,color=disc,fill=true}
 out[#out+1]=ui.circle{x=cx,y=cy,r=LOUPE,color=color,width=3}
 local p=s.board[it.cell[2]][it.cell[1]]
 if p then
  out[#out+1]=ui.label{x=cx,y=cy-16,text=names[p],color=isred(p) and redink or dark,size=32,align='center'}
 else
  out[#out+1]=ui.label{x=cx,y=cy-10,text=sq(it.cell[1],it.cell[2]),color=color,size=20,align='center'}
 end
end

local function title(s)
 if s.message then return s.message,C.warn end
 if s.focus then return s.focus.label,C.accent end
 if s.winner then return s.winner,C.ink end
 if s.turn~=1 then return 'Black is thinking',C.dim end
 if s.selected then return piece_name(s.board,s.selected[1],s.selected[2])..' '..sq(s.selected[1],s.selected[2]),C.ink end
 return s.inCheck and 'Check! Red to play' or 'Red to play',C.ink
end

ui.app{
 full=true,
 init=function()
  local s=fresh() resume(s) ready(s)
  return s
 end,
 view=function(s)
  local out={w=360,h=360,
   ui.canvas{x=BX,y=BY,w=BW,h=BH,rev=rev(s),draw=function() paint(s) end},
   ui.target{x=TX,y=TY,w=TW,h=TH,id='board',drag=true,pad={top=TOP,bottom=BOTTOM}},
  }
  if s.focus then held(s,out) end
  local t,color=title(s)
  out[#out+1]=ui.label{x=180,y=30,text=t,color=color,size=20,align='center'}
  local hint=s.winner and 'Game over' or s.selected and 'Touch a dot, lift to move' or 'Touch a piece, lift to pick'
  out[#out+1]=ui.label{x=180,y=304,text=hint,color=C.dim,size=16,align='center'}
  -- Undo sits beside the board, away from the pieces; New game only when it is over.
  if s.previous and s.turn==1 and not s.winner then
   out[#out+1]=ui.button{x=4,y=152,w=50,h=56,id='undo',label='Undo',size=16}
  end
  if s.winner then
   out[#out+1]=ui.rect{x=306,y=152,w=50,h=56,color=C.surface,radius=14}
   out[#out+1]=ui.label{x=331,y=162,text='New',size=16,align='center'}
   out[#out+1]=ui.label{x=331,y=182,text='game',size=16,align='center'}
   out[#out+1]=ui.target{x=306,y=152,w=50,h=56,id='new'}
  end
  return ui.group(out)
 end,
 update=function(s,e,fx)
  if e.type=='drag' then
   local x,y=TX+e.lx,TY+e.ly
   if e.phase=='down' then s.lifted=false preview(s,x,y)
   elseif e.phase=='move' then preview(s,x,y)
   elseif e.phase=='up' then s.lifted=true lift(s,x,y,fx)
   else s.focus,s.message=nil,nil end             -- the press became a system swipe
  elseif e.type=='tap' or e.type=='double_tap' then
   if e.tap=='board' then
    -- The lift already chose; a tap with no press before it (the badge's check) chooses here.
    if s.lifted then s.lifted=false else lift(s,TX+e.lx,TY+e.ly,fx) end
   elseif e.tap=='undo' and s.previous and s.turn==1 then
    s.board=decode(s.previous);s.previous=nil;s.last=nil;s.winner=nil;s.message=nil;ready(s);save(s)
   elseif e.tap=='new' and s.winner then
    s.board=decode(START);s.previous=nil;s.last=nil;s.winner=nil;s.message=nil;ready(s);save(s)
   else
    s.message=nil
   end
  elseif e.type=='reply' then
   computer(s);save(s)
  end
 end,
}
