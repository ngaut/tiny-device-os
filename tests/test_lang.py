"""The system UI's languages: lang.lua's lookups in plain Lua, the English words (badge_scripts/words.txt),
and Jarvis's part (server/jarvis/words.py): the model's words guarded, kept, and sent to the shell once."""
from pathlib import Path
import asyncio
import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))
from jarvis.scripts.screens import BADGE_GLYPHS  # noqa: E402
from jarvis import badge, config, turn, words  # noqa: E402
from jarvis import protocol as P  # noqa: E402
from jarvis.scripts import install  # noqa: E402
from test_shell_policy import lua_host  # noqa: E402

SOURCE = (ROOT / "badge_scripts/lib/lang.lua").read_text(encoding="utf-8")
CODES = re.findall(r"'(\w+)'", SOURCE.split("L.CODES = {", 1)[1].split("}", 1)[0])


def context(folder):
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["server"]["scripts_dir"] = str(ROOT / "badge_scripts")
    for name in ("standing", "home", "memory", "grants"):
        cfg["server"][f"{name}_file"] = str(Path(folder) / f"{name}.json")
    return {"cfg": cfg, "app_dir": Path(folder), "sessions": {}}


class Link:
    """A badge's link: what Jarvis sent it."""
    def __init__(self):
        self.sent, self.ws = [], SimpleNamespace(closed=False)
        self.caps, self.state, self.script_hash, self.widget, self.asking = set(), {}, None, None, None
        self.shell_up = SimpleNamespace(set=lambda: None)

    async def send(self, type_, **kw):
        self.sent.append((type_, kw))

    def words(self):
        """The tables sent, each put together from its parts as the shell does."""
        out = []
        for t, kw in self.sent:
            w = kw.get("data", {}).get("words") if t == P.SHELL_MSG else None
            if w:
                if w["part"] == 1:
                    out.append(dict(w, text=""))
                out[-1]["text"] += w["text"]
                assert len(w["text"].encode("utf-8")) <= words.PART and w["text"].endswith("\n")
        return out


class Model:
    """The model: Chinese for each word asked (a few wrong the first time), counting its calls."""
    def __init__(self, wrong=()):
        self.calls, self.wrong = [], set(wrong)

    async def stream(self, messages, tools, on_text, stats=None, overrides=None):
        asked = json.loads(messages[-1]["content"].split("\n")[-1])
        self.calls.append(asked)
        out = {}
        for k in asked:
            if k in self.wrong and len(self.calls) == 1:
                out[k] = "坏"                                   # (no %s where the English has one)
            else:
                out[k] = "译" + "".join(re.findall(r"%[st]", k))
        return "```json\n" + json.dumps(out, ensure_ascii=False) + "\n```", []


