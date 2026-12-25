"""Screens and data apps (server/jarvis/scripts/screens/, dataapps.py; badge_scripts/lib/screen.lua):
every field is checked and says what to change, the Lua library and Jarvis agree on what an expression
is, example apps pass the writer's lint and the badge's own check (which taps every control), an app's
data reads back from its code, and badge_app creates, changes, reads and keeps apps. No model, no badge."""
import asyncio
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "server"), str(ROOT / "tests")]
from jarvis import grants, tools  # noqa: E402
from jarvis.scripts import dataapps, install, screens as S, writer  # noqa: E402
from scripts.checkout_tmp import TMP  # noqa: E402
from test_shell_policy import lua_host  # noqa: E402

CHECK = TMP / "check_app"
LIBS = writer.program_libraries({"cfg": {"server": {"scripts_dir": str(ROOT / "badge_scripts")}}})
LIBRARY = (ROOT / "badge_scripts/lib/screen.lua").read_text(encoding="utf-8")

APPS = {
    "Water": {"title": "Water", "state": {"glasses": 0, "goal": 8}, "daily": ["glasses"], "rows": [
        {"ring": "glasses / goal", "text": "{glasses}/{goal}", "color": "cyan"},
        {"note": "Goal reached!", "if": "glasses >= goal"},
        {"buttons": [{"label": "-1", "do": [{"add": "glasses", "by": -1, "min": 0}]},
                     {"label": "+1", "main": True, "do": [{"add": "glasses"}, {"sound": "tick"}]}]}]},
    "Chores": {"title": "Morning", "daily": ["chores"], "rows": [
        {"checks": ["Make the bed", "Water the plants", "Feed the cat", "Take vitamins", "Pack the bag"], "key": "chores"},
        {"note": "{chores_done} of {chores_total} done"},
        {"buttons": [{"label": "Start over", "do": [{"reset": ["chores"]}]}]}]},
    "Tip": {"title": "Tip", "state": {"bill": 50, "pct": 15}, "rows": [
        {"stat": "Bill", "value": "{bill}"},
        {"buttons": [{"label": "-5", "do": [{"add": "bill", "by": -5, "min": 0}]},
                     {"label": "+5", "main": True, "do": [{"add": "bill", "by": 5}]}]},
        {"choices": ["15%", "20%"], "set": "pct", "values": [15, 20]},
        {"stat": "Tip", "value": "{round(bill * pct) / 100}"},
        {"stat": "Total", "value": "{bill + round(bill * pct) / 100}"}]},
    "计数": {"title": "喝茶", "state": {"cups": 0, "on": True}, "rows": [
        {"big": "{cups} 杯"},
        {"text": "今天喝得刚好", "if": "cups >= 2 and cups <= 4"},
        {"buttons": [{"label": "加一杯", "main": True, "do": [{"add": "cups"}]},
                     {"label": "清零", "do": [{"set": "cups", "to": 0}, {"toggle": "on"}]}]}]},
    "Star": {"title": "Star", "bg": "#0b1a2e", "picture": [
        {"type": "poly", "points": [180, 60, 215, 150, 300, 150, 230, 200, 255, 290, 180, 235, 105, 290, 130, 200,
                                    60, 150, 145, 150], "color": "yellow"},
        {"type": "label", "x": 180, "y": 300, "text": "Star", "size": 28, "align": "center"}]},
    "Tea timer": {"title": "Tea", "state": {"left": 180, "total": 180}, "timers": {"left": {"then": [{"sound": "alarm"}]}},
                  "rows": [
        {"ring": "left / total", "text": "{clock(left)}"},
        {"choices": ["3 min", "5 min"], "set": "total", "values": [180, 300],
         "do": [{"set": "left", "to": "total"}, {"pause": "left"}]},
        {"buttons": [{"label": "Start", "main": True, "do": [{"start": "left"}], "disabled": "left_running or left == 0"},
                     {"label": "Pause", "do": [{"pause": "left"}], "disabled": "not left_running"},
                     {"label": "Reset", "do": [{"pause": "left"}, {"set": "left", "to": "total"}],
                      "disabled": "left == total and not left_running"}]}]},
    "Stopwatch": {"title": "Stopwatch", "state": {"elapsed": 0}, "timers": {"elapsed": {"up": True}}, "rows": [
        {"big": "{clock(elapsed)}"},
        {"buttons": [{"label": "Start", "main": True, "do": [{"start": "elapsed"}], "disabled": "elapsed_running"},
                     {"label": "Stop", "do": [{"pause": "elapsed"}], "disabled": "not elapsed_running"},
                     {"label": "Reset", "do": [{"pause": "elapsed"}, {"set": "elapsed", "to": 0}],
                      "disabled": "elapsed == 0 and not elapsed_running"}]}]},
    "首都": {"title": "首都", "rows": [
        {"note": "{deck_at}/{deck_total} · 记住 {deck_known}", "if": "not deck_done"},
        {"cards": [["法国", "巴黎"], ["日本", "东京"], ["埃及", "开罗"]], "key": "deck",
         "show": "看答案", "known": "记住了", "again": "再来"},
        {"big": "全部记住了", "if": "deck_done"},
        {"buttons": [{"label": "重新开始", "main": True, "do": [{"reset": ["deck"]}]}], "if": "deck_done"}]},
    "Meditate": {"title": "Meditate", "state": {"minutes": 0, "goal": 10}, "daily": ["minutes"],
                 "history": {"minutes": 7}, "rows": [
        {"dots": "minutes >= goal"},
        {"chart": "minutes"},
        {"buttons": [{"label": "+5 ({minutes})", "main": True, "do": [{"add": "minutes", "by": 5}]}]}]},
    "Shopping": {"title": "Shopping", "rows": [
        {"checks": ["Milk", "Bread"], "key": "shop", "open": True},
        {"note": "{shop_done} of {shop_total} in the basket"},
        {"buttons": [{"label": "Clear done", "do": [{"clear_done": "shop"}]}]}]},
    "Coffee": {"title": "Coffee", "rows": [
        {"big": "{cups_today} today"},
        {"log": "cups", "show": 3, "today": True, "if": "cups_today > 0"},
        {"note": "Nothing yet today", "if": "cups_today == 0"},
        {"buttons": [{"label": "Coffee", "main": True, "do": [{"log": "cups", "text": "coffee"}, {"sound": "tick"}]},
                     {"label": "Tea", "do": [{"log": "cups", "text": "tea"}]},
                     {"label": "Undo", "do": [{"unlog": "cups"}], "disabled": "cups_total == 0"}]}]},
    "Pills": {"title": "Pills", "rows": [
        {"big": "{ago(pills_last)}"},
        {"note": "{pills_today} today"},
        {"buttons": [{"label": "Taken", "main": True, "do": [{"log": "pills", "text": "taken"}]},
                     {"label": "History", "do": [{"go": "past"}]}]}],
              "pages": {"past": {"title": "History", "rows": [
                  {"log": "pills", "show": 6},
                  {"buttons": [{"label": "Back", "main": True, "do": [{"go": "back"}]},
                               {"label": "Undo", "do": [{"unlog": "pills"}], "disabled": "pills_total == 0"}]}]}}},
    "Joke": {"title": "A joke", "rows": [{"text": "Why do programmers prefer dark mode? Because light attracts "
                                                  "bugs, and nobody wants more of those on a Monday morning."}]},
}


