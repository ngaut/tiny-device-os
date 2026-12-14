-- jarvis-app 0000000000000000000000000000c0a3 TiDB
-- ux-expect: ux-cut
-- A learning game whose explanations run long on three screens (seen: a TiDB game refused three times,
-- one text a try, and never made). The check names all three in one refusal.
local ui = use 'ui'
local SAY = {
  'Build a database team. Learn TiDB one quick round at a time, with a score and a replay at the end.',
  'The front desk understands your question and plans how to answer it before asking the storage nodes.',
  'Data is copied to three nodes with Raft, so one node can fail and nothing is lost or even slowed down much.',
}
ui.app{
  init = {i = 1},
  view = function(s)
    return ui.page{ui.title 'TiDB', ui.text(SAY[s.i]), ui.buttons{{'next', 'Next', main = true}}}
  end,
  update = function(s, e) if e.tap == 'next' then s.i = s.i % #SAY + 1 end end,
}
