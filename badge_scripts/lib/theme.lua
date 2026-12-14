-- theme: the look and the screen contract every screen shares (badge_scripts/DESIGN.md, "Libraries").
-- Data only. ui re-exports both tables as ui.colors and ui.zones.
local theme = {}

theme.colors = {
  bg=0x09111e, surface=0x1d3047, edge=0x415873, ink=0xf3f8ff,
  dim=0xb2c5dd, accent=0x68e3ce, warn=0xffcc71, danger=0xff9eab, rose=0x502538,
  muted=0x7d91ab,   -- a disabled control's label: readable on surface (about 4:1), clearly not live
}

-- The screen contract, in full-screen pixels: the shell routes touches and places status by it;
-- server/jarvis/zones.py reads this literal. Keep it a flat table of whole numbers.
theme.zones={
  size=360,     -- the round display
  square=60,    -- a 240 px app spans square..size-square-1 both ways; its corners reach r=170
  strip=40,     -- over an app that takes touch, only a press this close to the top or bottom rim may
                -- become a system swipe. A finger on the bottom edge lands 28-49 px in from the rim
  status=30,    -- the status pill lies above this; full-screen apps leave it clear
  ring=30,      -- the breathing voice ring covers this many px in from the rim
  safe=170,     -- draw within this radius of the centre
  pill_x=133, pill_y=8, pill_w=94, pill_h=19,
  tap=40,       -- a labelled control is at least this each way (a fingertip covers about 60 px)
  gap=6,        -- choices leave this between controls
}

return theme
