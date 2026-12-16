"""Jarvis's face on Home as the model styles it (server/jarvis/face.py, badge_face; badge_scripts/lib/facekit.lua
pack/unpack and the shell's {face} message). Offline: no model, no badge.
    python -m unittest tests.test_face"""
import asyncio
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "server"), str(ROOT / "tests")]
from jarvis import config, face, protocol as P, tools  # noqa: E402
from test_shell_policy import lua_host  # noqa: E402

BUILT_IN = 28_070                     # the built-in face's worst frame on the host (FACE_LUA, tests/face_cost.lua)
# A busy face: every part set, the costliest background, letters for eyes, every mood, every extra.
BUSY = {
    "palette": {"bg": "#101820", "main": "pink", "accent": "white", "dim": "gray"},
    "background": {"kind": "rain", "glyphs": "01", "density": 1, "speed": 4, "scanlines": True},
    "eyes": {"shape": "letter", "letters": ["o", "x"], "size": 90, "gap": 120, "y": 100, "highlight": False},
    "mouth": {"shape": "wave", "width": 140, "y": 200, "color": "cyan"},
    "brows": "always",
    "motion": {"blink": 2000, "bob": 20, "bob_speed": 5, "jitter": 8, "morph": 2},
    "moods": {m: {"color": "yellow", "eyes": "heart", "mouth": "curve", "background_color": "#200010"}
              for m in face.MOODS},
    "extras": [{"kind": "letter", "value": "j", "x": 20 + 30 * i, "y": 30, "size": 40, "color": "orange"}
               for i in range(face.EXTRAS - 1)] + [{"kind": "text", "value": "007", "x": 120, "y": 220}],
}


def lua(script, *args):
    with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False, encoding="utf-8") as f:
        f.write(script)
    try:
        return subprocess.run([str(lua_host()), f.name, str(ROOT), *args], capture_output=True, text=True, timeout=60)
    finally:
        os.unlink(f.name)


# facekit in plain Lua: unpack what Jarvis packed, pack it again, make the face and draw its frames,
# counting VM instructions as tests/face_cost.lua does (gfx stubbed).
FACE_LUA = r"""
local ROOT, text = arg[1], arg[2]
local K = assert(loadfile(ROOT .. '/badge_scripts/lib/facekit.lua'))()
gfx = setmetatable({}, {__index = function() return function() return 10 end end})
local count = 0
local function cost(f)
  count = 0
  debug.sethook(function() count = count + 1 end, '', 1)
  f()
  debug.sethook()
  return count
end
local spec = K.unpack(text)
print(K.pack(spec))
print('--')
print(type(spec.background and spec.background.glyphs), type(spec.extras and spec.extras[#spec.extras].value))
local f
local made = cost(function() f = K.new(spec) end)
local worst, t = 0, 0
local MOODS = {'neutral', 'happy', 'sad', 'angry', 'surprised', 'sleepy', 'thinking', 'love'}
for fr = 1, 240 do
  t = t + 33
  local m = MOODS[(fr < 80 and fr or fr // 10) % #MOODS + 1]
  local phase = ({'idle', 'speaking', 'listening', 'thinking'})[fr % 4 + 1]
  worst = math.max(worst, cost(function() f.draw({mood = m, phase = phase, level = 70, t = t}, 33) end))
end
print(('new %d frame %d'):format(made, worst))
"""


