local w,c=use 'wifi',use 'chrome'
local net={status='connected',ssid='home',networks={'home','away','hotel'},nearby={{ssid='hotel'}}}
local calls={}
sys=function(op,name)
  if op=='wifi' then return net end
  if op=='wifi_scan' then return true end
  assert(op=='wifi_forget' and name~=net.ssid)
  calls[#calls+1]=name
  return true
end
local function hit(x,y,id)
  w.draw(true)
  assert(c.hit(x,y)==id, tostring(c.hit(x,y))..' instead of '..tostring(id))
end
after(20,function()
  w.open('saved')
  w.tap(180,221)
  w.tap(42,21)
  hit(180,220,nil) -- current network cannot enable review
end)
after(40,function()
  w.tap(42,84)
  w.tap(42,148)
  w.tap(180,221)
  hit(180,221,nil) -- repeat of Review cannot confirm
end)
after(60,function()
  w.tap(58,163) -- cancel, retaining both picks
  hit(180,221,'review')
  w.tap(180,221)
end)
after(80,function()
  net.ssid='hotel' -- changed between review and release
  w.tap(183,165)
  assert(#calls==0)
  hit(180,221,'edit')
end)
after(100,function()
  net.ssid='home'
  w.tap(180,221)
  w.activate('pick:away')
  w.activate('pick:hotel')
  w.activate('review')
  net.networks={'hotel','home','away'} -- no positional retargeting
  w.tap(181,166)
  assert(#calls==1 and calls[1]=='away')
end)
after(650,function()
  assert(#calls==1) -- no second write until storage completes
  net.networks={'hotel','home'}
end)
after(1250,function()
  assert(#calls==2 and calls[2]=='hotel')
  -- Simulate failure to persist the second record.
end)
after(7000,function()
  hit(50,10,'net:hotel')
  hit(50,84,'net:home')
  assert(#calls==2)
  w.close()
end)
after(7020,function()
  -- Long, nearly identical SSIDs must be reviewed in full before Forget.
  local base=string.rep('W',31)
  net.networks={'home',base..'1',base..'2',base..'3',base..'4'}
  w.open('saved')
  w.activate('edit')
  for i=2,5 do w.activate('pick:'..net.networks[i]) end
  w.activate('review')
  hit(180,165,nil)
  hit(180,220,'nextReview')
  w.activate('forget')
  assert(#calls==2)
end)
after(7040,function()
  w.tap(180,220)
  hit(180,220,nil)
  hit(180,165,'forget')
  w.close()
  print('wifi_manager_done')
end)
