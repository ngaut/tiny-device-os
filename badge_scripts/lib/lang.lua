-- lang: the system UI's words in the wearer's language (Settings > Language). The shell's libraries
-- write English; what they draw goes through lang (chrome's titles, rows and buttons do it themselves;
-- a plain label calls it): T'Settings' gives the words in the chosen language, or the English while
-- it has none.
--
-- The words are the model's: Jarvis has its model translate the English ones (badge_scripts/words.txt)
-- for the language chosen, checks them (server/jarvis/words.py) and sends them once ({words}); the shell
-- keeps them in its store, so they stay offline and across restarts. A key may hold %s (a value kept
-- as it is: a network's name, a number) or %t (a value said in the language too: 'Connecting to %t'
-- with 'Cloud'), so text built from parts ('Next try in '..n..'s') still finds its words.
local _, rt = ...
local L = {}

-- The languages the badge's font draws, each named in itself (Settings' order).
L.CODES = {'en', 'zh', 'zh_tw', 'ja', 'ko', 'es', 'fr', 'de', 'pt', 'it'}
L.NAMES = {en = 'English', zh = '简体中文', zh_tw = '繁體中文', ja = '日本語', ko = '한국어',
           es = 'Español', fr = 'Français', de = 'Deutsch', pt = 'Português', it = 'Italiano'}

local PART = 4000                             -- bytes in one stored part (a store value is at most 4096)
local code                                    -- the chosen language (nil: not read yet)
local held                                    -- the words kept: {lang, id, words} (nil: not read yet)
local coming                                  -- a table arriving in parts: {lang, id, n, got, parts}
local patterns                                -- their keys with %s or %t, as patterns

function L.code()
  if not code then
    code = store.get('lang')
    if not L.NAMES[code or ''] then code = 'en' end
  end
  return code
end

-- Choose a language: kept, and the shell's words follow at the next frame (once Jarvis sent them).
function L.set(c)
  if not L.NAMES[c] then return false end
  code, patterns = c, nil
  store.set('lang', c)
  return true
end

local function parse(text)
  local t = {}
  for k, v in text:gmatch('([^\t\n]+)\t([^\n]*)\n') do t[k] = v end
  return t
end

-- The words kept in the store: 'words' says "lang id parts", words1.. hold "key<TAB>words" lines.
local function kept()
  if not held then
    local lang, id, n = (store.get('words') or ''):match('^(%S+) (%S+) (%d+)$')
    local parts = {}
    for i = 1, tonumber(n or 0) do parts[i] = store.get('words' .. i) or '' end
    held = {lang = lang, id = id, words = lang and parse(table.concat(parts)) or {}}
  end
  return held
end

-- Words Jarvis sent for the language in use, in parts ({lang, id, part, parts, text}: whole lines each).
-- Once all are here they are kept (in memory alone when the store is full) and drawn from the next
-- frame: true. 'part': one part, more to come. false: not for the language in use.
function L.take(w)
  if type(w) ~= 'table' or w.lang ~= L.code() or type(w.id) ~= 'string' or type(w.text) ~= 'string' then
    return false
  end
  local i, count = math.tointeger(w.part) or 1, math.tointeger(w.parts) or 1
  if not coming or coming.id ~= w.id or coming.lang ~= w.lang or coming.n ~= count then
    coming = {lang = w.lang, id = w.id, n = count, got = 0, parts = {}}
  end
  if i < 1 or i > count then return false end
  if not coming.parts[i] then coming.parts[i], coming.got = w.text, coming.got + 1 end
  if coming.got < coming.n then return 'part' end
  local text = table.concat(coming.parts)
  coming = nil
  local n, old = (#text + PART - 1) // PART, tonumber((store.get('words') or ''):match('(%d+)$') or 0)
  local ok = store.set('words', nil)
  for i = 1, math.max(n, old) do
    ok = store.set('words' .. i, i <= n and text:sub((i - 1) * PART + 1, i * PART) or nil) and ok
  end
  if ok then ok = store.set('words', w.lang .. ' ' .. w.id .. ' ' .. n) end
  if not ok then for i = 1, n do store.set('words' .. i, nil) end end
  held, patterns = {lang = w.lang, id = w.id, words = parse(text)}, nil
  return true
end

-- Which words of the chosen language the shell has (Jarvis sends them when it has none or older).
function L.have()
  local h = kept()
  return h.lang == L.code() and h.id or ''
end

-- The chosen language's words are here (English always is).
function L.ready()
  return L.code() == 'en' or L.have() ~= ''
end

local function compile(words)
  local out = {}
  for key, said in pairs(words) do
    if key:find('%%[st]') then
      local kinds = {}
      local pat = key:gsub('[%^%$%(%)%.%[%]%*%+%-%?%%]', function(c)
        return '%' .. c
      end):gsub('%%%%([st])', function(k) kinds[#kinds + 1] = k return '(.-)' end)
      out[#out + 1] = {'^' .. pat .. '$', kinds, said, #key}
    end
  end
  table.sort(out, function(a, b) return a[4] > b[4] end)       -- the most particular key first
  return out
end

-- The words for English s in the chosen language (s itself when it has none).
local function say(s)
  if type(s) ~= 'string' or s == '' or L.code() == 'en' then return s end
  local h = kept()
  if h.lang ~= L.code() then return s end
  local words = h.words
  if words[s] then return words[s] end
  patterns = patterns or compile(words)
  for _, p in ipairs(patterns) do
    local got = {s:match(p[1])}
    if got[1] then
      local i = 0
      return (p[3]:gsub('%%([st])', function(k)
        i = i + 1
        local v = got[i] or ''
        return k == 't' and say(v) or v
      end))
    end
  end
  return s
end
L.say = say

return setmetatable(L, {__call = function(_, s) return say(s) end})
