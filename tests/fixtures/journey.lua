-- A deterministic interactive app for the journey runner. No services or storage.
local d=use 'display'
local count,ticks,direction=0,0,'Level'
local function paint(full)
  if full then
    d.label(120,6,'Journey test',d.dim,18)
    d.control('add',30,156,180,52,'Add',d.accent)
  end
  if d.region('score',0,34,240,32,count) then
    d.label(120,36,'Score '..count..'!',d.ink,22)
  end
  if d.region('time',0,72,240,26,ticks) then
    d.label(120,74,'Tick '..ticks..'!',d.ink,16)
  end
  if d.region('direction',0,107,240,30,direction) then
    d.label(120,110,direction,d.ink,16)
  end
end
local function update() d.render('test',paint,false,0) end
update()
on('touch',function(_,x,y)
  if d.hit(x,y)=='add' then count=count+1 update() end
end)
every(1000,function() ticks=(ticks+1)%100 update() end)
every(100,function()
  local _,roll=imu()
  local side=roll and (roll>10 and 'Right' or roll< -10 and 'Left') or 'Level'
  if direction~=side then direction=side update() end
end)
