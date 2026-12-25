"""The app corpus (tests/apps/*.lua) and the writer's examples, under the badge's check (badge_scripts/UX.md):
every app breaks the rule it says (-- ux-expect: rule) and the good ones, and every example in the writer's
prompt, pass. check_app is the badge's kernel, fonts and system libraries on this machine
(firmware/ear-voice/tests/host/build.sh). No model, no badge, no network."""
import asyncio
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "server"))
from checkout_tmp import TMP  # noqa: E402
from jarvis.scripts import install, prompts, samples  # noqa: E402

CHECK = TMP / "check_app"
ROOM = 1000                                    # check.lua's: what a refusal may take
ROOM_APP = ROOT / "tests" / "apps" / "many_flaws.lua"
APPS = sorted((ROOT / "tests" / "apps").glob("*.lua"))


def check(path, **env_more):
    """What the badge's check says about the app at path: 'ok' or the flaw."""
    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0", **env_more)
    out = subprocess.run([str(CHECK), str(path)], capture_output=True, text=True, timeout=60, env=env)
    return out.stdout.strip()


def expected(code):
    m = re.search(r"^-- ux-expect: (\S+)", code, re.M)
    return m[1] if m and m[1] != "none" else None


@unittest.skipUnless(CHECK.exists(), "build the simulator first: firmware/ear-voice/tests/host/build.sh")
class AppCorpus(unittest.TestCase):
    def test_every_cut_text_is_told_at_once(self):
        """Long texts on three screens: one refusal names all three, so one retry fixes them (a game
        once spent its three tries on one text each and was never made)."""
        said = check(ROOT / "tests" / "apps" / "long_texts.lua")
        self.assertTrue(said.startswith("ux-cut: 3 texts too long"), said)
        for start in ("Build a database t", "The front desk und", "Data is copied to "):
            self.assertIn(start, said)
        self.assertLessEqual(len(said.encode()), ROOM, said)                   # (a refusal's room)

    def test_every_flaw_of_a_screen_is_told_at_once_with_what_the_screen_held(self):
        """Three flaws on one screen: one refusal names all three and where everything is, so the writer
        fixes the screen in one more try (told one a try, such an app took every try and was not made)."""
        said = check(ROOM_APP)
        for flaw in ("ux-main: buttons plus and reset are both main", "Also ux-layout: control tiny",
                     "is 20x20 px", 'Also ux-layout: the texts "Home team"', "After: the first screen. Screen (240 x 240 px):"):
            self.assertIn(flaw, said)
        screen = said.split("Screen (240 x 240 px): ", 1)[1]
        for item in ('"Scores 0" x ', "control tiny x ", "control plus x ", "control reset x ", '"Reset" x '):
            self.assertIn(item, screen)
        self.assertRegex(screen, r'control tiny x \d+\.\.\d+ y \d+\.\.\d+')
        self.assertLessEqual(len(said.encode()), ROOM, said)

    def test_a_refusal_fits_what_the_badge_passes_on(self):
        """The check's room is the kernel's limit less its "load: " and NUL; a crowded screen's picture is cut
        between items, never mid-word, and says how many more there were."""
        from jarvis import protocol as P
        source = (ROOT / "badge_scripts/lib/check.lua").read_text()
        self.assertIn(f"local ROOM, FLAWS = {ROOM}, ", source)
        self.assertLessEqual(ROOM + len("load: ") + 1, P.LIMITS["error_text"])
        said = check(ROOT / "tests" / "apps" / "page_too_long.lua")
        self.assertLessEqual(len(said.encode()), ROOM, said)
        self.assertRegex(said, r"y \d+\.\.\d+(; \+\d+ more)?$")

    def test_a_frame_too_heavy_is_told_by_its_shapes(self):
        """A frame over its instructions: the refusal says how many shapes it drew, which the writer can
        change (told only a number of instructions, it trimmed a little and was refused again)."""
        said = check(ROOT / "tests" / "apps" / "slow_frame.lua")
        self.assertRegex(said, r"^ux-slow: frame took \d+ instructions \(budget 42000\) drawing 500 shapes: draw fewer shapes each frame")

    def test_a_label_too_large_is_told_the_size_that_fits(self):
        """A short text at a size wider than its label: the size is the fix, so the refusal gives it."""
        said = check(ROOT / "tests" / "apps" / "big_label.lua")
        self.assertRegex(said, r'^ux-cut: 1 label too large for the width given \(ui\.label\{w =\}\), use the size that fits '
                               r'or give more width: "TiDB" \(size 1[23]\d fits its 320 px\)\. After: the first screen')
        self.assertNotIn("shorten", said)

    def test_an_empty_list_of_colours_says_how_a_label_takes_them(self):
        said = check(ROOT / "tests" / "apps" / "no_colours.lua")
        self.assertIn("ui.label{color = {'#ff3d71', '#ffe600', ...}}: a list of colours needs at least one", said)

    def test_text_too_faint_to_read_is_told_with_its_colours(self):
        said = check(ROOT / "tests" / "apps" / "faint_text.lua")
        self.assertRegex(said, r'^ux-contrast: the text "there" in #502538 on #09111e is too faint to read \(contrast 1\.5, '
                               r'at least 1\.7\): for text use ui\.colors\.ink, dim, accent, warn or danger')
        self.assertNotIn('"ok"', said.split(". After:")[0])                 # (dark on its own light panel: readable)

    def test_every_rule_catches_its_apps_and_good_apps_pass(self):
        self.assertTrue(APPS, "tests/apps holds the corpus")
        for app in APPS:
            with self.subTest(app=app.name):
                said, rule = check(app), expected(app.read_text())
                if rule:
                    self.assertTrue(said.startswith(rule + ":"), said)
                    self.assertIn("After: ", said)
                else:
                    self.assertEqual(said, "ok")

    def test_the_writers_examples_pass(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, text in prompts.EXAMPLES.items() | {("group", prompts.GROUP_EXAMPLE)}:
                with self.subTest(example=name):
                    path = Path(folder) / f"{name}.lua"
                    path.write_text(re.search(r"```lua\n(.*?)```", text, re.S)[1])
                    self.assertEqual(check(path), "ok")


# A forecast app whose data screen breaks only on real data: '%d' of -3.5 raises. The check's old {}
# answer showed its "No forecast" screen and passed it.
URL = "https://api.example.test/forecast?city=beijing"
FORECAST = """-- jarvis-app 0000000000000000000000000000c0e4 Forecast
local ui = use 'ui'
ui.app{
  init = {},
  view = function(s)
    if not s.hours then
      return ui.page{ui.title('Weather'), ui.note(s.err or 'Loading'), ui.buttons{{'get', 'Refresh', main = true}}}
    end
    local values, labels = {}, {}
    for i, h in ipairs(s.hours) do values[i], labels[i] = h.c, h.at end
    return ui.page{ui.title(s.city), ui.big(('%d°'):format(s.hours[1].c)),
      ui.chart{kind = 'line', values = values, labels = labels}, ui.buttons{{'get', 'Refresh', main = true}}}
  end,
  update = function(s, e, fx)
    if e.type == 'start' or e.tap == 'get' then fx.fetch('URL', 'got')
    elseif e.type == 'got' then
      if e.ok and type(e.value) == 'table' and e.value.hours then s.city, s.hours = e.value.city, e.value.hours
      else s.err = 'No forecast' end
    end
  end,
}
""".replace("URL", URL)
ANSWER = {"city": "Beijing", "hours": [{"c": -3.5, "at": f"{h:02d}"} for h in range(0, 24, 2)]}


@unittest.skipUnless(CHECK.exists(), "build the simulator first: firmware/ear-voice/tests/host/build.sh")
class FetchSamples(unittest.TestCase):
    """The check answers fetch with what the URL answered (scripts/samples.py), so the screen showing
    the data is judged; while Jarvis tries an app on, a URL it lacks is asked for (ux-sample)."""

    def run_check(self, answers, last=False):
        with tempfile.TemporaryDirectory() as folder:
            app, lib = Path(folder) / "app.lua", Path(folder) / "samples.lua"
            app.write_text(FORECAST)
            env = {}
            if answers is not None:                     # (None: no library, as an install from Kept)
                lib.write_bytes(samples.source(answers, last))
                env["CHECK_SAMPLES"] = str(lib)
            return check(app, **env)

    def test_the_data_screen_is_judged_with_the_real_answer(self):
        self.assertEqual(self.run_check(None), "ok")                        # (what the check saw before)
        said = self.run_check({URL: ANSWER})
        self.assertTrue(said.startswith("ux-error:"), said)
        self.assertIn("integer representation", said)

    def test_a_missing_url_is_asked_for_while_jarvis_tries_the_app_on(self):
        self.assertEqual(self.run_check({"https://other.test/": False}), "ux-sample: " + URL)
        self.assertEqual(samples.wanted("load: ux-sample: " + URL), URL)
        self.assertEqual(self.run_check({"https://other.test/": False}, last=True), "ok")   # the rest: {}
        self.assertEqual(self.run_check({URL: False}), "ok")                # it could not be fetched

    def test_try_on_fetches_what_the_check_asks_and_tries_again(self):
        sess = type("Sess", (), {})()
        sess.files, sess.samples, sess.samples_on, sess.samples_last = {}, {}, False, False
        tries, synced, fetched = [], [], []

        async def once(sess_, ctx, code, **kw):
            tries.append(sess_.samples_on)
            return None if URL in sess_.samples else "ux-sample: " + URL

        async def learn(sess_, ctx, url):
            fetched.append(url)
            sess_.samples[url] = ANSWER

        async def sync(sess_, ctx):
            synced.append(sess_.samples_on)

        saved = install._try_once, samples.learn, install.sync_files
        install._try_once, samples.learn, install.sync_files = once, learn, sync
        try:
            self.assertIsNone(asyncio.run(install.try_on(sess, {}, FORECAST, command="new@")))
            self.assertEqual((tries, fetched, synced), ([True, True], [URL], [False]))
            tries.clear()
            self.assertIsNone(asyncio.run(install.try_on(sess, {}, "local ui = use 'ui'", command="new@")))
            self.assertEqual(tries, [False])                                # (no fetch: nothing to ask)
        finally:
            install._try_once, samples.learn, install.sync_files = saved


if __name__ == "__main__":
    unittest.main()