def lua(script):
    with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False, encoding="utf-8") as f:
        f.write(script)
    try:
        return subprocess.run([str(lua_host()), f.name, str(ROOT)], capture_output=True, text=True, timeout=30)
    finally:
        os.unlink(f.name)


def badge_check(code):
    with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False, encoding="utf-8") as f:
        f.write(code)
    try:
        return subprocess.run([str(CHECK), f.name], capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, ASAN_OPTIONS="detect_leaks=0")).stdout.strip()
    finally:
        os.unlink(f.name)


class Library(unittest.TestCase):
    def test_screen_lua(self):
        run = subprocess.run([str(lua_host()), str(ROOT / "tests/screen_lib.lua"), str(ROOT)],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertRegex(run.stdout, r"^ok \d{2,}")

    def test_jarvis_and_the_badge_read_the_same_expressions(self):
        good = ["a", "1 + 2 * a", "(a + 1) / 2", "-a", "not b", "a >= 2 and b", "a != 3 or not b",
                "min(a, 2) + max(1, 2, a)", "floor(a / 3) + round(a) + abs(0 - a)", "3.5 * a % 2", "true", "a == 0"]
        bad = ["a +", "a b", "(a", "min(a", "a = 1", "a ! b", "and", "a ** 2", "", "1 +* 2", "a.b", "'x'"]
        for src in good:
            self.assertEqual(S.expr_names(src, "x") - {"a", "b"}, set(), src)
        for src in bad:
            with self.subTest(src=src), self.assertRaises(ValueError):
                S.expr_names(src, "x") or (_ for _ in ()).throw(ValueError("empty"))
        cases = "".join(f"print(pcall(S.eval, {lua_string(s)}, st) and 'ok' or 'err')\n" for s in good + bad)
        run = lua("local root = arg[1]\nlocal ui = {}\nfunction use() return ui end\n"
                  "local f = assert(io.open(root .. '/badge_scripts/lib/screen.lua'))\n"
                  "local S = assert(load(f:read('a')))() f:close()\nlocal st = {a = 3, b = true}\n" + cases)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.split(), ["ok"] * len(good) + ["err"] * len(bad))


    def test_jarvis_and_the_badge_evaluate_and_write_the_same(self):
        state = {"a": 3, "b": True, "c": 0, "d": 2.5, "f": False}
        exprs = ["a + 1", "a / 2", "a / 0", "7 % 3", "-a", "d * 2", "d", "a > 2", "a == 3", "b == 1", "b", "not b",
                 "not c", "c and a", "f and a", "f or a", "c or a", "min(a, d) + max(1, a)", "round(d)", "floor(d)",
                 "abs(0 - d)", "missing + 1", "a % 0", "(a + c) * d - 1", "b and not f", "a >= 3 and d < 3",
                 "1 / 3", "2 / 3 * 3", "a != 3", "ago(5)", "ago(59.9)", "ago(60)", "ago(1439)", "ago(1440)",
                 "ago(0 - 1)", "ago(a * 100)"]
        lines = "".join(f"print(S.text(S.eval({lua_string(e)}, st)))\n" for e in exprs)
        lines += f"print(S.fmt({lua_string('{a} of {a + c} ({d}%) {b}')}, st))\n"
        run = lua("local root = arg[1]\nlocal ui = {}\nfunction use() return ui end\n"
                  "local f = assert(io.open(root .. '/badge_scripts/lib/screen.lua'))\n"
                  "local S = assert(load(f:read('a')))() f:close()\n"
                  "local st = {a = 3, b = true, c = 0, d = 2.5, f = false}\n" + lines)
        self.assertEqual(run.returncode, 0, run.stderr)
        want = [S.text_of(S.evaluate(e, state)) for e in exprs] + [S.fill("{a} of {a + c} ({d}%) {b}", state)]
        self.assertEqual(run.stdout.splitlines(), want)


