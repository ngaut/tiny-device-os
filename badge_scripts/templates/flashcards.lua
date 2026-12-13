-- Flashcards: a front, tap to see the back, then known or again (a template: Jarvis fills P)
local ui = use 'ui'
local P = {} -- PARAMS: title, cards = {{front, back}, ...}, language
local L = P.language == 'zh' and {all = '全部 %d 张都记住了', at = '第 %d / %d 张 · 记住 %d', well = '太棒了', over = '重新开始',
  again = '再来', known = '记住了', show = '看答案'}
  or {all = 'All %d known', at = 'Card %d of %d · %d known', well = 'Well done', over = 'Start over',
  again = 'Again', known = 'Known', show = 'Show answer'}

ui.app{
  init = function()
    local order = {}
    for i = 1, #P.cards do order[i] = i end
    return {order = order, at = 1, shown = false, known = 0}
  end,
  view = function(s)
    local done = s.at > #s.order
    local card = not done and P.cards[s.order[s.at]] or nil
    return ui.page{
      ui.title(P.title),
      ui.note(done and L.all:format(s.known) or L.at:format(s.at, #s.order, s.known)),
      ui.text(done and L.well or (s.shown and card[2] or card[1]), {size = 26, lines = 3}),
      done and ui.buttons{{'again', L.over, main = true}}
        or s.shown and ui.buttons{{'miss', L.again}, {'know', L.known, main = true}}
        or ui.buttons{{'show', L.show, main = true}},
    }
  end,
  update = function(s, e, fx)
    if e.tap == 'show' then
      s.shown = true
    elseif e.tap == 'know' then
      s.at, s.shown, s.known = s.at + 1, false, s.known + 1
      fx.sound('ok')
    elseif e.tap == 'miss' then
      table.insert(s.order, table.remove(s.order, s.at))   -- it comes back at the end
      s.shown = false
    elseif e.tap == 'again' then
      for i = #s.order, 2, -1 do local j = math.random(i) s.order[i], s.order[j] = s.order[j], s.order[i] end
      s.at, s.shown, s.known = 1, false, 0
    end
  end,
}
