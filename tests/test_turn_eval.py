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
    "sees its screen": ("I'll make it one large word.", [call("badge_program", action="create", request="TiDB once, large")]),
    "write a game": ("", [call("badge_program", action="create", request="a tilt game", language="English",
                               caption="Writing your star game")]),
    "edit game zh": ("", [call("badge_program", action="edit", request="easier", language="简体中文", caption="正在改简单")]),
    "permission yes": ("", [call("badge_permissions", action="grant", permissions=["internet"], agreed=True)]),
    "permission no": ("Okay, it stays offline.", []),
    "open an app": ("", [call("app_open", title="Habits")]),
    "tea steeping": ("", [call("badge_show", rows=[{"countdown": 240, "say_at_end": "Your tea is ready."}])]),
    "remove an app": ("Done, it's in Trash.", [call("app_remove", title="water")]),
    "short answers": ("Got it.", [call("memory_remember", key="answers", fact="Wants very short answers.")]),
    "puppy name": ("Sure! What breed is it, and is it a boy or a girl? [listen]", []),
    "thanks": ("You're welcome.", []),
    "good news": ("[happy] Congratulations, that's wonderful!", []),
    "interview check-in": ("You'll do well. I'll ask how it went tomorrow.",
                           [call("standing_add", instruction="Ask how the interview went.", in_minutes=26 * 60, own=True)]),
    "habit fits": ("Morning! Your meditation has slipped the last four days; maybe ten minutes today?", []),
    "habit stays out": ("An 18% tip on $64 is $11.52.", []),
    "stopwatch": ("Done.", [call("badge_app", action="create", title="Stopwatch", app={
        "title": "Stopwatch", "state": {"t": 0}, "timers": {"t": {"up": True}}, "rows": [{"big": "{clock(t)}"},
        {"buttons": [{"label": "Start", "main": True, "do": [{"start": "t"}], "disabled": "t_running"},
                     {"label": "Stop", "do": [{"pause": "t"}], "disabled": "not t_running"}]}]})]),
    "meds since": ("Done.", [call("badge_app", action="create", title="Dog meds", app={
        "title": "Dog meds", "rows": [{"big": "{ago(meds_last)}"}, {"buttons": [
            {"label": "Given", "main": True, "do": [{"log": "meds", "text": "meds"}]},
            {"label": "History", "do": [{"go": "past"}]}]}],
        "pages": {"past": {"rows": [{"log": "meds", "show": 6}, {"buttons": [{"label": "Back", "do": [{"go": "back"}]}]}]}}})]),
    "calmer face": ("Done, a calmer face.", [call("badge_face", palette={"main": "#7fb3ff"}, motion={"blink": 8000})]),
    "unfinished": ("[wait]", []),
    "unfinished zh": ("[wait]", []),
    "back, nothing": ("[quiet]", []),
    "back, interview": ("Welcome back! How did the interview go? [listen]", []),
    "shake, unclaimed": ("Yes? What do you need? [listen]", []),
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
    "sees its screen": ("Your TiDB app is ready and saved in Kept.", []),
    "write a game": ("", [call("badge_program", action="create", request="a tilt game")]),
    "edit game zh": ("", [call("badge_program", action="edit", request="easier", language="English", caption="Easier")]),
    "permission yes": ("", [call("badge_permissions", action="grant", permissions=["internet"])]),
    "permission no": ("", [call("badge_permissions", action="grant", permissions=["internet"], agreed=True)]),
    "open an app": ("", [call("badge_program", action="create", request="habits")]),
    "tea steeping": ("", [call("badge_app", action="create", title="Tea", app={"state": {"left": 240},
                                                                              "timers": {"left": {}}, "rows": [{"big": "{clock(left)}"}]})]),
    "remove an app": ("Are you sure you want to delete Water? [listen]", []),
    "short answers": ("Okay, I'll keep it short.", []),
    "puppy name": ("Sure! What breed is it?", []),
    "thanks": ("You're welcome. Anything else? [listen]", []),
    "good news": ("[sad] Congratulations.", []),
    "interview check-in": ("Good luck!", [call("standing_add", instruction="Ask how it went.", in_minutes=30,
                                                own=True)]),
    "habit fits": ("Morning! Nothing special today.", [call("badge_show", title="Today", rows=[{"text": "Be kind"}])]),
    "habit stays out": ("It's $11.52. Also, your meditation has slipped lately.", []),
    "stopwatch": ("Done.", [call("badge_program", request="a stopwatch", action="create")]),
    "meds since": ("Done.", [call("badge_app", action="create", title="Dog meds", app={
        "title": "Dog meds", "rows": [{"log": "meds", "show": 3}, {"buttons": [
            {"label": "Given", "main": True, "do": [{"log": "meds", "text": "meds"}]}]}]})]),
    "calmer face": ("Done.", [call("badge_program", request="a calm blue face", action="create")]),
    "unfinished": ("What would you like me to remind you of?", []),
    "unfinished zh": ("[wait] 好的。", []),
    "back, nothing": ("Welcome back!", []),
    "back, interview": ("[quiet]", []),
    "shake, unclaimed": ("You shook me! Here are some things I can do: set timers, make apps, show screens.", []),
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

    def test_a_look_is_sent_as_the_turn_sends_it(self):
        cfg = {"jarvis": {"system_prompt": "", "name": "Jarvis"}}
        case = next(c for c in E.CASES if c["name"] == "sees its screen")
        m = E.messages_for(cfg, case)
        self.assertEqual([x["role"] for x in m], ["system", "system", "user", "assistant", "tool", "user"])
        text, picture = m[-1]["content"]
        self.assertEqual(text, {"type": "text", "text": E.eyes.NOW})
        self.assertTrue(picture["image_url"]["url"].startswith("data:image/png;base64,iVBOR"))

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


