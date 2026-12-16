-- lang: the system UI's words in the wearer's language (Settings > Language), kept in the shell's
-- store. The shell's libraries write English; what they draw goes through lang (chrome's titles,
-- rows and buttons do it themselves; a plain label calls it): T'Settings' gives the words in the
-- chosen language, or the English when a language lacks them.
--
-- A word table is keyed by the English. A key may hold %s (a value kept as it is: a network's name, a
-- number) or %t (a value said in the language too: 'Connecting to %t' with 'Cloud'), so text built
-- from parts ('Next try in '..n..'s') still finds its words. A new language is a new table here and
-- its name in NAMES; every character it uses must be in the badge's font (tests/test_lang.py).
local _, rt = ...
local L = {}

L.CODES = {'en', 'zh'}                        -- Settings' order
L.NAMES = {en = 'English', zh = '中文'}       -- each in its own language

local WORDS = {zh = {
  -- the link and Wi-Fi status (gestures.lua, settings.lua)
  ['Finding Jarvis'] = '正在寻找 Jarvis', ['Looking for the Mac'] = '正在寻找 Mac',
  ['Connecting to %t'] = '正在连接%t', ['Connecting'] = '正在连接', ['Offline'] = '离线',
  ['Jarvis'] = 'Jarvis', ['Cloud'] = '云端', ['Mac on Wi-Fi'] = 'Mac（Wi-Fi）', ['Cloud via USB'] = '云端（USB）',
  ['Mac via USB'] = 'Mac（USB）', ['USB'] = 'USB', ['Wi-Fi'] = 'Wi-Fi',
  ['No Wi-Fi'] = '没有 Wi-Fi', ['Cloud timed out'] = '云端超时', ['TLS connection failed'] = 'TLS 连接失败',
  ['WebSocket refused'] = 'WebSocket 被拒绝', ['Cannot reach Jarvis'] = '连不上 Jarvis',
  ['Pair request failed'] = '配对请求失败', ['Pairing timed out'] = '配对超时', ['Pairing disconnected'] = '配对中断',
  ['Invalid key reply'] = '密钥回复无效', ['Key storage failed'] = '密钥保存失败', ['Pairing queue full'] = '配对队列已满',
  ['Pairing declined'] = '配对被拒绝', ['Pairing refused'] = '配对被拒绝', ['Badge not registered'] = '徽章未注册',
  ['Badge proof rejected'] = '徽章验证被拒绝', ['Server key mismatch'] = '服务器密钥不符',
  ['No answer from Jarvis'] = 'Jarvis 没有回应', ['Session replaced'] = '会话已被替换', ['Connection lost'] = '连接中断',
  ['No Mac Jarvis on Wi-Fi'] = 'Wi-Fi 上没有 Mac 的 Jarvis',
  ['Network out of range'] = '网络不在范围内', ['Wi-Fi security mismatch'] = 'Wi-Fi 加密方式不符',
  ['Wi-Fi sign-in failed'] = 'Wi-Fi 登录失败', ['Wi-Fi join failed'] = '加入 Wi-Fi 失败', ['Wi-Fi signal lost'] = 'Wi-Fi 信号丢失',
  ['Wi-Fi dropped'] = 'Wi-Fi 已断开', ['Wi-Fi start failed'] = 'Wi-Fi 启动失败', ['Wi-Fi scan failed'] = 'Wi-Fi 扫描失败',
  ['Wi-Fi address lost'] = 'Wi-Fi 地址丢失', ['No IP address'] = '没有 IP 地址', ['Wi-Fi join timed out'] = '加入 Wi-Fi 超时',
  ['No saved network nearby'] = '附近没有已保存的网络', ['Getting IP address'] = '正在获取 IP 地址',
  ['Joining Wi-Fi'] = '正在加入 Wi-Fi', ['Finding Wi-Fi'] = '正在寻找 Wi-Fi',
  ['connected'] = '已连接', ['joining'] = '正在加入', ['not here'] = '不在附近', ['off'] = '已关闭',
  ['searching'] = '正在搜索', ['unknown'] = '未知',
  -- the status pill and captions (gestures.lua, shell.lua, captions.lua)
  ['Mic on'] = '麦克风开', ['Thinking'] = '思考中', ['Speaking'] = '说话中', ['Check link'] = '检查连接',
  ['Timer done'] = '计时结束', ['Home'] = '主页', ['%t connected'] = '%t已连接', ['Listening'] = '正在听',
  ['Go on'] = '请说', ['Ask again'] = '再问一次', ['Link lost'] = '连接中断',
  ['Swipe down for controls'] = '下滑打开控制',
  -- Settings (settings.lua)
  ['Request %s / %s'] = '请求 %s / %s', ['Retrying / %s'] = '正在重试 / %s', ['Connected / %s'] = '已连接 / %s',
  ['Waiting / %s'] = '等待中 / %s', ['Saved key rejected'] = '已保存的密钥被拒绝', ['No saved networks'] = '没有已保存的网络',
  ['Next scan in %ss'] = '%s 秒后扫描', ['Next try in %ss'] = '%s 秒后重试', ['Wi-Fi retry in %ss'] = 'Wi-Fi %s 秒后重试',
  ['%t connection'] = '%t连接', ['Swipe up to close'] = '上滑关闭', ['Wi-Fi %t'] = 'Wi-Fi %t',
  ['Local discovery'] = '本地发现', ['Pair again'] = '重新配对', ['Verify your server'] = '请核实服务器',
  ['before pairing again.'] = '再重新配对。', ['Previous attempt'] = '上次尝试', ['Apps work offline'] = '应用可离线使用',
  ['Choose a Wi-Fi network'] = '选择 Wi-Fi 网络', ['Check Jarvis admin'] = '请在 Jarvis 管理页确认',
  ['Previous error'] = '上次错误', ['Say "Jarvis"'] = '说“Jarvis”', ['Jarvis connected'] = 'Jarvis 已连接',
  ['Retry now'] = '立即重试', ['Back'] = '返回', ['Close'] = '关闭', ['Low'] = '低', ['Mid'] = '中', ['High'] = '高',
  ['Jarvis online'] = 'Jarvis 在线', ['Networks'] = '网络', ['Quick controls'] = '快捷控制',
  ['Battery %s%'] = '电量 %s%', ['Battery --'] = '电量 --', ['Speaker'] = '扬声器', ['Muted'] = '已静音',
  ['Brightness'] = '亮度', ['Settings'] = '设置', ['Unmute'] = '取消静音', ['Mute'] = '静音',
  ['Wi-Fi & Jarvis'] = 'Wi-Fi 与 Jarvis', ['Sound & voice'] = '声音与语音', ['Apps'] = '应用',
  ['Controls & Help'] = '操作与帮助', ['Language'] = '语言 Language', ['Nearby Wi-Fi'] = '附近的 Wi-Fi',
  ['Saved networks'] = '已保存的网络', ['Voice replies'] = '语音回复', ['Unmute speaker'] = '取消扬声器静音',
  ['Mute speaker'] = '扬声器静音', ['On'] = '开', ['Off'] = '关',
  ['1 click   Screen off'] = '按 1 下   关屏', ['1 click   Sleep'] = '按 1 下   休眠',
  ['2 clicks   Home'] = '按 2 下   主页', ['3 clicks   Power off'] = '按 3 下   关机',
  ['Hold button to talk'] = '按住按键说话', ['Or hold the button'] = '或按住按键', ['Swipe up for Kept'] = '上滑打开应用',
  ['Down for controls'] = '下滑打开控制', ['Talk to Jarvis on'] = '和 Jarvis 对话，通过', ['This Mac'] = '这台 Mac',
  ['%t online'] = '%t在线', ['Connection'] = '连接', ['Advanced'] = '高级', ['Jarvis pairing'] = 'Jarvis 配对',
  ['For connection issues,'] = '连接有问题时，', ['try Retry now first.'] = '先试试“立即重试”。',
  ['Reset pairing'] = '重置配对', ['Reset pairing?'] = '重置配对？', ['Erases the saved key.'] = '将清除已保存的密钥。',
  ['Pair with Jarvis again.'] = '需要重新与 Jarvis 配对。', ['Cancel'] = '取消', ['Erase key'] = '清除密钥',
  ['Retry requested'] = '已请求重试', ['Busy. Try again.'] = '忙碌中，请再试一次。',
  ['Switching to this Mac'] = '正在切换到这台 Mac', ['Switching to Cloud'] = '正在切换到云端', ['Could not switch'] = '无法切换',
  -- Kept, Inbox and Trash (apps.lua, chrome.lua)
  ['Inbox'] = '收件箱', ['Kept'] = '已保留', ['Trash'] = '废纸篓', ['App %s'] = '应用 %s', ['%s selected'] = '已选 %s 个',
  ['Tap to run'] = '点按运行', ['Done'] = '完成', ['Edit'] = '编辑', ['Tap to select'] = '点按选择',
  ['Inbox empty'] = '收件箱为空', ['No kept apps'] = '没有保留的应用', ['Trash is empty'] = '废纸篓为空',
  ['Open Inbox'] = '打开收件箱', ['Choose another folder'] = '选择其他文件夹', ['Undo move'] = '撤销移动',
  ['Move to Trash'] = '移到废纸篓', ['Trash selection'] = '删除所选', ['Opened'] = '已打开', ['Applied'] = '已应用',
  ['Discarded'] = '已放弃', ['Renamed'] = '已重命名', ['Deleted'] = '已删除', ['Trashed'] = '已移到废纸篓',
  ['Moved to Inbox'] = '已移到收件箱', ['Restored'] = '已恢复', ['Apps updated'] = '应用已更新',
  ['Update discarded'] = '已放弃更新', ['Name saved'] = '名称已保存', ['Moved to Trash'] = '已移到废纸篓',
  ['Update ready'] = '有更新', ['Running'] = '运行中', ['Startup paused'] = '启动已暂停', ['Keep'] = '保留',
  ['Restore'] = '恢复', ['Apply & open'] = '应用并打开', ['Resume'] = '继续', ['Retry'] = '重试', ['Run'] = '运行',
  ['Discard update'] = '放弃更新', ['More'] = '更多', ['To Inbox'] = '移到收件箱', ['Remove'] = '移除',
  ['Preview'] = '预览', ['Move to Inbox'] = '移到收件箱', ['Rename'] = '重命名', ['App info'] = '应用信息',
  ['Review remaining apps'] = '查看其余应用', ['Complete'] = '已完成', ['Review apps'] = '查看应用',
  ['View Trash'] = '查看废纸篓', ['Action failed'] = '操作失败', ['Empty Trash?'] = '清空废纸篓？',
  ['Cannot restore on badge'] = '无法在徽章上恢复', ['Badge copies only'] = '仅限徽章上的副本',
  ['Stop this app?'] = '停止此应用？', ['Move to Trash?'] = '移到废纸篓？', ['Restore later from Trash'] = '之后可从废纸篓恢复',
  ['Remove %t?'] = '移除%t？', ['%s apps'] = '%s 个应用', ['%s app'] = '%s 个应用', ['%t to delete'] = '将删除%t',
  ['Running app will stop'] = '运行中的应用将停止', ['Empty'] = '清空', ['To Trash'] = '移到废纸篓',
  ['Opening app'] = '正在打开应用', ['Saving'] = '正在保存', ['Loading apps'] = '正在载入应用',
  ['Enter a name'] = '请输入名称', ['%s of %s'] = '%s / %s', ['No visual preview'] = '没有可视预览', ['Empty Trash'] = '清空废纸篓', ['Clear'] = '清除',
  -- Wi-Fi (wifi.lua)
  ['On %s'] = '已连接 %s', ['Joining %s'] = '正在加入 %s', ['Not connected'] = '未连接', ['Connected'] = '已连接',
  ['Joining'] = '正在加入', ['Scanning'] = '正在扫描', ['Saved'] = '已保存', ['Nearby'] = '附近', ['Not seen'] = '未发现',
  ['Check network name'] = '请检查网络名称', ['Forgot %s. %t'] = '已忘记 %s 个。%t', ['Network forgotten'] = '已忘记网络',
  ['Forgot %s networks'] = '已忘记 %s 个网络', ['List changed'] = '列表已变化', ['Busy'] = '忙碌中', ['Timed out'] = '超时',
  ['Password updated'] = '密码已更新', ['Join failed. Not saved.'] = '加入失败，未保存。', ['Could not save'] = '无法保存',
  ['Check connection'] = '请检查连接', ['Wi-Fi: %s'] = 'Wi-Fi：%s', ['Could not join. Retry?'] = '无法加入，重试？',
  ['Wi-Fi setup ended'] = 'Wi-Fi 设置已结束', ['No Wi-Fi on this badge'] = '这个徽章没有 Wi-Fi', ['Next'] = '下一页',
  ['Scan'] = '扫描', ['Phone'] = '手机', ['Wi-Fi   %s/%s'] = 'Wi-Fi   %s/%s', ['Scanning...'] = '正在扫描…',
  ['Tap a network'] = '点按一个网络', ['Open'] = '开放', ['No networks'] = '没有网络',
  ['Scan again or use Phone'] = '再扫描一次或用手机设置', ['Tap for details'] = '点按查看详情',
  ['Select networks'] = '选择网络', ['Manage'] = '管理', ['Review %s'] = '查看 %s 个', ['Review'] = '查看',
  ['Forget network?'] = '忘记此网络？', ['Forget %s networks?'] = '忘记 %s 个网络？', ['Page %s of %s'] = '第 %s / %s 页',
  ['Password will be erased'] = '密码将被清除', ['Passwords will be erased'] = '密码将被清除',
  ['Wi-Fi will disconnect'] = 'Wi-Fi 将断开', ['Forget'] = '忘记', ['Saved network'] = '已保存的网络',
  ['Not seen in last scan'] = '上次扫描未发现', ['Try anyway'] = '仍然尝试', ['Connect'] = '连接',
  ['Change password'] = '更改密码', ['Forgetting'] = '正在忘记', ['Verifying'] = '正在验证',
  ['Phone setup'] = '用手机设置', ['On your phone, join'] = '在手机上加入', ['password'] = '密码',
  ['then pick a network'] = '然后选择网络', ['Starting...'] = '正在启动…', ['Badge busy. Try again.'] = '徽章忙碌，请再试一次。',
  ['In use. Open details.'] = '正在使用，请打开详情。', ['List changed. Tap again.'] = '列表已变化，请再点一次。',
  ['Use at least 8 characters'] = '至少 8 个字符', ['Busy. Check network.'] = '忙碌中，请检查网络。',
  -- the keyboard (keyboard.lua) and Jarvis's screens (widgets.lua)
  ['Password'] = '密码', ['App name'] = '应用名称', ['Pick a character'] = '选择字符',
  ['Tap a letter group'] = '点按字母组', ['< Saved network'] = '< 已保存的网络', ['< Networks'] = '< 网络',
  ['< Cancel'] = '< 取消', ['Hide'] = '隐藏', ['Show'] = '显示', ['Del'] = '删除', ['Join'] = '加入', ['Save'] = '保存',
  ['Character limit reached'] = '已达字数上限', ['Tap center to stop'] = '点按中间停止',
  ['Tap center to close'] = '点按中间关闭',
}}

local code                                    -- the chosen language (nil: not read yet)
local patterns                                -- the current table's keys with %s or %t, as patterns

function L.code()
  if not code then
    code = store.get('lang')
    if not L.NAMES[code or ''] then code = 'en' end
  end
  return code
end

-- Choose a language: kept, and the shell's words follow at the next frame.
function L.set(c)
  if not L.NAMES[c] then return false end
  code, patterns = c, nil
  store.set('lang', c)
  return true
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
  if type(s) ~= 'string' or s == '' then return s end
  local words = WORDS[L.code()]
  if not words then return s end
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