class Check(unittest.TestCase):
    def test_a_face_is_checked_and_normalized(self):
        full = dict(BUSY, moods={m: {"color": "yellow", "eyes": "oval", "mouth": "curve", "background_color": "#200010"}
                                 for m in face.MOODS},
                    background={"kind": "stars", "density": 1, "scanlines": True},
                    extras=BUSY["extras"][:1] + BUSY["extras"][-1:])
        spec = face.check(full)                     # (every part set, within what the badge can draw)
        self.assertEqual(spec["palette"]["main"], 0xff6b9a)
        self.assertEqual(spec["eyes"]["letters"], ["O", "X"])
        self.assertEqual(set(spec["moods"]), set(face.MOODS))
        self.assertEqual(spec["extras"][0]["value"], "J")
        self.assertLessEqual(len(face.packed(spec).encode()), face.PACKED)

    def test_wrong_fields_say_what_to_change(self):
        for args, why in (
                ({}, "say what to change"),
                ({"nose": {}}, "does not take nose"),
                ({"eyes": {"shape": "star"}}, "eyes shape is one of"),
                ({"eyes": {"size": 200}}, "eyes size is a number from 16 to 90"),
                ({"eyes": {"shape": "glyph"}}, "needs glyph"),
                ({"eyes": {"shape": "letter"}}, "needs letters"),
                ({"eyes": {"shape": "letter", "letters": ["好", "o"]}}, "one letter, digit"),
                ({"palette": {"main": "teal"}}, "a colour is"),
                ({"background": {"kind": "lava"}}, "background kind is one of"),
                ({"background": {"kind": "terminal", "text": []}}, "1 to 6 lines"),
                ({"moods": {"bored": {}}}, "moods is"),
                ({"moods": {"happy": {"size": 3}}}, "does not take size"),
                ({"motion": {"blink": True}}, "blink is a number"),
                ({"extras": [{"kind": "text"}]}, "needs kind and value"),
                ({"extras": [{"kind": "letter", "value": "j"}] * (face.EXTRAS + 1)}, "up to"),
                ({"brows": "sometimes"}, "brows is one of")):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                face.check(args)

    def test_the_tool_is_offered_with_its_spec(self):
        self.assertIn("badge_face", tools.SPECS)
        names = [t["function"]["name"] for t in tools.schemas({"script"})]
        self.assertIn("badge_face", names)
        self.assertNotIn("badge_face", [t["function"]["name"] for t in tools.schemas(set())])


