-- 中国象棋：双人对弈。点棋子，再点落点；底部可悔棋。
local d=use 'display'
local x0,y0,dx,dy=18,20,25.5,160/9   -- the bottom row clears the 40 px Undo at y=196
local pieces,selected,turn,history={},nil,1,{}
local message,winner=nil,nil
local function add(label,col,row,side,kind)
  pieces[#pieces+1]={label=label,col=col,row=row,side=side,kind=kind,alive=true}
end
local kinds={'rook','horse','elephant','advisor','general','advisor','elephant','horse','rook'}
for side=1,2 do
  local labels=side==1 and {'車','馬','相','仕','帥','仕','相','馬','車'} or
                             {'車','馬','象','士','將','士','象','馬','車'}
  for col=0,8 do add(labels[col+1],col,side==1 and 0 or 9,side,kinds[col+1]) end
  for _,col in ipairs{1,7} do add(side==1 and '炮' or '砲',col,side==1 and 2 or 7,side,'cannon') end
  for col=0,8,2 do add(side==1 and '兵' or '卒',col,side==1 and 3 or 6,side,'pawn') end
end
local function at(col,row)
  for i,p in ipairs(pieces) do if p.alive and p.col==col and p.row==row then return i,p end end
end
local function palace(side,col,row)
  return col>=3 and col<=5 and (side==1 and row<=2 or side==2 and row>=7)
end
local function path(p,col,row)
  local dc,dr=col-p.col,row-p.row
  if dc~=0 and dr~=0 then return -1 end
  local sx,sy=dc==0 and 0 or dc/math.abs(dc),dr==0 and 0 or dr/math.abs(dr)
  local n=0
  for step=1,math.max(math.abs(dc),math.abs(dr))-1 do
    if at(p.col+step*sx,p.row+step*sy) then n=n+1 end
  end
  return n
end
local function reaches(p,col,row)
  if col<0 or col>8 or row<0 or row>9 or col==p.col and row==p.row then return false end
  local _,target=at(col,row)
  if target and target.side==p.side then return false end
  local dc,dr=col-p.col,row-p.row
  local ac,ar=math.abs(dc),math.abs(dr)
  if p.kind=='rook' then return path(p,col,row)==0 end
  if p.kind=='cannon' then return path(p,col,row)==(target and 1 or 0) end
  if p.kind=='horse' then
    if ac==2 and ar==1 then return not at(p.col+dc/2,p.row) end
    if ac==1 and ar==2 then return not at(p.col,p.row+dr/2) end
    return false
  end
  if p.kind=='elephant' then
    return ac==2 and ar==2 and (p.side==1 and row<=4 or p.side==2 and row>=5)
      and not at(p.col+dc/2,p.row+dr/2)
  end
  if p.kind=='advisor' then return ac==1 and ar==1 and palace(p.side,col,row) end
  if p.kind=='general' then
    if target and target.kind=='general' and ac==0 then return path(p,col,row)==0 end
    return ac+ar==1 and palace(p.side,col,row)
  end
  local forward=p.side==1 and 1 or -1
  local crossed=p.side==1 and p.row>=5 or p.side==2 and p.row<=4
  return dc==0 and dr==forward or crossed and ar==0 and ac==1
end
local function checked(side)
  local king
  for _,p in ipairs(pieces) do if p.alive and p.side==side and p.kind=='general' then king=p break end end
  if not king then return true end
  for _,p in ipairs(pieces) do
    if p.alive and p.side~=side and reaches(p,king.col,king.row) then return true end
  end
  return false
end
local function legal(i,col,row)
  local p=pieces[i]
  if not p or not p.alive or not reaches(p,col,row) then return false end
  local _,target=at(col,row)
  local oldcol,oldrow=p.col,p.row
  p.col,p.row=col,row
  if target then target.alive=false end
  local safe=not checked(p.side)
  p.col,p.row=oldcol,oldrow
  if target then target.alive=true end
  return safe
end
local function paint()
  d.box(0,0,240,240,0xf2d9a6)
  for row=0,9 do d.line(x0,y0+row*dy,x0+8*dx,y0+row*dy,0x49351f,1) end
  for col=0,8 do
    local x=x0+col*dx
    if col==0 or col==8 then d.line(x,y0,x,y0+9*dy,0x49351f,1)
    else d.line(x,y0,x,y0+4*dy,0x49351f,1) d.line(x,y0+5*dy,x,y0+9*dy,0x49351f,1) end
  end
  for _,row in ipairs{0,7} do
    d.line(x0+3*dx,y0+row*dy,x0+5*dx,y0+(row+2)*dy,0x49351f,1)
    d.line(x0+5*dx,y0+row*dy,x0+3*dx,y0+(row+2)*dy,0x49351f,1)
  end
  d.label(120,y0+4*dy+2,'楚 河       漢 界',0x49351f,12,200)
  for row=0,9 do for col=0,8 do
    d.target(x0+(col-.5)*dx,y0+(row-.5)*dy,dx,dy,row*9+col+1)
  end end
  for i,p in ipairs(pieces) do if p.alive then
    local x,y=x0+p.col*dx,y0+p.row*dy
    local color=p.side==1 and 0xb3261e or 0x263b70
    d.circle(x,y,9,i==selected and 0xf5c542 or 0xf7e8c5,true)
    d.circle(x,y,9,color,false,1)
    d.label(x,y-7,p.label,color,14,220)
  end end
  gfx.canvas(360)                                  -- the turn, in the rim above the board
  gfx.rect(82,25,196,26,d.bg)
  d.label(180,28,message or (winner and (winner==1 and '红方胜' or '黑方胜')) or
    (turn==1 and '红方走棋' or '黑方走棋'),d.dim,16,184)
  gfx.canvas(240)
  d.pill(#history>0 and 'undo',80,196,80,40,'悔棋',#history>0 and d.ink or d.dim,nil,nil,16)
end
local function redraw() d.render('xiangqi',paint,true) end
local function tap(kind,x,y)
  if kind~='tap' and kind~='double_tap' then return end
  local id=d.hit(x,y)
  if id=='undo' then
    local move=table.remove(history)
    if move then
      local p=pieces[move.i];p.col,p.row=move.col,move.row
      if move.target then pieces[move.target].alive=true end
      turn,selected,winner,message=p.side,nil,nil,nil
      redraw()
    end
    return
  end
  if type(id)~='number' or winner then return end
  local col,row=(id-1)%9,(id-1)//9
  local hit,p=at(col,row)
  if p and p.side==turn then
    selected=selected~=hit and hit or nil
    message=nil;redraw();return
  end
  if not selected then return end
  if not legal(selected,col,row) then message='此步不可走';redraw();return end
  local moving=pieces[selected]
  history[#history+1]={i=selected,col=moving.col,row=moving.row,target=hit}
  moving.col,moving.row=col,row
  if p then p.alive=false;if p.kind=='general' then winner=turn end end
  turn,selected=3-turn,nil
  message=not winner and checked(turn) and '将军' or nil
  redraw()
end
redraw()
on('touch',tap)
