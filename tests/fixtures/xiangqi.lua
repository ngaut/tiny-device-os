-- 中国象棋：双人对弈。点棋子，再点落点；底部可悔棋。
local ui=use 'ui'
local C=ui.colors
local x0,y0,dx,dy=20,36,25,17                 -- the bottom row clears the 40 px Undo at y=196
local BOARD_Y,BOARD_H=24,170                  -- the board's canvas, which takes its taps
local kinds={'rook','horse','elephant','advisor','general','advisor','elephant','horse','rook'}
local function setup()
  local pieces={}
  local function add(label,col,row,side,kind)
    pieces[#pieces+1]={label=label,col=col,row=row,side=side,kind=kind,alive=true}
  end
  for side=1,2 do
    local labels=side==1 and {'車','馬','相','仕','帥','仕','相','馬','車'} or
                               {'車','馬','象','士','將','士','象','馬','車'}
    for col=0,8 do add(labels[col+1],col,side==1 and 0 or 9,side,kinds[col+1]) end
    for _,col in ipairs{1,7} do add(side==1 and '炮' or '砲',col,side==1 and 2 or 7,side,'cannon') end
    for col=0,8,2 do add(side==1 and '兵' or '卒',col,side==1 and 3 or 6,side,'pawn') end
  end
  return {pieces=pieces,turn=1,history={}}
end
local function at(s,col,row)
  for i,p in ipairs(s.pieces) do if p.alive and p.col==col and p.row==row then return i,p end end
end
local function palace(side,col,row)
  return col>=3 and col<=5 and (side==1 and row<=2 or side==2 and row>=7)
end
local function path(s,p,col,row)
  local dc,dr=col-p.col,row-p.row
  if dc~=0 and dr~=0 then return -1 end
  local sx,sy=dc==0 and 0 or dc//math.abs(dc),dr==0 and 0 or dr//math.abs(dr)
  local n=0
  for step=1,math.max(math.abs(dc),math.abs(dr))-1 do
    if at(s,p.col+step*sx,p.row+step*sy) then n=n+1 end
  end
  return n
end
local function reaches(s,p,col,row)
  if col<0 or col>8 or row<0 or row>9 or col==p.col and row==p.row then return false end
  local _,target=at(s,col,row)
  if target and target.side==p.side then return false end
  local dc,dr=col-p.col,row-p.row
  local ac,ar=math.abs(dc),math.abs(dr)
  if p.kind=='rook' then return path(s,p,col,row)==0 end
  if p.kind=='cannon' then return path(s,p,col,row)==(target and 1 or 0) end
  if p.kind=='horse' then
    if ac==2 and ar==1 then return not at(s,p.col+dc//2,p.row) end
    if ac==1 and ar==2 then return not at(s,p.col,p.row+dr//2) end
    return false
  end
  if p.kind=='elephant' then
    return ac==2 and ar==2 and (p.side==1 and row<=4 or p.side==2 and row>=5)
      and not at(s,p.col+dc//2,p.row+dr//2)
  end
  if p.kind=='advisor' then return ac==1 and ar==1 and palace(p.side,col,row) end
  if p.kind=='general' then
    if target and target.kind=='general' and ac==0 then return path(s,p,col,row)==0 end
    return ac+ar==1 and palace(p.side,col,row)
  end
  local forward=p.side==1 and 1 or -1
  local crossed=p.side==1 and p.row>=5 or p.side==2 and p.row<=4
  return dc==0 and dr==forward or crossed and ar==0 and ac==1
end
local function checked(s,side)
  local king
  for _,p in ipairs(s.pieces) do if p.alive and p.side==side and p.kind=='general' then king=p break end end
  if not king then return true end
  for _,p in ipairs(s.pieces) do
    if p.alive and p.side~=side and reaches(s,p,king.col,king.row) then return true end
  end
  return false
end
local function legal(s,i,col,row)
  local p=s.pieces[i]
  if not p or not p.alive or not reaches(s,p,col,row) then return false end
  local _,target=at(s,col,row)
  local oldcol,oldrow=p.col,p.row
  p.col,p.row=col,row
  if target then target.alive=false end
  local safe=not checked(s,p.side)
  p.col,p.row=oldcol,oldrow
  if target then target.alive=true end
  return safe
end
-- The board, drawn again when a piece moves or the selection changes.
local function paint(s)
  local ink=0x49351f
  local function y(row) return y0+row*dy-BOARD_Y end
  gfx.rect(0,0,240,BOARD_H,0xf2d9a6,12)
  for row=0,9 do gfx.line(x0,y(row),x0+8*dx,y(row),ink,1) end
  for col=0,8 do
    local x=x0+col*dx
    if col==0 or col==8 then gfx.line(x,y(0),x,y(9),ink,1)
    else gfx.line(x,y(0),x,y(4),ink,1) gfx.line(x,y(5),x,y(9),ink,1) end
  end
  for _,row in ipairs{0,7} do
    gfx.line(x0+3*dx,y(row),x0+5*dx,y(row+2),ink,1)
    gfx.line(x0+5*dx,y(row),x0+3*dx,y(row+2),ink,1)
  end
  gfx.text(120,y(4)+2,'楚 河       漢 界',ink,12,'center')
  for i,p in ipairs(s.pieces) do if p.alive then
    local px,py=x0+p.col*dx,y(p.row)
    local color=p.side==1 and 0xb3261e or 0x263b70
    gfx.circle(px,py,8,i==s.selected and 0xf5c542 or 0xf7e8c5,true)
    gfx.circle(px,py,8,color,false,1)
    gfx.text(px,py-7,p.label,color,14,'center')
  end end
end
local function rev(s)
  local r={s.selected or 0}
  for _,p in ipairs(s.pieces) do r[#r+1]=p.alive and p.col..p.row or '-' end
  return table.concat(r,' ')
end

ui.app{
  init=setup,
  view=function(s)
    local status=s.message or (s.winner and (s.winner==1 and '红方胜' or '黑方胜')) or
      (s.turn==1 and '红方走棋' or '黑方走棋')
    local undo=#s.history>0
    return ui.group{w=240,h=240,
      ui.label{x=120,y=4,text=status,color=C.dim,size=16,align='center'},
      ui.canvas{x=0,y=BOARD_Y,w=240,h=BOARD_H,id='board',rev=rev(s),draw=function() paint(s) end},
      ui.button{x=80,y=196,w=80,h=40,id=undo and 'undo' or nil,label='悔棋',size=16,color=undo and C.ink or C.edge},
    }
  end,
  update=function(s,e)
    if e.type~='tap' and e.type~='double_tap' then return end
    if e.tap=='undo' then
      local move=table.remove(s.history)
      if move then
        local p=s.pieces[move.i];p.col,p.row=move.col,move.row
        if move.target then s.pieces[move.target].alive=true end
        s.turn,s.selected,s.winner,s.message=p.side,nil,nil,nil
      end
      return
    end
    if e.tap~='board' or s.winner then return end
    -- The nearest point to the tap, within half a step of it.
    local col=math.floor((e.lx-x0)/dx+.5)
    local row=math.floor((e.ly+BOARD_Y-y0)/dy+.5)
    if col<0 or col>8 or row<0 or row>9 then return end
    local hit,p=at(s,col,row)
    if p and p.side==s.turn then
      s.selected=s.selected~=hit and hit or nil
      s.message=nil
      return
    end
    if not s.selected then s.message='先点己方棋子' return end
    if not legal(s,s.selected,col,row) then s.message='此步不可走' return end
    local moving=s.pieces[s.selected]
    s.history[#s.history+1]={i=s.selected,col=moving.col,row=moving.row,target=hit}
    moving.col,moving.row=col,row
    if p then p.alive=false if p.kind=='general' then s.winner=s.turn end end
    s.turn,s.selected=3-s.turn,nil
    s.message=not s.winner and checked(s,s.turn) and '将军' or nil
  end,
}
