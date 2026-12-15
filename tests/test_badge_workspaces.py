"""Two authenticated WebSocket badges on one Jarvis Cloud instance."""
import asyncio
import copy
import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import auth, config, conversation, gateway, grants, protocol as P, scripts


class BadgeWorkspaces(unittest.IsolatedAsyncioTestCase):
    async def connect(self, client, identity, token=None):
        device, key = identity
        ws = await client.ws_connect(P.WS_PATH)
        cn = auth.new_nonce()
        await ws.send_json(dict(type=P.HELLO, device=device, cnonce=cn, abi=P.ABI_VERSION, conversation_resume=True))
        challenge = await ws.receive_json(timeout=2)
        sn = challenge["snonce"]
        self.assertEqual(challenge["proof"], auth.server_proof(key, cn, sn))
        await ws.send_json(dict(type=P.AUTH, mac=auth.client_mac(key, sn, cn), resume_token=token))
        welcome = await ws.receive_json(timeout=2)
        self.assertEqual(welcome["type"], P.WELCOME)
        return ws, welcome["session"]

    def test_fresh_worker_restores_only_this_badges_spoken_exchange(self):
        from types import SimpleNamespace
        cfg = {"server": {"admin_token": "fixture-secret"}}
        def fresh():
            return dict(cfg=cfg, app_dir="test")
        source = fresh()
        token = conversation.checkpoint(source, SimpleNamespace(device="one"),
                                        [{"role": "user", "content": "Let's play Chinese chess"},
                                         {"role": "assistant", "content": "Which pieces?"}])
        other = fresh()
        conversation.restore(other, "two", token)
        conversation.restore(other, "one", token[:-4] + "0000")
        self.assertNotIn("history", other)
        restored = fresh()
        conversation.restore(restored, "one", token)
        self.assertEqual([m["content"] for m in restored["history"]],
                         ["Let's play Chinese chess", "Which pieces?"])
        restored["history"].append({"role": "user", "content": "Both sides"})
        conversation.restore(restored, "one", token)
        self.assertEqual(len(restored["history"]), 3)

    def test_returning_worker_recovers_tapped_answer_and_rejects_older_token(self):
        from types import SimpleNamespace
        from secrets import token_hex
        cfg = {"server": {"admin_token": "fixture"}}
        a, b = (dict(cfg=cfg, app_dir="test") for _ in range(2))
        sess = SimpleNamespace(device="one")
        topic, choice = token_hex(12), token_hex(12)
        old = conversation.checkpoint(a, sess, [{"role": "user", "content": topic}])
        conversation.restore(b, sess.device, old)
        transcript = [{"role": "user", "content": "Use my selection"},
                      {"role": "assistant", "tool_calls": [{"id": "1", "function": {"name": "badge_ask"}}]},
                      {"role": "tool", "tool_call_id": "1", "content": '{"answers":["' + choice + '"]}'},
                      {"role": "assistant", "tool_calls": [{"id": "1", "function": {"name": "another_tool"}}]},
                      {"role": "tool", "tool_call_id": "1", "content": '{"answers":["unrelated"]}'}]
        latest = conversation.checkpoint(b, sess, transcript)
        a["history"] = [{"role": "user", "content": topic}]
        conversation.restore(a, sess.device, latest)
        self.assertIn(topic, str(a["history"]))
        self.assertIn(choice, str(a["history"]))
        self.assertNotIn("unrelated", str(a["history"]))
        conversation.restore(a, sess.device, old)
        self.assertIn(choice, str(a["history"]))

    def test_all_answers_fit_as_individual_messages(self):
        import json
        import secrets
        from types import SimpleNamespace
        cfg = {"server": {"admin_token": "fixture"}}
        device = SimpleNamespace(device="fixture")
        source, restored = (dict(cfg=cfg, app_dir="test") for _ in range(2))
        answers = [{"question": secrets.token_hex(12), "picked": [secrets.token_hex(7) for _ in range(4)]}
                   for _ in range(4)]
        messages = [{"role": "user", "content": "Use my choices"},
                    {"role": "assistant", "tool_calls": [{"id": "q", "function": {"name": "badge_ask"}}]},
                    {"role": "tool", "tool_call_id": "q", "content": json.dumps({"answers": answers})},
                    {"role": "assistant", "content": "Done"}]
        token = conversation.checkpoint(source, device, messages)
        conversation.restore(restored, device.device, token)
        history = restored["history"]
        self.assertEqual(history[0], messages[0])
        self.assertEqual(history[-1], messages[-1])
        for i, answer in enumerate(answers):
            self.assertEqual(json.loads(history[i + 1]["content"].removeprefix("Badge answer: ")), answer)

    async def test_followup_prompt_after_replacing_the_cloud_process(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        with tempfile.TemporaryDirectory() as tmp:
            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["server"].update(workspace_dir=tmp + "/private", log_dir=tmp, admin_token="fixture",
                                 devices_file=tmp + "/devices.sqlite3", scripts_dir=tmp)
            identity = None
            token = None
            for prompt, count in [("Let's play Chinese chess.", 0), ("Can I select the pieces?", 1)]:
                llm = AsyncMock(return_value=("", []))
                ctx = dict(cfg=cfg, llm=SimpleNamespace(stream=llm), asr=None, tts=None)
                app = gateway.make_app(ctx)
                if not identity:
                    identity = ctx["devices"].add("test", "")
                async with TestClient(TestServer(app)) as client:
                    ws, sid = await self.connect(client, identity, token)
                    res = await client.post("/api/say", json={"text": prompt, "session": sid},
                                            headers={"Authorization": "Bearer fixture"})
                    self.assertEqual(res.status, 200)
                    while True:
                        msg = await ws.receive_json(timeout=3)
                        if msg["type"] == P.METRICS:
                            break
                    self.assertEqual(msg["history_turns"], count)
                    token = msg["resume_token"]
                    self.assertNotIn("resume_token", ctx["turns"][0])
                    if count:
                        messages = llm.await_args.args[0]
                        self.assertIn({"role": "user", "content": "Let's play Chinese chess."}, messages)
                        self.assertEqual(messages[-1]["content"], prompt)
                    await ws.close()

    def test_an_install_whose_answer_the_link_lost_counts_when_the_badge_comes_back_running_it(self):
        from types import SimpleNamespace as NS
        code = "-- app\n"
        old = NS(device="one", script_hash="")                       # the connection that dropped
        back = NS(device="one", script_hash=scripts.sha(code))       # its hello names the app it runs
        other = NS(device="two", script_hash=scripts.sha(code))
        self.assertFalse(scripts.install.runs_now({"sessions": {2: other}}, old, code))
        self.assertTrue(scripts.install.runs_now({"sessions": {1: back, 2: other}}, old, code))

    async def test_reconnect_and_routing(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["server"].update(workspace_dir=tmp + "/badges", log_dir=tmp,
                                 devices_file=tmp + "/devices.sqlite3", scripts_dir=tmp)
            root = {"cfg": cfg}
            app = gateway.make_app(root)
            a, b = [root["devices"].add("test", "") for _ in range(2)]
            async with TestClient(TestServer(app)) as client:
                first, sid_a = await self.connect(client, a)
                second, sid_b = await self.connect(client, b)
                left, right = (root["workspaces"][d] for d in (a[0], b[0]))
                app = "-- jarvis-app " + "b" * 32 + " Private\nshow('private')\n"
                scripts.remember_revision(left, app)
                grants.set_program(left, "one", {"speak"}, "badge")
                left["history"] = [{"role": "user", "content": "test"}]
                self.assertFalse((scripts.app_dir(right) / ".revisions" / scripts.sha(app)).exists())
                self.assertFalse(grants.recorded(right, "one"))
                self.assertEqual((await client.get("/api/scripts")).status, 409)
                res = await client.post("/api/say", params={"device": a[0]},
                                        json={"session": sid_b, "text": "test"})
                self.assertEqual(res.status, 409)
                replacement, sid_new = await self.connect(client, a)
                self.assertEqual((await first.receive_json(timeout=2))["message"], gateway.REPLACED)
                self.assertEqual(set(root["sessions"]), {sid_new, sid_b})
                self.assertEqual(root["sessions"][sid_new].history, left["history"])
                self.assertFalse(root["sessions"][sid_b].history)
                res = await client.post("/api/wifi", params={"device": b[0]}, json={"ssid": "fixture"})
                self.assertEqual(res.status, 200)
                self.assertEqual((await second.receive_json(timeout=2))["ssid"], "fixture")
                await first.close()
                await replacement.close()
                await second.close()
                # An install no badge takes is refused: it once said ok with "sent": [] (apps-29).
                for _ in range(100):
                    if not root["sessions"]:
                        break
                    await asyncio.sleep(.02)
                code = "local ui = use 'ui'\nui.app{view = function() return ui.page{ui.title('x')} end}\n"
                res = await client.post("/api/script", params={"device": a[0]}, json={"code": code})
                self.assertEqual((res.status, (await res.json())["sent"]), (409, []))


if __name__ == "__main__":
    unittest.main()