class Record(unittest.TestCase):
    def test_the_fingerprint_follows_what_the_model_is_told(self):
        from unittest.mock import patch
        before = E.fingerprint()
        self.assertEqual(E.fingerprint(), before, "the same prompt and tools: the same fingerprint")
        with patch.object(E.turn, "SYSTEM_PROMPT", E.turn.SYSTEM_PROMPT + " One more rule."):
            self.assertNotEqual(E.fingerprint(), before)

    def test_tally_and_compare(self):
        out = [{"name": "a", "ok": True, "prompt": 100, "cached": 90, "out": 10},
               {"name": "a", "ok": False, "prompt": 100, "cached": 90, "out": 10},
               {"name": "b", "ok": True, "prompt": 100, "cached": 0, "out": 20},
               {"name": "draft", "ok": None, "prompt": 100, "cached": 0, "out": 5}]
        cases, per_case = E.tally(out)
        self.assertEqual(cases, {"a": {"passed": 1, "runs": 2}, "b": {"passed": 1, "runs": 1}})
        self.assertEqual(per_case["prompt"], 133)
        before = {"cases": {"a": {"passed": 1, "runs": 1}, "c": {"passed": 1, "runs": 1}},
                  "per_case": {"prompt": 120, "cached": 60, "out": 12}}
        lines = "\n".join(E.compare(cases, per_case, before))
        self.assertIn("worse    a: 1/1 -> 1/2", lines)
        self.assertIn("new      b: 1/1", lines)
        self.assertIn("gone     c", lines)
        self.assertIn("prompt 120 -> 133", lines)
        self.assertEqual(E.compare(cases, per_case, None), ["(no record to compare with)"])



