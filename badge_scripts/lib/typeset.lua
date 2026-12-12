-- typeset: text fitted to a width by measuring it (gfx.measure), never by counting characters.
-- Pure: no drawing, no state. ui re-exports fit, readout and lines.
local typeset = {}

local function measure(text, size) return (gfx.measure(text, size)) end   -- (the width alone)

-- The longest prefix of text (whole UTF-8 characters) that, followed by tail, fits width at size.
local function clipped(text, tail, size, width)
  local lo, hi = 0, math.min(#text, 255 - #tail)
  local function prefix(n)
    while n > 0 and (text:byte(n + 1) or 0) & 0xc0 == 0x80 do n = n - 1 end
    return text:sub(1, n) .. tail
  end
  while lo < hi do
    local n = (lo + hi + 1) // 2
    if measure(prefix(n), size) <= width then lo = n else hi = n - 1 end
  end
  return prefix(lo)
end

-- text as it fits width at size: whole, or cut with "..." (cut: true).
local function fit(text, size, width)
  text = tostring(text or '')
  if #text <= 255 and measure(text, size) <= width then return text, false end
  if measure('...', size) > width then return clipped('...', '', size, width), true end
  return clipped(text, '...', size, width), true
end

-- A value at the largest size from size down to least that fits width, cut only below least.
local function readout(text, size, width, least)
  text = tostring(text)
  least = math.min(least or 16, size)
  local px = #text > 255 and least or size
  while px > least do
    local w = measure(text, px)
    if w <= width then return text, px, false end
    px = math.max(least, math.min(px - 1, math.floor(px * width / math.max(w, 1))))
  end
  local t, cut = fit(text, px, width)
  return t, px, cut
end

-- Text wrapped by measured width into at most limit lines (explicit line breaks kept); cut: it
-- needed more.
local function lines(text, size, width, limit)
  local out, cut = {}, false
  text = tostring(text or '')
  local i = 1
  while i <= #text and #out < limit do
    local stop = math.min(i + 254, #text)
    while stop >= i and (text:byte(stop + 1) or 0) & 0xc0 == 0x80 do stop = stop - 1 end
    local chunk = text:sub(i, stop)
    local newline = chunk:find('[\r\n]')
    if newline then chunk = chunk:sub(1, newline - 1) end
    local part = measure(chunk, size) <= width and chunk or clipped(chunk, '', size, width)
    if part == '' and chunk ~= '' then out[#out + 1] = fit('...', size, width) cut = true break end
    if #part < #chunk and not chunk:sub(#part + 1, #part + 1):match('%s') then
      local at = part:match('^.*()%s')
      if at and at > 1 then part = part:sub(1, at - 1) end
    end
    local next_i = i + #part
    while next_i <= stop and (text:byte(next_i) == 32 or text:byte(next_i) == 9) do next_i = next_i + 1 end
    if text:byte(next_i) == 13 then next_i = next_i + 1 end
    if text:byte(next_i) == 10 then next_i = next_i + 1 end
    part = part:gsub('%s+$', '')
    if #out + 1 == limit and next_i <= #text then part = fit(part .. '...', size, width) cut = true end
    out[#out + 1] = part
    if next_i <= i then break end
    i = next_i
  end
  return out, cut
end
typeset.measure, typeset.fit, typeset.readout, typeset.lines = measure, fit, readout, lines

return typeset