class Lang(unittest.TestCase):
    def test_lookups(self):
        run = subprocess.run([str(lua_host()), str(ROOT / "tests/lang_lib.lua"), str(ROOT)],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("checks passed", run.stdout)

    def test_the_english_words(self):
        keys = words.english({"cfg": {"server": {"scripts_dir": str(ROOT / "badge_scripts")}}})
        self.assertGreater(len(keys), 250)
        self.assertEqual(len(keys), len(set(keys)), "each once")
        for k in keys:
            self.assertFalse("\t" in k or k != k.strip(), repr(k))
            self.assertFalse(re.findall(r"%[^st%]", k.replace("%s%", "%s")), f"only %s and %t: {k!r}")

    def test_each_language_is_named_in_itself_and_drawable(self):
        names = dict(re.findall(r"(\w+) = '([^']+)'", SOURCE.split("L.NAMES = {", 1)[1].split("}", 1)[0]))
        self.assertEqual(set(CODES), set(names))
        self.assertEqual(set(CODES), set(badge.LANGUAGES), "Jarvis knows each")
        for name in names.values():
            self.assertFalse({c for c in name if ord(c) > 126 and c not in BADGE_GLYPHS}, name)


class Guard(unittest.TestCase):
    def test_what_the_shell_cannot_use_stays_english(self):
        keys = ["Settings", "Next try in %ss", "Connecting to %t", "Offline", "Wi-Fi", "Home"]
        kept, why = words.guard(keys, {"Settings": "设置", "Next try in %ss": "稍后重试", "Connecting to %t": "正在连接%t",
                                       "Offline": "离\n线", "Wi-Fi": "Wi-Fi \U0001F4F6", "Home": 3})
        self.assertEqual(kept, {"Settings": "设置", "Connecting to %t": "正在连接%t"})
        self.assertEqual(set(why), {"Next try in %ss", "Offline", "Wi-Fi", "Home"})
        self.assertIn("%s", why["Next try in %ss"])
        self.assertIn("cannot draw", why["Wi-Fi"])

    def test_the_model_is_asked_again_for_what_it_got_wrong(self):
        model = Model(wrong={"Next try in %ss"})
        kept = asyncio.run(words.translate(model, "zh", ["Settings", "Next try in %ss"]))
        self.assertEqual(kept, {"Settings": "译", "Next try in %ss": "译%s"})
        self.assertEqual(model.calls[1], ["Next try in %ss"], "only the word it got wrong")

    def test_no_usable_words_is_a_failure_not_a_table(self):
        class Silent:
            async def stream(self, *a, **k):
                return "Sorry, I can't.", []
        with self.assertRaises(ValueError):
            asyncio.run(words.translate(Silent(), "ja", ["Settings"]))


class Offer(unittest.TestCase):
    """The shell says its language and which words it has; Jarvis writes them once and sends them once."""

    def test_written_once_kept_and_sent_once(self):
        async def run(folder):
            ctx = context(folder)
            ctx["llm"] = model = Model()
            link = Link()
            install.handle(link, ctx, {"type": "script_event", "name": "language", "data": {"lang": "ja", "words": ""}})
            install.handle(link, ctx, {"type": "script_event", "name": "language", "data": {"lang": "ja", "words": ""}})
            await asyncio.gather(*ctx["words_writing"].values())
            await asyncio.sleep(0)
            self.assertEqual(len(model.calls), 1, "written once, though asked twice while writing")
            sent = link.words()
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["lang"], "ja")
            lines = sent[0]["text"].splitlines()
            self.assertEqual(len(lines), len(words.english(ctx)))
            self.assertEqual(lines[0].split("\t")[0], words.english(ctx)[0])
            self.assertEqual(words.table(ctx, "ja"), {"id": sent[0]["id"], "text": sent[0]["text"]})
            self.assertGreater(sum("words" in kw.get("data", {}) for _, kw in link.sent), 1, "in parts")

            install.handle(link, ctx, {"type": "script_event", "name": "shell_started",
                                       "data": {"lang": "ja", "words": sent[0]["id"]}})
            await asyncio.sleep(0)
            self.assertEqual(len(link.words()), 1, "it has them: nothing sent")
            install.handle(link, ctx, {"type": "script_event", "name": "language", "data": {"lang": "ja", "words": "old"}})
            await asyncio.sleep(0)
            self.assertEqual(len(link.words()), 2, "it has others: sent from what Jarvis keeps")
            self.assertEqual(len(model.calls), 1, "no new writing")
            install.handle(link, ctx, {"type": "script_event", "name": "language", "data": {"lang": "en", "words": ""}})
            await asyncio.sleep(0)
            self.assertEqual((len(link.words()), len(model.calls)), (2, 1), "English needs none")
        with tempfile.TemporaryDirectory() as folder:
            asyncio.run(run(folder))

    def test_new_english_words_are_written_again(self):
        with tempfile.TemporaryDirectory() as folder:
            ctx = context(folder)
            words.keep(ctx, "de", {"Settings": "Einstellungen"})
            self.assertIn("Settings\tEinstellungen\n", words.table(ctx, "de")["text"])
            kept = json.loads((Path(folder) / ".words/de.json").read_text())
            kept["english"] = "older"
            (Path(folder) / ".words/de.json").write_text(json.dumps(kept))
            self.assertIsNone(words.table(ctx, "de"), "made from other English words")


class JarvisSpeaksIt(unittest.TestCase):
    """The shell says its language as it starts and on coming online; Jarvis tells the model."""

    def test_the_shell_says_it_and_the_model_is_told(self):
        async def run(folder):
            ctx = context(folder)
            ctx["llm"] = Model()
            link = Link()
            hv = SimpleNamespace(ctx=ctx, state={}, sess=link)
            self.assertNotIn("the badge's language", turn.live_status(hv, set()))   # (English: nothing added)
            install.handle(link, ctx, {"type": "script_event", "name": "language", "data": {"lang": "zh"}})
            self.assertIn("the badge's language (the user chose it): Simplified Chinese", turn.live_status(hv, set()))
            self.assertEqual(badge.Badge(ctx, link).language, "Simplified Chinese (简体中文)")
            install.handle(link, ctx, {"type": "script_event", "name": "language", "data": {"lang": "klingon"}})
            self.assertEqual(ctx["language"], "zh", "an unknown code changes nothing")
            await asyncio.gather(*ctx.get("words_writing", {}).values())
        with tempfile.TemporaryDirectory() as folder:
            asyncio.run(run(folder))


if __name__ == "__main__":
    unittest.main()
