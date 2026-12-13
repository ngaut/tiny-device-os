-- library: the wearer's apps as three folders, Inbox, Kept and Trash (badge_scripts/DESIGN.md, "Apps
-- on the badge"), over the kernel's app records (app_catalog.c). The kernel keeps each record's code,
-- where it came from, and three fields the shell sets: kept, a name and a tag. It enforces only what
-- protects the wearer: an app runs, and Jarvis reads or updates it, only while kept; a kept or running
-- app is never deleted. Everything else is here: what the folders are, which moves are allowed, and
-- jobs of more than one step. apps.lua draws the folders.
local _, rt = ...
local L = {}

L.INBOX, L.KEPT, L.TRASH, L.GONE = 0, 1, 2, 3
L.NAME = 16                       -- the longest name (bytes; the kernel holds no more)
local TRASHED = 'trash'           -- the tag of a record in Trash

local function cat(...) return rt.sys('catalog', ...) end

-- Facts. A record is numbered 1..count(); a gap (a deleted record) is GONE.
function L.count() return cat('count') or 0 end
function L.revision() return cat('revision') end      -- changes when records come, go or change version
function L.active() return cat('active') or 0 end     -- the running app's number, or 0

-- The folder record i is in: an app is new in the Inbox (imported over USB), Kept once the wearer keeps
-- it (Jarvis's apps start there), and in Trash until it is restored or deleted.
function L.folder(i)
  if cat('exists', i) ~= true then return L.GONE end
  if cat('kept', i) == true then return L.KEPT end
  return cat('tag', i) == TRASHED and L.TRASH or L.INBOX
end

function L.name(i) local v = cat('name', i) return type(v) == 'string' and v or '' end
function L.title(i) return cat('title', i) or {} end         -- its title, as lines
function L.id(i) return cat('id', i) end
function L.update(i) return cat('update', i) == true end     -- a staged version waits (Kept only)
function L.paused(i) return cat('paused', i) == true end     -- its start at boot is paused (it crashed)
function L.preview(i) return cat('preview', i) == true end   -- shows its first screen as 'preview'

-- Jobs: one at a time, run by the kernel's storage worker. start(op, i, value) returns true when it
-- began; pending() is then above 0 until it is done (0) or failed (-1).
--   run                  open a Kept app
--   move, value          to INBOX, KEPT or TRASH; GONE deletes it, from Trash only
--   stop_trash           stop the running app and move it to Trash
--   rename, value        its name (1..NAME bytes)
--   apply, discard       its staged version (Kept only)
local follow                       -- the kernel job that comes next, or nil

local function file(i, folder, name)
  return cat('file', i, folder == L.KEPT, name, folder == L.TRASH and TRASHED or '')
end

function L.start(op, i, value)
  follow = nil
  local from = L.folder(i)
  if from == L.GONE then return false end
  if op == 'run' then return from == L.KEPT and cat('run', i) == true end
  if op == 'apply' or op == 'discard' then return from == L.KEPT and cat(op, i) == true end
  if op == 'rename' then
    local name = tostring(value or '')
    if name == '' or #name > L.NAME then return false end
    return file(i, from, name) == true
  end
  if op == 'stop_trash' then
    if L.active() ~= i then return false end
    follow = {i, L.TRASH, L.name(i)}
    return cat('stop', i) == true
  end
  if op == 'move' then
    if L.active() == i and value ~= L.KEPT then return false end        -- stop_trash stops it first
    if value == L.GONE then return from == L.TRASH and cat('delete', i) == true end
    if value ~= L.INBOX and value ~= L.KEPT and value ~= L.TRASH then return false end
    return file(i, value, L.name(i)) == true
  end
  return false
end

function L.pending()
  local p = cat('pending')
  if p == 0 and follow then
    local f = follow
    follow = nil
    return file(f[1], f[2], f[3]) and 1 or -1
  end
  return p
end

return L