class Keep(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        cfg = copy.deepcopy(config.DEFAULTS)
        cfg["server"]["face_file"] = str(Path(self.dir.name) / "face.json")
        self.ctx = {"cfg": cfg}
        self.sent = []

        async def send(kind, **data):
            self.sent.append((kind, data))
        self.sess = SimpleNamespace(ws=SimpleNamespace(closed=False), send=send)
        self.hv = SimpleNamespace(ctx=self.ctx, sess=self.sess)

    def tearDown(self):
        self.dir.cleanup()

    async def test_kept_sent_restored_and_reset(self):
        await face.on_shell(self.ctx, self.sess)
        self.assertEqual(self.sent, [], "never restyled: the shell is told nothing")
        got = await face.tool(self.hv, {"eyes": {"shape": "diamond"}, "palette": {"main": "green"}})
        self.assertTrue(got["ok"], got)
        self.assertEqual(self.sent[-1], (P.SHELL_MSG, {"data": {"face": {"palette": {"main": 0x34c759},
                                                                          "eyes": {"shape": "diamond"}}}}))
        self.assertIn("eyes diamond", face.status_line(self.hv))
        again = face.Face(self.ctx["cfg"]["server"]["face_file"])
        self.assertEqual(again.spec, face.store(self.ctx).spec, "kept across a restart of Jarvis")
        self.sent.clear()
        await face.on_shell(self.ctx, self.sess)
        self.assertEqual(self.sent[-1][1]["data"]["face"]["eyes"], {"shape": "diamond"}, "a shell start gets it again")
        bad = await face.tool(self.hv, {"eyes": {"shape": "star"}})
        self.assertFalse(bad["ok"])
        self.assertEqual(face.store(self.ctx).spec["eyes"], {"shape": "diamond"}, "a refused face changes nothing")
        both = await face.tool(self.hv, {"reset": True, "palette": {"main": "pink"}})
        self.assertIn("takes nothing else", both["error"])
        await face.tool(self.hv, {"reset": True})
        self.assertEqual(self.sent[-1], (P.SHELL_MSG, {"data": {"face": False}}))
        self.assertEqual(face.status_line(self.hv), "")
        self.sess.ws.closed = True
        got = await face.tool(self.hv, {"mouth": {"shape": "dots"}})
        self.assertIn("when it is back online", got["done"])


STILL_LUA = r"""
local ROOT, text = arg[1], arg[2]
local K = assert(loadfile(ROOT .. '/badge_scripts/lib/facekit.lua'))()
gfx = setmetatable({}, {__index = function() return function() return 10 end end})
local f = K.new(K.unpack(text) or {})
local key
for t = 0, 3000, 33 do                -- (an idle face: its outlines made, then a frame between blinks)
  f.draw({mood = 'neutral', phase = 'idle', level = 0, t = t}, 33)
  key = f.still({mood = 'neutral', phase = 'idle', level = 0, t = t})
end
print(key or 'moving')
"""


class OnTheBadge(unittest.TestCase):
    def test_a_calm_restyled_face_keeps_still_and_a_moving_one_does_not(self):
        calm = face.packed(face.check({"palette": {"main": "#7fb3ff", "bg": "#06101c"}, "eyes": {"shape": "oval"},
                                       "mouth": {"shape": "curve"}, "motion": {"blink": 7000}}))
        run = lua(STILL_LUA, calm)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotEqual(run.stdout.strip(), "moving", "Home skips redrawing it between blinks")
        for moving in ({"motion": {"bob": 2}}, {"eyes": {"shape": "letter", "letters": ["O", "O"]}},
                       {"background": {"kind": "stars"}}):
            with self.subTest(moving=moving):
                run = lua(STILL_LUA, face.packed(face.check(moving)))
                self.assertEqual(run.stdout.strip(), "moving", "what the description warns costs power")


    def test_kept_as_text_and_the_costliest_faces_within_the_budget(self):
        extras = [{"kind": "letter", "value": "j", "x": 20 + 30 * i, "y": 30, "size": 40} for i in range(5)]
        for spec in (BUSY, {"eyes": {"shape": "heart"}, "extras": extras[:1]},   # (146 and 97 ms a frame on the
                     {"eyes": {"shape": "rounded"}}):                         # badge, 59 built in; and Home's frame
            with self.assertRaisesRegex(ValueError, "too costly to draw"):      # cut off past 60 000 instructions)
                face.check(spec)
        costly = [   # (near the budget, each a different way)
            {"eyes": {"shape": "rect"}, "background": {"kind": "rain", "glyphs": "01"}},
            {"eyes": {"shape": "diamond"}, "background": {"kind": "stars"},
             "extras": [{"kind": "text", "value": "007", "x": 120, "y": 220}]},
            {"extras": extras[:2]},
            {"mouth": {"shape": "letter", "letter": "o"}, "background": {"kind": "plasma", "scanlines": True}},
            {"moods": {m: {"eyes": "diamond"} for m in face.MOODS}, "background": {"kind": "dots"}},
        ]
        for spec in costly:
            with self.subTest(spec=sorted(spec)):
                checked = face.check(spec)
                text = face.packed(checked)
                run = lua(FACE_LUA, text)
                self.assertEqual(run.returncode, 0, run.stderr)
                repacked, _, rest = run.stdout.partition("--\n")
                kinds, _, cost = rest.partition("\n")
                self.assertEqual(set(repacked.strip().split("\n")), set(text.split("\n")),
                                 "the same face back from the store")
                made, worst = (int(x) for x in cost.split()[1::2])
                # (time on the badge is what face.COST holds, timed there; here the kernel's own limits)
                self.assertLess(made, 200_000, "making it within the shell's start")
                self.assertLess(worst, face.BASE_COST + face.BUDGET + 2_000,
                                "within a quarter more than the built-in face, leaving the shell its share of a frame")
        run = lua(FACE_LUA, face.packed(face.check(costly[0])))
        self.assertEqual(run.stdout.partition("--\n")[2].split("\n")[0].split(), ["string", "nil"],
                         "text that reads as a number stays text (rain glyphs '01')")
        run = lua(FACE_LUA, face.packed(face.check(costly[1])))
        self.assertEqual(run.stdout.partition("--\n")[2].split("\n")[0].split(), ["nil", "string"],
                         "an extra's text '007' too")


if __name__ == "__main__":
    unittest.main()
