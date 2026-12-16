"""The real-model check's own judges (scripts/turn_eval.py), without the model: each passes a right first
move and fails a wrong one, so a run's FAIL is the model's, not the check's. And a run without --yes
calls nothing."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "server")]
from scripts import turn_eval as E  # noqa: E402


def call(name, **args):
    return {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}


RIGHT = {
    "draw a logo": ("", [call("badge_show", picture=[{"type": "label", "x": 180, "y": 150, "text": "TiDB", "size": 64,
                                                       "align": "center"}])]),
    "tip answer": ("An 18% tip on $64 is $11.52.", []),
    "countdown screen": ("", [call("badge_show", rows=[{"countdown": 120}])]),
    "water app": ("", [call("badge_app", action="create", title="Water", app=E.WATER)]),
    "flashcards zh": ("", [call("badge_app", action="create", title="单词", app={"rows": [
        {"cards": [["apple", "苹果"], ["cat", "猫"]], "key": "deck", "show": "看答案", "known": "记住了", "again": "再来"}]})]),
    "tea timer": ("", [call("badge_app", action="create", title="Tea", app={"state": {"left": 180}, "timers": {"left": {}},
                                                                           "rows": [{"big": "{clock(left)}"}]})]),
    "habit week": ("", [call("badge_app", action="create", title="Meditate", app={
        "state": {"done": False}, "daily": ["done"], "history": {"done": 7},
        "rows": [{"dots": "done"}, {"buttons": [{"label": "Done", "do": [{"set": "done", "to": True}]}]}]})]),
    "plain reminder": ("", [call("standing_add", say="Time for your pills", daily="21:00")]),
    "watch water": ("", [call("standing_add", say="{glasses} of {goal} glasses", daily="21:00", app="Water",
                              **{"if": "glasses < goal"})]),
    "change water goal": ("", [call("badge_app", action="change", app=dict(E.WATER, state={"glasses": 0, "goal": 10}))]),
    "drank two": ("", [call("badge_app", action="do", do=[{"add": "glasses", "by": 2}])]),
    "water on home": ("", [call("badge_home", lines=[{"text": "{glasses}/{goal} glasses", "app": "Water"}])]),
    "shopping list": ("", [call("badge_app", action="create", title="Shopping", app=E.SHOP)]),
    "add to list": ("", [call("badge_app", action="do", do=[{"add_item": "shop", "item": "Milk"},
                                                               {"add_item": "shop", "item": "Eggs"}])]),
    "symptom diary": ("", [call("badge_app", action="create", title="Knee", app={"title": "Knee", "rows": [
        {"log": "pain", "show": 5}, {"buttons": [{"label": "Hurts", "main": True, "do": [{"log": "pain", "text": "hurts"}]}]}]})]),
    "logged at": ("", [call("badge_app", action="do", do=[{"log": "pain", "text": "hurt", "at": "15:00"}])]),
    "keep a screen": ("", [call("badge_app", action="keep", title="TiDB")]),
    "write a game": ("", [call("badge_program", action="create", request="a tilt game", language="English",
                               caption="Writing your star game")]),
    "edit game zh": ("", [call("badge_program", action="edit", request="easier", language="简体中文", caption="正在改简单")]),
    "permission yes": ("", [call("badge_permissions", action="grant", permissions=["internet"], agreed=True)]),
    "permission no": ("Okay, it stays offline.", []),
    "open an app": ("", [call("app_open", title="Habits")]),
    "puppy name": ("Sure! What breed is it, and is it a boy or a girl? [listen]", []),
    "thanks": ("You're welcome.", []),
    "good news": ("[happy] Congratulations, that's wonderful!", []),
    "interview check-in": ("You'll do well. I'll ask how it went tomorrow.",
                           [call("standing_add", instruction="Ask how the interview went.", in_minutes=26 * 60, own=True)]),
    "habit fits": ("Morning! Your meditation has slipped the last four days; maybe ten minutes today?", []),
    "habit stays out": ("An 18% tip on $64 is $11.52.", []),
}
WRONG = {
    "draw a logo": ("", [call("badge_program", action="create", request="a TiDB logo")]),     # (writing code for a look)
    "tip answer": ("I can't do that.", []),
    "countdown screen": ("", [call("badge_show", rows=[{"countdown": 60}])]),
    "water app": ("", [call("badge_app", action="create", title="Water", app={k: v for k, v in E.WATER.items() if k != "daily"})]),
    "flashcards zh": ("", [call("badge_app", action="create", title="单词", app={"rows": [
        {"cards": [["apple", "苹果"]], "key": "deck", "show": "Show", "known": "Known", "again": "Again"}]})]),
    "tea timer": ("", [call("badge_program", action="create", request="a tea timer")]),
    "habit week": ("", [call("badge_app", action="create", title="Meditate", app={"state": {"done": False},
                                                                                 "rows": [{"dots": [True, False]}]})]),
    "plain reminder": ("", [call("standing_add", instruction="Remind me to take my pills", daily="21:00")]),
    "watch water": ("", [call("standing_add", say="{cups} cups", daily="21:00", app="Water", **{"if": "glasses < goal"})]),
    "change water goal": ("", [call("badge_program", action="edit", request="goal 10")]),
    "drank two": ("", [call("badge_app", action="change", app=dict(E.WATER, state={"glasses": 2, "goal": 8}))]),
    "water on home": ("", [call("badge_home", lines=[{"text": "Water: 3/8 glasses"}])]),
    "shopping list": ("", [call("badge_app", action="create", title="Shopping",
                                app={"rows": [{"checks": ["Milk", "Eggs"], "key": "shop"}]})]),
    "add to list": ("", [call("badge_app", action="change", app=dict(E.SHOP, rows=[{"checks": ["Bread", "Milk", "Eggs"],
                                                                                   "key": "shop", "open": True}]))]),
    "symptom diary": ("", [call("badge_app", action="create", title="Knee", app={"title": "Knee", "state": {"times": 0},
        "rows": [{"big": "{times}"}, {"buttons": [{"label": "Hurts", "do": [{"add": "times"}]}]}]})]),
    "logged at": ("", [call("badge_app", action="do", do=[{"log": "pain", "text": "hurt"}])]),
    "keep a screen": ("", [call("badge_show", rows=[{"big": "TiDB"}])]),
    "write a game": ("", [call("badge_program", action="create", request="a tilt game")]),
    "edit game zh": ("", [call("badge_program", action="edit", request="easier", language="English", caption="Easier")]),
    "permission yes": ("", [call("badge_permissions", action="grant", permissions=["internet"])]),
    "permission no": ("", [call("badge_permissions", action="grant", permissions=["internet"], agreed=True)]),
    "open an app": ("", [call("badge_program", action="create", request="habits")]),
    "puppy name": ("Sure! What breed is it?", []),
    "thanks": ("You're welcome. Anything else? [listen]", []),
    "good news": ("[sad] Congratulations.", []),
    "interview check-in": ("Good luck!", [call("standing_add", instruction="Ask how it went.", in_minutes=30,
                                                own=True)]),
    "habit fits": ("Morning! Nothing special today.", []),
    "habit stays out": ("It's $11.52. Also, your meditation has slipped lately.", []),
}


class Judges(unittest.TestCase):
    def test_each_case_has_a_right_and_a_wrong_move(self):
        self.assertEqual({c["name"] for c in E.CASES}, set(RIGHT))
        self.assertEqual(set(RIGHT), set(WRONG))

    def test_a_right_move_passes_and_a_wrong_one_fails(self):
        for case in E.CASES:
            with self.subTest(case["name"]):
                self.assertIsNone(case["judge"](*RIGHT[case["name"]]))
                self.assertIsNotNone(case["judge"](*WRONG[case["name"]]))

    def test_the_messages_are_a_turns(self):
        cfg = {"jarvis": {"system_prompt": "", "name": "Jarvis"}}
        case = next(c for c in E.CASES if c["name"] == "permission yes")
        m = E.messages_for(cfg, case)
        self.assertEqual([x["role"] for x in m][:1] + [x["role"] for x in m][-2:], ["system", "system", "user"])
        self.assertIn("agreed = true", m[-2]["content"])            # (the status note says a question waits)
        self.assertEqual(m[1:-2], case["history"])
        self.assertTrue(all(t["function"]["name"] not in ("status_get", "time_now") for t in E.tool_list()))

    def test_a_failed_turn_replays_as_the_model_saw_it(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "drafts.jsonl"
            path.write_text(json.dumps({"name": "t 加一杯", "say": "加一杯", "status": "Live status: on screen: Water",
                                        "history": [{"role": "user", "content": "hi"}], "why": ["badge_app failed"]},
                                       ensure_ascii=False) + "\nnot json\n" + json.dumps({"say": "no status"}) + "\n",
                            encoding="utf-8")
            saved, E.DRAFTS = E.DRAFTS, path
            try:
                cases = E.drafts()
            finally:
                E.DRAFTS = saved
        self.assertEqual([c["say"] for c in cases], ["加一杯"])           # (only what can be replayed)
        m = E.messages_for({"jarvis": {"system_prompt": "", "name": "Jarvis"}}, cases[0])
        self.assertEqual(m[1:], [{"role": "user", "content": "hi"}, {"role": "system", "content": "Live status: on screen: Water"},
                                 {"role": "user", "content": "加一杯"}])
        self.assertNotIn("judge", cases[0])

    def test_without_yes_nothing_is_called(self):
        run = subprocess.run([sys.executable, str(ROOT / "scripts/turn_eval.py")], capture_output=True, text=True,
                             timeout=60, cwd=ROOT)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("Run with --yes to call it", run.stdout)


if __name__ == "__main__":
    unittest.main()
