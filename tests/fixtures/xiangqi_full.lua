-- Jade Xiangqi Full: the whole board, a touch goes to the nearest legal choice
local d=use 'display'
local board,turn,selected,targets,gameover={},1,nil,{},false
local names={R="車",H="馬",E="相",A="仕",K="帥",C="炮",P="兵",
             r="車",h="馬",e="象",a="士",k="將",c="砲",p="卒"}
local red={R=true,H=true,E=true,A=true,K=true,C=true,P=true}
local function isred(p) return p and red[p] or false end
local function inside(x,y) return x>=1 and x<=9 and y>=1 and y<=10 end
local function copy(b)
 local q={}
 for y=1,10 do q[y]={} for x=1,9 do q[y][x]=b[y][x] end end
 return q
end
local function setup()
 board={}
 for y=1,10 do board[y]={} end
 local back={'r','h','e','a','k','a','e','h','r'}
 for x=1,9 do board[1][x]=back[x]; board[10][x]=back[x]:upper() end
 board[3][2]='c'; board[3][8]='c'; board[8][2]='C'; board[8][8]='C'
 for x=1,9,2 do board[4][x]='p'; board[7][x]='P' end
 turn=1; selected=nil; targets={}; gameover=false
end
local function palace(x,y,side)
 return x>=4 and x<=6 and (side and y>=8 and y<=10 or not side and y>=1 and y<=3)
end
local function clearpath(b,x,y,nx,ny)
 local dx=(nx>x and 1 or nx<x and -1 or 0)
 local dy=(ny>y and 1 or ny<y and -1 or 0)
 local cx,cy=x+dx,y+dy
 while cx~=nx or cy~=ny do
  if b[cy][cx] then return false end
  cx=cx+dx; cy=cy+dy
 end
 return true
