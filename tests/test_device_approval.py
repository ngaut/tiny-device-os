"""End-to-end registration decisions across independent Jarvis workers with offline badges."""
import asyncio
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import auth, config, gateway


class DeviceApproval(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = copy.deepcopy(config.DEFAULTS)
        self.cfg["server"].update(devices_file=folder.name + "/devices.sqlite3", log_dir=folder.name,
                                  scripts_dir=folder.name, admin_token="fixture")
        self.headers = {"Authorization": "Bearer fixture"}

    async def worker(self):
        ctx = {"cfg": self.cfg}
        client = TestClient(TestServer(gateway.make_app(ctx)))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def pair(self, client, code="123456"):
        ws = await client.ws_connect("/badge")
        await ws.send_json({"v": 1, "type": "pair", "code": code, "node": "test"})
        result = await ws.receive_json()
        self.assertEqual(result["type"], "paired")
        await ws.close()
        return result

    async def login(self, client, badge, error=None):
        ws = await client.ws_connect("/badge")
        nonce = auth.new_nonce()
        await ws.send_json({"type": "hello", "device": badge["device"], "cnonce": nonce})
        challenge = await ws.receive_json(timeout=2)
        if error:
            self.assertEqual((challenge["type"], challenge["message"]), ("error", error))
            await ws.close()
            return
        self.assertEqual(challenge["proof"], auth.server_proof(badge["key"], nonce, challenge["snonce"]))
        await ws.send_json({"type": "auth", "mac": auth.client_mac(badge["key"], challenge["snonce"], nonce)})
        self.assertEqual((await ws.receive_json())["type"], "welcome")
        return ws

    async def test_manual_approval_displays_only_valid_badge_codes(self):
        client = await self.worker()
        response = await client.post("/api/device-policy", json={"auto_approve": False}, headers=self.headers)
        self.assertEqual(response.status, 200)
        for code in (123456, "１２３４５６"):
            with self.subTest(code=code):
                async with client.ws_connect("/badge") as ws:
                    await ws.send_json({"v": 1, "type": "pair", "code": code})
                    self.assertEqual((await ws.receive_json())["type"], "error")
        badge = await self.pair(client, "012345")
        state = await (await client.get("/api/status", headers=self.headers)).json()
        self.assertEqual([(p["device"], p["code"]) for p in state["pairs"]], [(badge["device"], "012345")])

    async def test_offline_decisions_and_cross_worker_revocation(self):
        admin, badge_worker = await self.worker(), await self.worker()
        async def status():
            return await (await admin.get("/api/status", headers=self.headers)).json()
        async def change(path, body):
            response = await admin.post(path, json=body, headers=self.headers)
            self.assertEqual(response.status, 200)
        self.assertTrue((await status())["auto_approve"])
        first = await self.pair(badge_worker)
        await (await self.login(badge_worker, first)).close()
        self.assertEqual((await admin.post("/api/device-policy", json={"auto_approve": False})).status, 401)
        self.assertEqual((await admin.post("/api/device-policy", json={"auto_approve": "false"},
                                           headers=self.headers)).status, 400)
        await change("/api/device-policy", {"auto_approve": False})
        waiting = await self.pair(badge_worker)
        await self.login(badge_worker, waiting, "approval pending")
        fresh = await self.worker()
        state = await (await fresh.get("/api/status", headers=self.headers)).json()
        self.assertFalse(state["auto_approve"])
        self.assertEqual([p["device"] for p in state["pairs"]], [waiting["device"]])
        self.assertNotIn(waiting["key"], json.dumps(state))
        await change("/api/device-policy", {"auto_approve": True})
        await self.login(fresh, waiting, "approval pending")
        await change("/api/device", {"device": waiting["device"], "approve": True})
        active = await self.login(fresh, waiting)
        await change("/api/device", {"device": waiting["device"], "revoke": True})
        async with asyncio.timeout(8):
            async for _ in active:
                pass
        await self.login(badge_worker, waiting, "unknown device")
        await (await self.login(badge_worker, first)).close()

    async def test_revocation_during_handshake(self):
        admin, worker = await self.worker(), await self.worker()
        badge = await self.pair(admin)
        ws = await worker.ws_connect("/badge")
        nonce = auth.new_nonce()
        await ws.send_json({"type": "hello", "device": badge["device"], "cnonce": nonce})
        challenge = await ws.receive_json()
        result = await admin.post("/api/device", headers=self.headers, json={"device": badge["device"], "revoke": True})
        self.assertEqual(result.status, 200)
        await ws.send_json({"type": "auth", "mac": auth.client_mac(badge["key"], challenge["snonce"], nonce)})
        self.assertEqual((await ws.receive_json())["type"], "error")
        await ws.close()

    async def test_old_key_and_fingerprint_cannot_enroll(self):
        import hashlib
        device = "123456abcdef"
        identity = {"device": device, "key": "a" * 64}
        public = "04" + "1" * 128
        pin = hashlib.sha256(f"{device}:{public}".encode()).hexdigest()
        config.apply_key(self.cfg, {"JARVIS_DEVICES": json.dumps({device: {"key": identity["key"]}}),
                                    "JARVIS_BADGE_PINS": pin})
        admin = await self.worker()
        ws = await admin.ws_connect("/badge")
        await ws.send_json({"type": "hello", "device": device, "cnonce": auth.new_nonce(), "p256": public})
        self.assertEqual((await ws.receive_json())["message"], "unknown device")
        await ws.close()
        result = await admin.post("/api/device", json={"device": identity["device"], "revoke": True},
                                  headers=self.headers)
        self.assertEqual(result.status, 200)
        await self.login(await self.worker(), identity, "unknown device")

    async def test_a_badge_naming_an_unknown_id_is_refused_before_the_websocket(self):
        # (a forgotten badge retrying would otherwise hold an open connection Jarvis Cloud pays for)
        admin = await self.worker()
        async def post(path, body):
            self.assertEqual((await admin.post(path, headers=self.headers, json=body)).status, 200)
        known = await self.pair(admin)
        for device in ("abcdefabcdef", known["device"]):
            if device == known["device"]:
                await post("/api/device", {"device": device, "revoke": True})
            response = await admin.get(f"/badge?device={device}")
            self.assertEqual((response.status, await response.text()), (403, "unknown device"))
        await post("/api/device-policy", {"auto_approve": False})
        waiting = await self.pair(admin)
        ws = await admin.ws_connect(f"/badge?device={waiting['device']}")     # pending: the handshake says so
        await ws.send_json({"type": "hello", "device": waiting["device"], "cnonce": auth.new_nonce()})
        self.assertEqual((await ws.receive_json(timeout=2))["message"], "approval pending")
        await ws.close()
        await post("/api/device", {"device": waiting["device"], "approve": True})
        ws = await admin.ws_connect(f"/badge?device={waiting['device']}")     # approved: as before
        nonce = auth.new_nonce()
        await ws.send_json({"type": "hello", "device": waiting["device"], "cnonce": nonce})
        challenge = await ws.receive_json(timeout=2)
        self.assertEqual(challenge["proof"], auth.server_proof(waiting["key"], nonce, challenge["snonce"]))
        await ws.close()
        for odd in ("shared", "not-an-id"):                                   # left to the handshake
            ws = await admin.ws_connect(f"/badge?device={odd}")
            await ws.close()

    async def test_decline_and_repair_issue_a_different_registration(self):
        admin = await self.worker()
        async def post(path, body):
            self.assertEqual((await admin.post(path, headers=self.headers, json=body)).status, 200)
        await post("/api/device-policy", {"auto_approve": False})
        declined = await self.pair(admin)
        await post("/api/device", {"device": declined["device"], "revoke": True})
        await post("/api/device-policy", {"auto_approve": True})
        await self.login(admin, declined, "unknown device")
        replacement = await self.pair(admin)
        self.assertNotEqual(replacement["device"], declined["device"])
        await (await self.login(admin, replacement)).close()


class RegistryPersistence(unittest.TestCase):
    def test_stale_writer_reloads_policy_before_registering(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "registry.sqlite3"
            writer, admin = auth.DeviceStore(path, ""), auth.DeviceStore(path, "")
            execute = writer.registry.execute
            changed = False
            def race(sql, args=()):
                nonlocal changed
                if not changed and sql.startswith("UPDATE"):
                    changed = True
                    admin.set_auto_approve(False)
                return execute(sql, args)
            with patch.object(writer.registry, "execute", side_effect=race):
                device, _ = writer.add("badge", "", "123456")
            self.assertTrue(changed)
            self.assertEqual(admin.credential(device)["state"], "pending")

    def test_corrupt_registry_cannot_reset_manual_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "devices.sqlite3"
            path.write_text("{")
            store = auth.DeviceStore(path, "")
            with self.assertRaises(OSError):
                store.add("badge", "")
            self.assertEqual(path.read_text(), "{")


@unittest.skipUnless(os.getenv("JARVIS_TEST_SQLD_BIN"), "an optional local sqld binary is required")
class SharedSQLiteApproval(DeviceApproval):
    """Run the same independent gateway workers against the actual SQL-over-HTTP server."""
    async def asyncSetUp(self):
        import http.client
        import socket
        import subprocess
        from unittest.mock import patch

        await super().asyncSetUp()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        directory = Path(self.cfg["server"]["log_dir"])
        proc = subprocess.Popen([os.environ["JARVIS_TEST_SQLD_BIN"], "--db-path", str(directory / "data"),
                                 "--http-listen-addr", f"127.0.0.1:{port}"], cwd=directory,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        def stop():
            proc.terminate()
            proc.wait(timeout=10)
        self.addCleanup(stop)
        for _ in range(100):
            self.assertIsNone(proc.poll(), "sqld exited during startup")
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
            except OSError:
                await asyncio.sleep(.05)
            else:
                writer.close()
                await writer.wait_closed()
                break
        else:
            self.fail("sqld did not start")
        self.cfg["server"].update(shared_registry_required=True, registry_url=f"https://127.0.0.1:{port}",
                                  registry_token="fixture")
        # sqld's disposable loopback endpoint is HTTP. Exercise the production
        # request body, parameter binding, transaction ordering and response parser.
        plain = http.client.HTTPConnection
        def loopback(host, request_port, **kwargs):
            self.assertEqual((host, request_port), ("127.0.0.1", port))
            return plain(host, request_port, **kwargs)
        transport = patch("jarvis.registry.http.client.HTTPSConnection", side_effect=loopback)
        transport.start()
        self.addCleanup(transport.stop)