def lua_string(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


class Screens(unittest.TestCase):
    """badge_show's screens: every field is checked, colours become numbers, and a screen too big for the
    badge is refused saying what to change."""

    def test_shapes_are_checked_and_named(self):
        bad = [None, [], [{"type": "star"}], [{"type": "circle", "x": 1, "y": 2}],
               [{"type": "circle", "x": 1, "y": 2, "r": 999}], [{"type": "circle", "x": 1, "y": 2, "r": 3, "color": "teal"}],
               [{"type": "poly", "points": [1, 2, 3, 4]}], [{"type": "poly", "points": [1, 2, 3, "4", 5, 6]}],
               [{"type": "label", "x": 1, "y": 2}], [{"type": "label", "x": 1, "y": 2, "text": "😀"}],
               [{"type": "label", "x": 1, "y": 2, "text": "a", "align": "middle"}],
               [{"type": "circle", "x": 1, "y": 2, "r": 3}] * 81,
               [{"type": "path", "points": [1, 2] * 128}] * 5]
        for shapes in bad:
            with self.subTest(shapes=str(shapes)[:60]), self.assertRaises(ValueError):
                S.shapes_of(shapes)
        with self.assertRaisesRegex(ValueError, "shape 2 \\(circle\\): r"):
            S.shapes_of([{"type": "rect", "x": 0, "y": 0, "w": 9, "h": 9}, {"type": "circle", "x": 1, "y": 2, "r": 0}])
        with self.assertRaisesRegex(ValueError, "shape 1 \\(circle\\) does not take size: it takes"):
            S.shapes_of([{"type": "circle", "x": 1, "y": 2, "r": 3, "size": 9}])
        got = S.shapes_of([{"type": "circle", "x": 1.4, "y": 2, "r": 3, "color": "Red", "fill": True}])
        self.assertEqual(got, [{"type": "circle", "x": 1, "y": 2, "r": 3, "color": 0xff3b30, "fill": True}])
        self.assertEqual(S.color_of("#0A84FF", "c"), 0x0a84ff)

    def test_rows_are_checked_and_say_what_to_change(self):
        bad = {"rows is a list": {"rows": []}, "too long": {"rows": [{"text": "x" * 201}]},
               "has one of": {"rows": [{"text": "a", "big": "b"}]}, "from 0 to 1": {"rows": [{"ring": 2}]},
               "it has rows .a page. or picture": {"title": "Nothing"},
               "one countdown": {"rows": [{"countdown": 5}, {"countdown": 6}]},
               "too much for one screen": {"rows": [{"text": "x" * 150}, {"text": "y" * 150}]},
               "does not take size: it takes color": {"rows": [{"text": "a", "size": 30}]},
               "does not take color: it takes nothing more": {"rows": [{"list": ["a"], "color": "red"}]},
               "a picture does not take rows": {"picture": [{"type": "rect", "x": 0, "y": 0, "w": 1, "h": 1}],
                                                "rows": [{"text": "a"}]},
               "a page of rows does not take bg": {"rows": [{"text": "a"}], "bg": "red"},
               "title is too long": {"title": "x" * 30, "rows": [{"text": "a"}]},
               "cannot draw": {"rows": [{"big": "😀"}]}, "labels": {"rows": [{"chart": [1, 2], "labels": ["a"]}]},
               "true or false": {"rows": [{"dots": [1, 0]}]},
               "has one of text": {"rows": [{"buttons": [{"label": "x", "do": []}]}]}}   # (a screen has no taps)
        for words, screen in bad.items():
            with self.subTest(words), self.assertRaisesRegex(ValueError, words):
                S.screen_of(screen)
        s = S.screen_of({"title": "Tea", "rows": [{"text": "Brew\nthen rest"},
                                                 {"countdown": 60, "say_at_end": "Tea is ready", "color": "red"}]})
        self.assertEqual(s["rows"][0], {"k": "text", "text": "Brew\nthen rest", "lines": 3})
        self.assertEqual(s["rows"][1], {"k": "countdown", "color": 0xff3b30, "seconds": 60, "say": "Tea is ready"})
        self.assertEqual(S.describe(s), "a screen 'Tea' (text, countdown)")
        self.assertEqual(S.screen_of({"rows": [{"ring": 0.5, "text": "50%"}]})["rows"][0],
                         {"k": "ring", "fraction": 0.5, "text": "50%"})
        plain = S.screen_of({"rows": ["Sunny {x}", {"note": "all day", "color": "gray"}]})
        self.assertEqual(plain["rows"][0]["text"], "Sunny {x}")                # (a screen's braces are text)
        self.assertEqual(plain["rows"][1]["color"], 0x8e8e93)
        self.assertEqual(S.describe(plain), "a screen (text, note)")         # (a row's own words stay out)
        self.assertEqual(S.screen_of({"rows": [{"text": "x" * 180}]})["rows"][0]["lines"], 10)


class Apps(unittest.TestCase):
    def test_apps_are_checked_and_say_what_to_change(self):
        ok = {"state": {"n": 0, "on": False}, "rows": [{"big": "{n}"}]}
        bad = {
            "not one of this app's names": {"state": {"n": 0}, "rows": [{"big": "{m}"}]},
            "ends too soon": {"state": {"n": 0}, "rows": [{"big": "{n +}"}]},
            "add names a number": {**ok, "rows": [{"buttons": [{"label": "x", "do": [{"add": "on"}]}]}]},
            "toggle names a true/false": {**ok, "rows": [{"buttons": [{"label": "x", "do": [{"toggle": "n"}]}]}]},
            "set needs to": {**ok, "rows": [{"buttons": [{"label": "x", "do": [{"set": "n"}]}]}]},
            "reset is a list": {**ok, "rows": [{"buttons": [{"label": "x", "do": [{"reset": ["zz"]}]}]}]},
            "sound is one of": {**ok, "rows": [{"buttons": [{"label": "x", "do": [{"sound": "boom"}]}]}]},
            "does not take by": {**ok, "rows": [{"buttons": [{"label": "x", "do": [{"toggle": "on", "by": 2}]}]}]},
            "1 to 3 buttons": {**ok, "rows": [{"buttons": [{"label": str(i), "do": [{"add": "n"}]} for i in range(4)]}]},
            "is not a name": {"state": {"Count": 0}, "rows": [{"big": "x"}]},
            "starts as a number": {"state": {"n": "zero"}, "rows": [{"big": "x"}]},
            "key names it": {"state": {"n": 0}, "rows": [{"checks": ["a"], "key": "n"}]},
            "checklist's, deck's, timer's or log's own name": {"state": {"list_done": 0}, "rows": [{"checks": ["a"], "key": "list"}]},
            "start names a timer": {**ok, "rows": [{"buttons": [{"label": "Go", "do": [{"start": "n"}]}]}]},
            "each name a number in state": {**ok, "timers": {"on": {}}},
            "is .then: .actions..": {**ok, "timers": {"n": {"after": []}}},
            "each .front, back.": {**ok, "rows": [{"cards": [["only"]], "key": "d", "show": "a", "known": "b", "again": "c"}]},
            "show: its button's words": {**ok, "rows": [{"cards": [["a", "b"]], "key": "d", "known": "b", "again": "c"}]},
            "history: .name: days.": {**ok, "history": {"n": 40}},
            "a chart of days names a name the app keeps": {**ok, "history": {"n": 7}, "rows": [{"chart": "on"}]},
            "dots of days need history": {**ok, "rows": [{"dots": "n > 1"}]},
            "each item once": {"rows": [{"checks": ["a", "a"], "key": "l"}]},
            "set names the number": {**ok, "rows": [{"choices": ["a", "b"], "set": "on"}]},
            "one number for each label": {**ok, "rows": [{"choices": ["a", "b"], "set": "n", "values": [1]}]},
            "daily is a list": {**ok, "daily": ["zz"]},
            "too much for one screen": {**ok, "rows": [{"ring": "n"}, {"big": "{n}"}, {"big": "{n}"},
                                                        {"buttons": [{"label": "+", "do": [{"add": "n"}]}]}]},
            "countdown is shown with badge_show": {"rows": [{"countdown": 60}]},
            "does not take if": None,        # (a screen, below)
        }
        for words, app in bad.items():
            if app is None:
                continue
            with self.subTest(words), self.assertRaisesRegex(ValueError, words):
                S.app_of(app)
        with self.assertRaisesRegex(ValueError, "does not take if"):
            S.screen_of({"rows": [{"text": "a", "if": "1"}]})
        a = S.app_of(APPS["Water"])
        self.assertEqual(a["rows"][0], {"k": "ring", "color": 0x64d2ff, "fraction": "glasses / goal", "text": "{glasses}/{goal}"})
        self.assertEqual(a["rows"][2]["items"][1]["do"], [{"add": "glasses", "by": 1}, {"sound": "tick"}])

    @unittest.skipUnless(CHECK.exists(), "build the simulator first: firmware/ear-voice/tests/host/build.sh")
    def test_each_app_passes_lint_and_the_badges_check(self):
        for name, app in APPS.items():
            with self.subTest(app=name):
                code = S.app_code(app, name, "a" * 32, LIBRARY)
                self.assertTrue(code.startswith("-- jarvis-app " + "a" * 32 + " " + name + "\n"))
                self.assertIsNone(writer.lint(code, dataapps.LINT_ALLOWED, LIBS))
                self.assertEqual(badge_check(code), "ok")
                self.assertEqual(S.definition_of(code), app)                 # (the model's own words)

    def test_data_reads_back_only_from_a_data_app(self):
        code = S.app_code(APPS["Tip"], "Tip", "b" * 32, LIBRARY)
        self.assertEqual(S.definition_of(code), APPS["Tip"])
        self.assertIsNone(S.definition_of(code.replace("Screen.app(", "Screen.app2(")))   # (its code changed)
        self.assertIsNone(S.definition_of("-- jarvis-app x y\nlocal ui = use 'ui'\n"))
        self.assertIsNone(S.definition_of(None))
        self.assertRaisesRegex(ValueError, "timer template", S.app_code, {"rows": [{"countdown": 9}]},
                               "T", "c" * 32, LIBRARY)

    def test_text_never_becomes_code(self):
        sneaky = 'x" .. os.exit() .. "'
        for app in ({"rows": [{"text": sneaky}]}, {"picture": [{"type": "label", "x": 1, "y": 2, "text": sneaky}]},
                    {"state": {"n": 0}, "rows": [{"checks": [sneaky], "key": "l"}]}):
            code = S.app_code(app, "Safe", "d" * 32, LIBRARY)
            self.assertNotIn('" .. os.exit', code.split("\n", 2)[2])           # (the data line is a comment)

    def test_kept_screens_use_the_theme_background(self):
        code = S.app_code({"picture": [{"type": "circle", "x": 1, "y": 2, "r": 3}]}, "Dot", "e" * 32, LIBRARY)
        self.assertNotIn("bg =", code.rsplit("Screen.app(", 1)[1])          # (screen.lua draws ui.colors.bg)


def aim(current="", live=False, stage=False):
    header = install.APP_HEADER.match(current)
    return writer.Aim(ctx={"cfg": {"server": {"scripts_dir": str(ROOT / "badge_scripts")}}}, sess=None,
                      target=("h" * 64, "generated"), live=live, stage=stage, creating=not current,
                      editing=bool(current), current=current, header=header,
                      app_id=header[1] if header else "f" * 32, command="new@")


class Tool(unittest.IsolatedAsyncioTestCase):
    async def run_tool(self, args, current="", ctx=None, stage=False):
        a = aim(current, live=bool(current) and not stage, stage=stage)
        hv = self.hv = SimpleNamespace(ctx=ctx if ctx is not None else a.ctx, sess=None)
        with patch.object(writer, "aim", new=AsyncMock(return_value=a)), \
             patch.object(writer, "place", new=AsyncMock(return_value=None)) as place, \
             patch("jarvis.vault.remember_ask") as remember:
            result = await tools.run(hv, "badge_app", args)
        code = place.await_args.args[1] if place.await_count else None
        return result, code, remember

    async def test_create_change_get_and_keep(self):
        result, code, remember = await self.run_tool({"action": "create", "title": "Water", "request": "a water log",
                                                      "app": APPS["Water"]})
        self.assertTrue(result["ok"], result)
        self.assertEqual(S.definition_of(code), APPS["Water"])
        self.assertEqual(remember.call_args.args[2:4], ("create", "a water log"))
        self.assertEqual(self.hv.made, {"fresh": True, "hash": install.sha(code)})    # (on the screen: the turn looks at it)
        # a change: the whole app again; it keeps its name and id
        changed = dict(APPS["Water"], state={"glasses": 0, "goal": 10})
        result, new, remember = await self.run_tool({"action": "change", "request": "goal 10", "app": changed}, current=code)
        self.assertTrue(result["ok"], result)
        self.assertEqual(new.split("\n")[0], code.split("\n")[0])
        self.assertEqual(S.definition_of(new)["state"]["goal"], 10)
        self.assertIn('fresh = {"goal"}', new.rsplit("\nScreen.app(", 1)[1])        # (the goal starts at 10 once)
        self.assertIn("fresh = {}", code.rsplit("\nScreen.app(", 1)[1])
        self.assertEqual(remember.call_args.args[2], "edit")
        self.assertEqual(self.hv.made, {"fresh": False, "hash": install.sha(new)})    # (a changed app: only where Jarvis may read it)
        result, again, _ = await self.run_tool({"action": "change", "app": changed}, current=new)
        self.assertIn("nothing changed", result["done"])
        self.assertIsNone(again)
        self.assertFalse(hasattr(self.hv, "made"))                          # (nothing new to see)
        result, _, _ = await self.run_tool({"action": "change", "app": dict(changed, state={"glasses": 0, "goal": 12})},
                                           current=new, stage=True)
        self.assertIn("Tap its tile in Kept", result["done"])
        # get: the app's data; an app whose code was written is badge_program's
        result, _, _ = await self.run_tool({"action": "get"}, current=new)
        self.assertEqual(result["app"]["state"]["goal"], 10)
        written = "-- jarvis-app " + "9" * 32 + " Game\nlocal ui = use 'ui'\nui.app{}\n"
        for action in ("get", "change"):
            result, placed, _ = await self.run_tool({"action": action, "app": APPS["Water"]}, current=written)
            self.assertFalse(result["ok"])
            self.assertIn("badge_program", result["error"])
            self.assertIsNone(placed)
        # keep: the screen badge_show showed, after it was tapped away
        ctx = {"cfg": {"server": {"scripts_dir": str(ROOT / "badge_scripts")}}}
        result, _, _ = await self.run_tool({"action": "keep", "title": "Star"}, ctx=ctx)
        self.assertIn("no screen was shown", result["error"])
        sess = SimpleNamespace(send=AsyncMock(), widget=None, shell_up=asyncio.Event())
        sess.shell_up.set()
        shown = await tools.run(SimpleNamespace(sess=sess, ctx=ctx, caps={"script"}), "badge_show",
                                {"bg": "black", "picture": APPS["Star"]["picture"]})
        self.assertTrue(shown["ok"], shown)
        result, kept, _ = await self.run_tool({"action": "keep", "title": "Star"}, ctx=ctx)
        self.assertTrue(result["ok"], result)
        self.assertEqual(S.definition_of(kept)["bg"], "black")
        # bad data says what to change, and nothing is installed
        result, placed, _ = await self.run_tool({"action": "create", "title": "X", "app": {"rows": [{"big": "{nope}"}]}})
        self.assertIn("not one of this app's names", result["error"])
        self.assertIsNone(placed)

    def test_only_the_wearers_and_standing_turns(self):
        self.assertFalse(grants.tool_ok("badge_app", set(grants.PERMS)))
        self.assertIn("badge_app", tools.SPECS)
        self.assertNotIn("badge_app", tools.FREE | tools.WEARER)


class OnScreen(unittest.IsolatedAsyncioTestCase):
    """Jarvis sees what the wearer sees: the values of the data app on screen, when they let it read it."""

    async def test_the_values_of_the_open_app(self):
        code = S.app_code(APPS["Water"], "Water", "e" * 32, LIBRARY)
        sess = SimpleNamespace(script_hash="d" * 64, script_note="generated", device="dev")
        hv = SimpleNamespace(sess=sess, ctx={})
        data = AsyncMock(return_value={"ok": True, "data": {"glasses": "3", "goal": "8"}})
        with patch.object(install, "revision_source", return_value=code), \
             patch.object(install, "revision_request", new=data), \
             patch("jarvis.usage._key", return_value="e" * 32):
            with patch.object(grants, "readable", return_value=True):
                values = await dataapps.values_on_screen(hv)
            with patch.object(grants, "readable", return_value=False):
                unread = await dataapps.values_on_screen(hv)
        self.assertEqual(values, {"glasses": 3, "goal": 8})
        self.assertEqual(data.await_args.args[2:], ("data", "e" * 32))
        self.assertEqual(unread, "unread")
        self.assertIn("it shows now: glasses 3, goal 8", dataapps.status(code, values))
        self.assertIn("unread until they let you read it", dataapps.status(code, unread))
        written = "-- jarvis-app " + "9" * 32 + " Game\nlocal ui = use 'ui'\nui.app{}\n"
        with patch.object(install, "revision_source", return_value=written):
            self.assertIsNone(await dataapps.values_on_screen(hv))      # (not a data app: nothing to read)


class Doing(unittest.IsolatedAsyncioTestCase):
    """badge_app do: what the wearer said, done in a data app as their taps would."""

    def test_an_open_list(self):
        shop = {"title": "Shopping", "rows": [{"checks": [], "key": "shop", "open": True},
                                              {"buttons": [{"label": "Clear", "do": [{"clear_done": "shop"}]}]}]}
        S.app_of(shop)
        self.assertEqual(S.voice_ops(shop, [{"add_item": "shop", "item": "Oat milk"}, {"check": "shop", "item": "Eggs"}]),
                         [{"add_item": "shop", "item": "Oat milk"}, {"check": "shop", "item": "Eggs", "to": True}])
        for ops, why in (([{"add_item": "list", "item": "x"}], "add_item names an open list"),
                         ([{"add_item": "shop", "item": "x" * 40}], "too long"),
                         ([{"add_item": "shop", "item": "x", "to": True}], "is .add_item, item.")):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                S.voice_ops(shop, ops)
        with self.assertRaisesRegex(ValueError, "add_item names an open list"):
            S.voice_ops(APPS["Chores"], [{"add_item": "chores", "item": "Walk"}])
        with self.assertRaisesRegex(ValueError, "1 to 20 items"):
            S.app_of({"rows": [{"checks": [], "key": "c"}]})
        self.assertEqual(S.state_of(shop, {"shop": "+Milk\n-Eggs\n-Tea"}), {"shop_done": 1, "shop_total": 3})
        self.assertEqual(S.state_of(shop, {}), {"shop_done": 0, "shop_total": 0})
        daily = dict(shop, daily=["shop"])
        self.assertEqual(S.state_of(daily, {".day": "2026-12-14", "shop": "+Milk\n-Eggs"}, today="2026-12-15"),
                         {"shop_done": 0, "shop_total": 2})

    def test_a_log_shows_as_many_entries_as_fit(self):
        diary = {"title": "Knee", "rows": [{"text": "Tap when it hurts"}, {"buttons": [{"label": "Hurts", "do": [
            {"log": "pain", "text": "hurts"}]}]}, {"text": "{pain_today} today"}, {"log": "pain", "show": 8}]}
        shown = S.app_of(diary)["rows"][3]["show"]
        self.assertTrue(1 <= shown < 8, shown)                           # (asked 8: what the rest of the page holds)
        more = dict(diary, rows=diary["rows"][:3] + [{"log": "pain", "show": shown + 1}])
        self.assertEqual(S.app_of(more)["rows"][3]["show"], shown)        # (the most that fits, not fewer)
        with self.assertRaisesRegex(ValueError, "too much for one screen"):
            S.app_of(dict(diary, rows=[{"ring": "1"}, {"ring": "1"}, {"ring": "1"}, {"log": "pain", "show": 2}]))

    def test_a_log(self):
        coffee = APPS["Coffee"]
        a = S.app_of(coffee)
        self.assertEqual(a["rows"][1], {"k": "log", "if": "cups_today > 0", "key": "cups", "show": 3, "today": True})
        self.assertEqual(S.voice_ops(coffee, [{"log": "cups", "text": "espresso", "at": "8:05"}, {"unlog": "cups"},
                                              {"log": "cups", "text": "a {cups_total}"}]),
                         [{"log": "cups", "text": "espresso", "at": "08:05"}, {"unlog": "cups"},
                          {"log": "cups", "text": "a (cups_total)"}])           # (the wearer's words, never read)
        for ops, why in (([{"log": "mugs"}], "log names a log's key"),
                         ([{"log": "cups", "at": "25:00"}], "HH:MM"),
                         ([{"log": "cups", "text": "x" * 30}], "too long"),
                         ([{"unlog": "cups", "at": "08:00"}], "does not take at")):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                S.voice_ops(coffee, ops)
        for app, why in (({"rows": [{"log": "Cups"}]}, "log is its key"),
                         ({"state": {"cups": 0}, "rows": [{"log": "cups"}]}, "apart from state names"),
                         ({"rows": [{"log": "cups", "show": 9}]}, "show, how many"),
                         ({"rows": [{"log": "cups"}], "daily": ["cups"]}, "daily is a list"),
                         ({"rows": [{"buttons": [{"label": "x", "do": [{"log": "cups"}]}]}]}, "log names a log row's key"),
                         ({"rows": [{"log": k, "show": 1} for k in "abcd"]}, "too big to keep")):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                S.app_of(app)
        with self.assertRaisesRegex(ValueError, "has one of"):
            S.screen_of({"rows": [{"log": "cups"}]})                          # (a screen keeps nothing)
        got = S.state_of(coffee, {"cups": "2026-12-14 09:00 tea\n2026-12-15 08:00 coffee\n? tea"}, today="2026-12-15")
        last = got.pop("cups_last")
        self.assertEqual(got, {"cups_today": 1, "cups_total": 3})
        ago = (time.time() - time.mktime(time.strptime("2026-12-15 08:00", "%Y-%m-%d %H:%M"))) // 60
        self.assertEqual(last, max(0, int(ago)), "minutes since the newest stamped entry")
        self.assertEqual(S.state_of(coffee, {}, today="2026-12-15")["cups_last"], -1)
        for name, why in (("cups_last", "a log's own name"), ("ago", "a function's name")):
            taken = {"title": "Taken", "state": {name: 1}, "rows": [{"big": "{cups_total}"}, {"log": "cups", "show": 2}]}
            with self.assertRaises(ValueError, msg=why):
                S.app_of(taken)
        self.assertEqual(S.log_entries(coffee, {"cups": "2026-12-14 09:00 tea\n2026-12-15 08:00 coffee\n? tea"}, most=2),
                         {"cups (newest)": "12-15 08:00 coffee; ? tea"})

    def test_a_stopwatch_counts_up(self):
        self.assertEqual(S.app_of(APPS["Stopwatch"])["timers"], {"elapsed": {"up": True}})
        for timers, why in (({"elapsed": {"up": True, "then": [{"sound": "ok"}]}}, "counts up: it never reaches 0"),
                            ({"elapsed": {"up": "yes"}}, "or {up: true}"),
                            ({"elapsed": {"down": True}}, "or {up: true}")):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                S.app_of(dict(APPS["Stopwatch"], timers=timers))

    def test_pages(self):
        pills = APPS["Pills"]
        a = S.app_of(pills)
        self.assertEqual(a["pages"]["past"]["title"], "History")
        self.assertEqual(a["rows"][2]["items"][1]["do"], [{"go": "past"}])
        self.assertEqual([r["k"] for r in S.all_rows(a)], ["big", "note", "buttons", "log", "buttons"])
        self.assertIn("pills_today", S.state_of(pills, {"pills": "2026-12-15 08:00 taken"}, today="2026-12-15"))
        page = pills["pages"]["past"]
        back = page["rows"][1]
        for app, why in (
                (dict(pills, pages={"past": dict(page, rows=page["rows"][:1] + [{"buttons": back["buttons"][1:]}])}),
                 "needs a button that goes back"),
                (dict(pills, pages={**pills["pages"], "more": page}), "no button opens page more"),
                (dict(pills, rows=pills["rows"][:2] + [{"buttons": [{"label": "x", "do": [{"go": "elsewhere"}]}]}]),
                 "go names one of the app's pages"),
                (dict(pills, pages={"back": page}), "pages: "),
                (dict(pills, pages={f"p{i}": page for i in range(S.PAGES + 1)}), "pages: "),
                (dict(pills, pages={"past": {"rows": [{"ring": "1"}] * 3 + [page["rows"][0], back]}}), "page past: too much"),
                ({"title": "x", "picture": [{"type": "circle", "x": 1, "y": 1, "r": 1}], "pages": {"p": page}},
                 "does not take pages|a drawing has no pages")):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                S.app_of(app)
        listed = dict(pills, rows=[{"checks": ["AM", "PM"], "key": "dose"}] + pills["rows"][2:],
                      pages={"past": {"rows": [{"ring": "1"}] * 2 + [page["rows"][0], back]}})
        with self.assertRaisesRegex(ValueError, "page past: too much"):
            S.app_of(listed)                  # (a checklist on the first page gives only that page more room)
        with self.assertRaisesRegex(ValueError, "go is the wearer's"):
            S.voice_ops(pills, [{"go": "past"}])
        with self.assertRaisesRegex(ValueError, "has one of"):
            S.screen_of({"rows": [{"buttons": [{"label": "x", "do": [{"go": "back"}]}]}]})

    def test_actions_checked_against_the_app(self):
        water, chores = APPS["Water"], APPS["Chores"]
        self.assertEqual(S.voice_ops(water, [{"add": "glasses", "by": 2}]), [{"add": "glasses", "by": 2}])
        self.assertEqual(S.voice_ops(chores, [{"check": "chores", "item": "Feed the cat"}]),
                         [{"check": "chores", "item": "Feed the cat", "to": True}])
        for ops, why in (([{"add": "cups"}], "add names a number in state"),
                         ([{"check": "chores", "item": "Walk"}], "item is one of chores's items"),
                         ([{"check": "todo", "item": "x"}], "check names a checklist's key"),
                         ([{"check": "chores", "item": "Feed the cat", "to": "yes"}], "to is true"),
                         ([], "1 to 8 actions")):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                S.voice_ops(chores if "check" in str(ops) else water, ops)

    async def test_done_on_screen_or_after_opening(self):
        code = S.app_code(APPS["Water"], "Water", "e" * 32, LIBRARY)
        sess = SimpleNamespace(script_hash="a" * 64, script_note="generated", device="dev", script_commands=[])
        hv = SimpleNamespace(sess=sess, ctx={})
        tile = {"id": "d" * 64, "title": "Water"}

        async def opened(s, ctx, digest):               # (the badge starts it, and it offers its command)
            s.script_hash, s.script_commands = digest, [{"name": "change", "description": "x"}]

        call = AsyncMock(return_value={"ok": True, "result": {"glasses": 3, "goal": 8}})
        with patch.object(install, "revision_source", return_value=code), \
             patch("jarvis.scripts.opening._one", new=AsyncMock(return_value=(sess, tile, None))), \
             patch.object(install, "open_app", new=AsyncMock(side_effect=opened)) as opening, \
             patch("jarvis.scripts.runtime.call_command", new=call), \
             patch("jarvis.usage._key", return_value="k"):
            with patch.object(grants, "readable", return_value=True):
                r = await dataapps.tool(hv, {"action": "do", "app_title": "water", "do": [{"add": "glasses", "by": 2}]})
            self.assertEqual(r, {"ok": True, "done": "done in “Water”, which is on screen", "now": "glasses 3, goal 8"})
            self.assertEqual(opening.await_count, 1)
            self.assertEqual(call.await_args.args[1:], ("change", [{"add": "glasses", "by": 2}]))
            with patch.object(grants, "readable", return_value=False):        # (on screen now: not opened again)
                r = await dataapps.tool(hv, {"action": "do", "do": [{"add": "glasses"}]})
            self.assertNotIn("now", r)
            self.assertEqual(opening.await_count, 1)
            r = await dataapps.tool(hv, {"action": "do", "do": [{"toggle": "glasses"}]})
            self.assertIn("toggle names a true/false", r["error"])
        written = "-- jarvis-app " + "9" * 32 + " Game\nlocal ui = use 'ui'\nui.app{}\n"
        with patch.object(install, "revision_source", return_value=written):
            r = await dataapps.tool(hv, {"action": "do", "do": [{"add": "glasses"}]})
        self.assertIn("not a data app", r["error"])


    def test_only_a_data_apps_own_change_needs_no_grant(self):
        from jarvis.scripts import runtime
        code = S.app_code(APPS["Water"], "Water", "e" * 32, LIBRARY)
        written = "-- jarvis-app " + "9" * 32 + " Game\nlocal ui = use 'ui'\nui.app{}\n"
        offer = {"list": [{"name": "change", "description": "x"}]}
        with patch.object(install, "revision_source", return_value=code):
            self.assertTrue(runtime._own_change({}, None, "commands", offer))
            self.assertFalse(runtime._own_change({}, None, "commands", {"list": [{"name": "wire", "description": "x"}]}))
            self.assertFalse(runtime._own_change({}, None, "fetch", offer))
        with patch.object(install, "revision_source", return_value=written):
            self.assertFalse(runtime._own_change({}, None, "commands", offer))
        sess = SimpleNamespace(script_commands=[{"name": "change", "description": "x"}], programs={}, script_hash="d" * 64)
        with patch.object(grants, "running", return_value=set()):        # (a data app holds no grants)
            self.assertEqual(runtime.command_schemas(SimpleNamespace(sess=sess, ctx={})), [])


class Watching(unittest.IsolatedAsyncioTestCase):
    """Standing instructions that watch a data app: its state read as its expressions read it, an if
    that must hold, and words filled from the state, all without a model."""

    def test_state_as_the_app_reads_it(self):
        app = {"state": {"glasses": 0, "goal": 8, "on": False, "pace": 1.5},
               "rows": [{"checks": ["Bed", "Cat", "Plants"], "key": "chores"}]}
        st = S.state_of(app, {"glasses": "3", "on": "true", "pace": "2.25", "chores": "Cat\nPlants\nGone"})
        self.assertEqual(st, {"glasses": 3, "goal": 8, "on": True, "pace": 2.25, "chores_done": 2, "chores_total": 3})
        kept = {"state": {"glasses": 0, "goal": 8}, "history": {"glasses": 7, "goal": 7}, "rows": []}
        self.assertEqual(S.state_of(kept, {".h": "2026-12-13 5 8\n2026-12-14 9 8", "glasses": "2"}),
                         {"glasses": 2, "goal": 8, "glasses_yesterday": 9, "goal_yesterday": 8})
        deck = {"state": {"left": 60}, "timers": {"left": {}}, "rows": [{"cards": [["a", "b"], ["c", "d"]], "key": "deck"}]}
        self.assertEqual(S.state_of(deck, {"deck": "2,1,0|2,1", "left": "12.5"}),
                         {"left": 12.5, "left_running": False, "deck_at": 2, "deck_total": 2, "deck_known": 1, "deck_done": False})

    def test_what_a_due_instruction_does(self):
        from jarvis import standing
        state = {"glasses": 3, "goal": 8}
        it = {"text": "{glasses} of {goal} glasses, {goal - glasses} to go", "say": True, "app": "Water", "if": "glasses < goal"}
        self.assertEqual(standing.watched(it, state), "3 of 8 glasses, 5 to go")
        self.assertIsNone(standing.watched(it, {"glasses": 8, "goal": 8}))           # (nothing happens)
        turn = standing.watched({"text": "Encourage me.", "app": "Water"}, state)
        self.assertEqual(turn, "Encourage me. (Water now: glasses 3, goal 8)")

    async def test_adding_one_checks_the_app_and_its_names(self):
        from jarvis import standing
        from jarvis.scripts import opening
        with tempfile.TemporaryDirectory() as tmp:
            ctx = {"cfg": {"server": {"standing_file": str(Path(tmp) / "standing.json")}}}
            hv = SimpleNamespace(ctx=ctx, sess=None)
            add = {"say": "{glasses} of {goal}", "daily": "21:00", "app": "water", "if": "glasses < goal"}
            with patch.object(opening, "state_by_title", new=AsyncMock(return_value=({"glasses": 1, "goal": 8}, "Water"))):
                ok = await standing.tool(hv, "standing_add", add)
                bad = await standing.tool(hv, "standing_add", dict(add, **{"if": "cups < 3"}))
                worse = await standing.tool(hv, "standing_add", dict(add, say="{cups}"))
                both = await standing.tool(hv, "standing_add", dict(add, instruction="Remind me"))
            self.assertTrue(ok["ok"], ok)
            self.assertEqual(ok["added"]["app"], "Water, if glasses < goal")
            kept = standing.store(ctx).items[0]
            self.assertEqual((kept["app"], kept["if"]), ("Water", "glasses < goal"))
            self.assertIn("cups is not one of the app's names", bad["error"])
            self.assertIn("cups is not one of the app's names", worse["error"])
            self.assertIn("one of them", both["error"])                         # (instruction or say: the model's choice)
            self.assertTrue(kept["say"])
            asked = {"ok": False, "needs_consent": True, "app": "Water", "say": "Ask the user"}
            with patch.object(opening, "state_by_title", new=AsyncMock(return_value=(None, asked))):
                self.assertEqual(await standing.tool(hv, "standing_add", add), asked)
            self.assertEqual(len(standing.store(ctx).items), 1)

    async def test_a_due_instruction_says_the_filled_words_or_nothing(self):
        """_run: the if holds, so the filled words are said with no model turn; it does not, so nothing."""
        from jarvis import scripts, standing
        from jarvis.scripts import opening
        sess = SimpleNamespace(listening=False, turn_task=None, cancel_turn=AsyncMock(), id=1)
        said = []

        async def speak(_sess, _ctx, text):
            said.append(text)
        ctx = {"cfg": {"server": {}}, "sessions": {}}
        it = {"id": 7, "text": "{glasses} of {goal} so far", "say": True, "app": "Water", "if": "glasses < goal", "trigger": {"daily": "21:00"}}
        for glasses, want in ((3, ["3 of 8 so far"]), (8, [])):
            said.clear()
            with patch.object(standing, "badge", return_value=sess), \
                 patch.object(opening, "state_by_title", new=AsyncMock(return_value=({"glasses": glasses, "goal": 8}, "Water"))), \
                 patch.object(scripts, "speak", new=speak), patch("jarvis.gateway.start_turn", new=AsyncMock()) as turn:
                self.assertTrue(await standing._run(ctx, it, "time"))
                if sess.turn_task:
                    await sess.turn_task
                    sess.turn_task = None
            self.assertEqual(said, want, glasses)
            turn.assert_not_awaited()                                       # (no model turn either way)


if __name__ == "__main__":
    unittest.main()