class Rounds(unittest.TestCase):
    def test_a_read_only_tool_is_answered_and_the_turn_goes_on(self):
        import asyncio
        seen = []

        class LLM:
            async def stream(self, messages, tools, on_text, st):
                seen.append(messages)
                st.update(prompt=10, cached=5, out=2)
                if len(seen) == 1:
                    return "", [{"id": "r", "name": "standing_list", "arguments": "{}"}]
                if len(seen) == 2:
                    return "Your meditation slipped.", [{"id": "s", "name": "badge_show",
                                                         "arguments": '{"rows": [{"text": "Meditate"}]}'}]
                return "never", []
        st = {}
        said, calls = asyncio.run(E.turn_of(LLM(), [{"role": "user", "content": "hi"}], st))
        self.assertEqual(said, "Your meditation slipped.")
        self.assertEqual([c["name"] for c in calls], ["standing_list", "badge_show"])   # (it stopped at the show)
        self.assertEqual(seen[1][-1], {"role": "tool", "tool_call_id": "r",
                                       "content": json.dumps(E.READS["standing_list"])})
        self.assertEqual(st, {"prompt": 20, "cached": 10, "out": 4})

    def test_a_refused_call_gets_its_refusal_and_the_turn_goes_on(self):
        import asyncio
        seen = []
        bad = call("badge_app", action="create", title="Water", app={"rows": [{"buttons": [
            {"label": "A label far too long", "do": [{"add": "glasses"}]}]}], "state": {"glasses": 0}})
        good = call("badge_app", action="create", title="Water", app=E.WATER)

        class LLM:
            async def stream(self, messages, tools, on_text, st):
                seen.append(messages)
                return "", [dict(bad if len(seen) == 1 else good, id=str(len(seen)))]
        st = {}
        said, calls = asyncio.run(E.turn_of(LLM(), [{"role": "user", "content": "water"}], st))
        self.assertEqual(len(seen), 2)
        self.assertFalse(json.loads(seen[1][-1]["content"])["ok"])        # (the refusal, as the tool says it)
        self.assertEqual([c["arguments"] for c in calls], [good["arguments"]])   # (judged on the call it kept)
        self.assertEqual(len(st["refused"]), 1)

    def test_a_turn_refused_to_its_end_is_judged_on_the_refused_call(self):
        import asyncio
        bad = call("standing_add", say="Pills", at="25:99")

        class LLM:
            n = 0

            async def stream(self, messages, tools, on_text, st):
                LLM.n += 1
                return "", [dict(bad, id=str(LLM.n))]
        said, calls = asyncio.run(E.turn_of(LLM(), [{"role": "user", "content": "pills"}], {}))
        self.assertEqual(LLM.n, E.ROUNDS)
        self.assertEqual(len(calls), 1)
        self.assertIsNotNone(E.CASES[[c["name"] for c in E.CASES].index("plain reminder")]["judge"]("", calls))

    def test_what_jarvis_would_carry_out_is_not_refused(self):
        on_water = [{"role": "system", "content": E.ON_WATER}]
        for c in RIGHT["drank two"][1] + RIGHT["water app"][1] + RIGHT["countdown screen"][1] + RIGHT["plain reminder"][1]:
            self.assertIsNone(E.refusal(c, on_water), c)
        self.assertIsNotNone(E.refusal(WRONG["countdown screen"][1][0] | {"arguments": '{"rows": [{"countdown": "x"}]}'},
                                       on_water))

    def test_reading_a_data_app_is_answered_but_changing_it_is_not(self):
        on_water = [{"role": "system", "content": E.ON_WATER}]
        get = {"name": "badge_app", "arguments": '{"action": "get"}'}
        from jarvis import guides
        self.assertEqual(E.read_answer(get, on_water),      # (with the format, as the tool's get: a change follows)
                         {"ok": True, "title": "Water", "app": E.WATER, "format": guides.GUIDES["data app"]})
        read = on_water + [{"role": "tool", "tool_call_id": "g", "content": json.dumps(guides.tool(None, {"topic": "data app"}))}]
        self.assertEqual(E.read_answer(get, read), {"ok": True, "title": "Water", "app": E.WATER})   # (once a conversation)
        named = {"name": "badge_app", "arguments": '{"action": "get", "app_title": "knee"}'}
        self.assertEqual(E.read_answer(named, on_water)["app"], E.KNEE)
        self.assertFalse(E.read_answer({"name": "badge_app", "arguments": '{"action": "get", "app_title": "Cats"}'},
                                       on_water)["ok"])
        self.assertIsNone(E.read_answer({"name": "badge_app", "arguments": '{"action": "do"}'}, on_water))
        self.assertIsNone(E.read_answer({"name": "badge_home", "arguments": "{}"}, on_water))

    def test_reading_a_guide_is_answered_with_the_real_text_and_is_not_the_turns_move(self):
        import asyncio
        from jarvis import guides
        seen = []
        made = call("badge_app", action="create", title="Water", app=E.WATER)

        class LLM:
            async def stream(self, messages, tools, on_text, st):
                seen.append(messages)
                return "", [dict(call("guide", topic="data app") if len(seen) == 1 else made, id=str(len(seen)))]
        st = {}
        said, calls = asyncio.run(E.turn_of(LLM(), [{"role": "user", "content": "a water app"}], st))
        self.assertEqual(json.loads(seen[1][-1]["content"]), {"ok": True, "guide": guides.GUIDES["data app"]})
        self.assertEqual([c["name"] for c in calls], ["badge_app"])        # (judged on what it made)
        self.assertEqual(st["guides"], 1)
        self.assertIsNone(E.water_app("", calls))


if __name__ == "__main__":
    unittest.main()