end
local function pseudo(b,x,y,nx,ny)
 if not inside(nx,ny) then return false end
 local p=b[y][x]
 if not p or (b[ny][nx] and isred(p)==isred(b[ny][nx])) then return false end
 local dx,dy=nx-x,ny-y
 local ax,ay=math.abs(dx),math.abs(dy)
 local side=isred(p)
 if p=='R' or p=='r' then
  return (dx==0 or dy==0) and clearpath(b,x,y,nx,ny)
 elseif p=='C' or p=='c' then
  if dx~=0 and dy~=0 then return false end
  local count=0
  local sx=dx==0 and 0 or (dx>0 and 1 or -1)
  local sy=dy==0 and 0 or (dy>0 and 1 or -1)
  local cx,cy=x+sx,y+sy
  while cx~=nx or cy~=ny do
   if b[cy][cx] then count=count+1 end
   cx=cx+sx; cy=cy+sy
  end
  return b[ny][nx] and count==1 or not b[ny][nx] and count==0
 elseif p=='H' or p=='h' then
  if not ((ax==2 and ay==1) or (ax==1 and ay==2)) then return false end
  return not b[y+(ay==2 and dy//2 or 0)][x+(ax==2 and dx//2 or 0)]
 elseif p=='E' or p=='e' then
  if ax~=2 or ay~=2 or b[y+dy/2][x+dx/2] then return false end
  return (side and ny>=6) or (not side and ny<=5)
 elseif p=='A' or p=='a' then
  return ax==1 and ay==1 and palace(nx,ny,side)
 elseif p=='K' or p=='k' then
  if dx==0 and dy==0 then return false end
  if dx==0 and b[ny][nx] and (b[ny][nx]=='K' or b[ny][nx]=='k') then
   return clearpath(b,x,y,nx,ny)
  end
  return ax+ay==1 and palace(nx,ny,side)
 elseif p=='P' or p=='p' then
  local forward=side and -1 or 1
  return dx==0 and dy==forward or
   (side and y<=5 or not side and y>=6) and ax==1 and dy==0
 end
 return false
end
local function king(b,side)
 for y=1,10 do for x=1,9 do
  if b[y][x]==(side and 'K' or 'k') then return x,y end
 end end
end
local function attacked(b,x,y,byred)
 for yy=1,10 do for xx=1,9 do
  local p=b[yy][xx]
  if p and isred(p)==byred and pseudo(b,xx,yy,x,y) then return true end
 end end
 return false
end
local function safe(b,side)
 local x,y=king(b,side)
 if not x then return false end
 if attacked(b,x,y,not side) then return false end
 local bx,by=king(b,not side)
 if bx==x then
  local clear=true
  for yy=math.min(y,by)+1,math.max(y,by)-1 do
   if b[yy][x] then clear=false end
  end
  if clear then return false end
 end
 return true
end
local function legal(b,x,y,nx,ny)
 if x==nx and y==ny or not pseudo(b,x,y,nx,ny) then return false end
 local old,p=b[ny][nx],b[y][x]
 b[ny][nx],b[y][x]=p,nil
 local ok=safe(b,isred(p))
 b[y][x],b[ny][nx]=p,old
 return ok
end
local steps={
 H={{-2,-1},{-2,1},{2,-1},{2,1},{-1,-2},{1,-2},{-1,2},{1,2}},
 E={{-2,-2},{2,-2},{-2,2},{2,2}},A={{-1,-1},{1,-1},{-1,1},{1,1}},
 K={{0,-1},{0,1},{-1,0},{1,0}},P={{0,-1},{0,1},{-1,0},{1,0}}}
local function moves(b,side)
 local out={}
 local function add(x,y,nx,ny)
  if legal(b,x,y,nx,ny) then out[#out+1]={x,y,nx,ny} end
 end
 for y=1,10 do for x=1,9 do
  local p=b[y][x]
  if p and isred(p)==side then
   local kind=p:upper()
   if kind=='R' or kind=='C' then
    for nx=1,9 do if nx~=x then add(x,y,nx,y) end end
    for ny=1,10 do if ny~=y then add(x,y,x,ny) end end
   else
    for _,v in ipairs(steps[kind]) do add(x,y,x+v[1],y+v[2]) end
    if kind=='K' then
     local kx,ky=king(b,not side)
     if kx==x and math.abs(ky-y)>1 then add(x,y,kx,ky) end
    end
   end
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
  out=out+({1,-1,.22,-.22})[i]*math.max(0,z)
 end
 return out
end
-- ---------------------------------------------------------------- the whole board, always
-- 9 x 10 points at 27 x 23 px, inside the round screen and the app's input area (y 60..299).
-- No panning and no overview: every piece and every destination is on screen at once.
local SX,SY,X0,Y0=27,23,72,80
local function pos(x,y) return X0+SX*(x-1),Y0+SY*(y-1) end
local legalMoves,previous,last,winner={},nil,nil,nil
local screen,inCheck
local function ready()
 turn=1;selected=nil;targets={}
 inCheck=not safe(board,true)
 legalMoves=king(board,true) and moves(board,true) or {}
 if #legalMoves==0 then winner='Black wins' end
end
local function computer()
 local options=king(board,false) and moves(board,false) or {}
 if #options==0 then winner='Red wins';turn=1;return end
 local best,score=nil,-math.huge
 for _,m in ipairs(options) do
  local q=copy(board);move(q,m)
  local v=net(q)
  if v>score then best,score=m,v end
 end
 move(board,best);last=best;ready()
end
local function piece_name(x,y) return english[board[y][x]:upper()] end
-- The game in progress survives restarts, reboots and updates: the badge keeps it in
-- the app's store, 90 characters a board ('.' empty), saved whenever Red is to move.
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
local function save()
 store.set('board',encode(board))
 store.set('undo',previous and encode(previous) or nil)
end

-- Touch targets: only what can be chosen now. Your movable pieces; once one is
-- selected, its destinations too (and the other pieces, to switch). The shared
-- picker sends a touch to the nearest of them (snap), previews it while the
-- finger is down and commits it once on lift; sliding off the board cancels.
-- A piece owns every touch within OWN px of its centre: touching a piece means
-- that piece, never a neighbouring dot. One that cannot be chosen says why.
local OWN=14
local function items()
 local out={}
 if winner or turn~=1 then return out end
 local movable,dest={},{}
 for _,m in ipairs(legalMoves) do movable[m[1]+10*m[2]]=true end
 for _,m in ipairs(targets) do dest[m[3]+10*m[4]]=m end
 for y=1,10 do for x=1,9 do
  local key,p=x+10*y,board[y][x]
  local px,py=pos(x,y)
  local m=dest[key]
  if m then
   local what=piece_name(selected[1],selected[2])..' '..sq(selected[1],selected[2])
   -- The round screen's title fits about 18 characters: a capture names only its prey.
   local label=p and ('Take the '..english[p:upper()]) or (what..' to '..sq(x,y))
   out[#out+1]={id='m'..key,x=px,y=py,w=30,h=30,cell={x,y},label=label,move=m,own=p and OWN or nil}
  elseif p and not isred(p) then
   out[#out+1]={id='b'..key,x=px,y=py,w=30,h=30,cell={x,y},own=OWN,reason="Black's "..english[p:upper()]}
  elseif p then
   local item={id='p'..key,x=px,y=py,w=30,h=30,at={x,y},cell={x,y},own=OWN}
   if not movable[key] then
    item.reason=inCheck and 'General in check' or (english[p:upper()]..' is blocked')
   elseif selected and selected[1]==x and selected[2]==y then
    item.label='Put the '..english[p:upper()]..' down'
   else
    item.label=english[p:upper()]..' '..sq(x,y)
   end
   out[#out+1]=item
  end
 end end
 return out
end

-- While the finger is down, a magnified copy of the square it will choose
-- floats above it (beside it on the top rows), where the finger cannot hide it.
local function loupe(f)
 local x,y=f.cell[1],f.cell[2]
 local p=board[y][x]
 local cx,cy=f.x,f.y-54
 if cy<62 then cx,cy=f.x+(f.x<180 and 58 or -58),f.y+8 end
 local dx,dy=cx-180,cy-180
 local dist=math.sqrt(dx*dx+dy*dy)
 if dist>150 then cx,cy=180+dx*150/dist,180+dy*150/dist end
 cx,cy=math.floor(cx+0.5),math.floor(cy+0.5)
 local edge=f.reason and d.warn or d.accent
 d.circle(cx,cy,27,d.surface,true);d.circle(cx,cy,27,edge,false,3)
 if p then
  local ink=isred(p) and redink or dark
  d.circle(cx,cy,22,disc,true);d.circle(cx,cy,22,ink,false,2)
  d.label(cx,cy-16,names[p],ink,32,40)
 else
  d.label(cx,cy-10,sq(x,y),edge,20,48)
 end
end

local function paint(full,focus,message)
 gfx.canvas(360)
 gfx.clear(d.bg)
 d.box(58,66,244,235,wood,14)
 local L,T=pos(1,1)
 local R,B=pos(9,10)
 for y=1,10 do local _,yy=pos(1,y);d.line(L,yy,R,yy,rule,1) end
 for x=1,9 do
  local xx=pos(x,1)
  if x==1 or x==9 then d.line(xx,T,xx,B,rule,1)
  else
   local _,r5=pos(1,5);local _,r6=pos(1,6)
   d.line(xx,T,xx,r5,rule,1);d.line(xx,r6,xx,B,rule,1)
  end
 end
 for _,c in ipairs({{4,1,6,3},{6,1,4,3},{4,8,6,10},{6,8,4,10}}) do
  local ax,ay=pos(c[1],c[2]);local bx,by=pos(c[3],c[4]);d.line(ax,ay,bx,by,rule,1)
 end
 local _,r5=pos(1,5)
 d.label(126,r5+3,'楚 河',rule,16,80);d.label(234,r5+3,'汉 界',rule,16,80)
 -- the opponent's last move: where it came from and where it went
 if last then
  local fx,fy=pos(last[1],last[2]);d.circle(fx,fy,5,rule,false,2)
  local tx,ty=pos(last[3],last[4]);d.circle(tx,ty,13,rule,false,2)
 end
 for y=1,10 do for x=1,9 do
  local p=board[y][x]
  if p then
   local xx,yy=pos(x,y);local ink=isred(p) and redink or dark
   d.circle(xx,yy,11,disc,true);d.circle(xx,yy,11,ink,false,2)
   d.label(xx,yy-8,names[p],ink,16,22)
  end
 end end
 -- In check, the General in danger is ringed so the reason is on the board.
 if inCheck and not winner then
  for y=8,10 do for x=4,6 do
   if board[y][x]=='K' then local xx,yy=pos(x,y);d.circle(xx,yy,15,0xe0201a,false,3) end
  end end
 end
 if selected then local xx,yy=pos(selected[1],selected[2]);d.circle(xx,yy,13,teal,false,3) end
 for _,m in ipairs(targets) do
  local xx,yy=pos(m[3],m[4])
  if board[m[4]][m[3]] then d.circle(xx,yy,13,teal,false,2) else d.circle(xx,yy,5,teal,true) end
 end
 if focus then loupe(focus) end
 -- The title says what lifting the finger will do: the finger hides the board.
 local title,color=nil,d.ink
 if message then title,color=message,d.warn
 elseif focus then title,color=focus.label,d.accent
 elseif winner then title=winner
 elseif turn~=1 then title,color='Black is thinking',d.dim
 elseif selected then title=piece_name(selected[1],selected[2])..' '..sq(selected[1],selected[2])
 else title=inCheck and 'Check! Red to play' or 'Red to play' end
 d.label(180,30,title,color,20,196)
 local hint=winner and 'Game over' or selected and 'Touch a dot, lift to move' or 'Touch a piece, lift to pick'
 d.label(180,304,hint,d.dim,16,220)
 -- Undo sits beside the board, away from the pieces; New game only when it is over.
 if previous and turn==1 and not winner then
  d.box(4,152,50,56,d.surface,14);d.label(29,172,'Undo',d.ink,16,46)
  d.screen_target(4,152,50,56,'undo')
 end
 if winner then
  d.box(306,152,50,56,d.surface,14);d.label(331,164,'New',d.ink,16,46);d.label(331,182,'game',d.ink,16,46)
  d.screen_target(306,152,50,56,'new')
 end
end

local function choose(id,item)
 if item.move then
  local m=item.move
  previous=copy(board)
  move(board,m)
  turn=0;selected=nil;targets={};last=nil
  after(250,function() computer();save();screen.draw() end)
 elseif selected and selected[1]==item.at[1] and selected[2]==item.at[2] then
  selected=nil;targets={}
 else
  selected={item.at[1],item.at[2]};targets={}
  for _,m in ipairs(legalMoves) do if m[1]==item.at[1] and m[2]==item.at[2] then targets[#targets+1]=m end end
 end
end

screen=d.picker{
 live=true,canvas=360,area={58,66,244,234},points=items,paint=paint,
 snap=34,edge={top=30,bottom=60},label=false,select=choose,
 -- A touch on an empty point that reaches no choice says why, never naming a neighbour.
 empty=function()
  if winner or turn~=1 then return nil end
  if inCheck then return 'General in check' end
  if selected then return 'Not a legal move' end
 end,
 action=function(id)
  if id=='undo' and previous and turn==1 then board=previous;previous=nil;last=nil;winner=nil;ready();save()
  elseif id=='new' and winner then setup();previous=nil;last=nil;winner=nil;ready();save()
  else return false end
 end
}
local function resume()
 local kept=decode(store.get('board'))
 if kept then board=kept;previous=decode(store.get('undo')) end
end
setup();resume();ready();screen.draw()
on('finger',screen.finger)
