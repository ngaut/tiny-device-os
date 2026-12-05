-- Chinese chess board: tap a piece to select it. Rendering example, not a rules engine.
gfx.canvas(360)
local pieces={}
local function add(row,col,label,red)
  pieces[#pieces+1]={row=row,col=col,label=label,red=red}
end
local back={'车','马','象','士','将','士','象','马','车'}
local redBack={'车','马','相','士','帅','士','相','马','车'}
for col=0,8 do add(0,col,back[col+1],false) add(9,col,redBack[col+1],true) end
for _,row in ipairs{2,7} do
  add(row,1,'炮',row==7) add(row,7,'炮',row==7)
end
for col=0,8,2 do add(3,col,'卒',false) add(6,col,'兵',true) end
local selected
local function paint()
  local shapes={{'fill',0x16202b},{'rect',60,55,240,250,0xe9c991,true}}
  local function line(x,y,a,b) shapes[#shapes+1]={'line',x,y,a,b,0x674529,1} end
  for row=0,9 do line(72,72+24*row,288,72+24*row) end
  for col=0,8 do
    local x=72+27*col
    if col==0 or col==8 then line(x,72,x,288)
    else line(x,72,x,168) line(x,192,x,288) end
  end
  for _,y in ipairs{72,240} do line(153,y,207,y+48) line(207,y,153,y+48) end
  shapes[#shapes+1]={'text',126,171,'楚河',0x674529,16,'center'}
  shapes[#shapes+1]={'text',234,171,'汉界',0x674529,16,'center'}
  for i,p in ipairs(pieces) do
    local x,y=72+27*p.col,72+24*p.row
    shapes[#shapes+1]={'circle',x,y,11,selected==i and 0x68e3ce or 0xffe5b5,true}
    shapes[#shapes+1]={'circle',x,y,11,p.red and 0xa52925 or 0x243540,false}
    shapes[#shapes+1]={'text',x,y-8,p.label,p.red and 0xa52925 or 0x243540,16,'center'}
  end
  draw(shapes)
end
paint()
on('touch',function(kind,x,y)
  if kind~='tap' then return end
  for i,p in ipairs(pieces) do
    if (x-72-27*p.col)^2+(y-72-24*p.row)^2<=12^2 then
      selected=selected==i and nil or i
      paint()
      return
    end
  end
end)
