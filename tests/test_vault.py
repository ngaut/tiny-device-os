"""The app vault (server/jarvis/vault.py): versions kept once, gone versions kept 30 days, titles found
in English and Chinese, app_restore through a recording badge, and the Cloud store over a fake libSQL
endpoint. No network beyond loopback, no model.

    .venv/bin/python -m unittest tests.test_vault
"""
import asyncio
import http.client
import http.server
import json
import os
import socketserver
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import auth, grants, scripts, tools, vault  # noqa: E402
from jarvis import protocol as P  # noqa: E402
from jarvis.badge import Badge  # noqa: E402
from jarvis.registry import CloudSQL, CloudSQLiteRegistry, LocalSQL  # noqa: E402
from jarvis.session import Session  # noqa: E402

DAY = 86400
DEVICE = "a1b2c3d4e5f6"


def app(app_id, title, body="gfx.clear(0)\n"):
    return f"-- jarvis-app {app_id:0>32} {title}\n{body}"


class Store(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "vault.sqlite3"
        self.vault = vault.Vault(LocalSQL(self.path, "app vault"))

    def test_keeps_each_version_once(self):
        v1, v2 = app("1", "吃药提醒"), app("1", "吃药提醒", "gfx.clear(1)\n")
        self.vault.keep(DEVICE, v1, now=100.0)
        self.vault.keep(DEVICE, v1, now=200.0)
        self.vault.keep(DEVICE, v2, now=300.0)
        self.vault.keep(DEVICE, "show('no header')", now=400.0)
        versions = self.vault.versions(DEVICE)
        self.assertEqual([v["digest"] for v in versions], [scripts.sha(v2), scripts.sha(v1)])
        self.assertEqual(versions[1]["first_seen"], 100.0)
        self.assertEqual({v["title"] for v in versions}, {"吃药提醒"})
        self.assertEqual(self.vault.code(DEVICE, scripts.sha(v1)), v1)
        self.assertEqual(self.vault.versions("another-badge"), [])
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_marks_versions_gone_and_back(self):
        a, b, late = app("a", "Weather"), app("b", "Timer"), app("c", "Late")
        self.vault.keep(DEVICE, a, now=100.0)
        self.vault.keep(DEVICE, b, now=100.0)
        self.vault.keep(DEVICE, late, now=505.0)        # installed after Kept was read
        self.vault.seen(DEVICE, {scripts.sha(a): "My weather"}, asked=500.0, now=510.0)
        by = {v["digest"]: v for v in self.vault.versions(DEVICE)}
        self.assertEqual((by[scripts.sha(a)]["last_seen_on_badge"], by[scripts.sha(a)]["gone_at"]), (510.0, None))
        self.assertEqual(by[scripts.sha(a)]["title"], "My weather")          # the wearer's name for it
        self.assertEqual(by[scripts.sha(b)]["gone_at"], 510.0)
        self.assertIsNone(by[scripts.sha(late)]["gone_at"])
        self.vault.seen(DEVICE, {scripts.sha(a): "", scripts.sha(b): "Timer"}, asked=600.0, now=600.0)
        by = {v["digest"]: v for v in self.vault.versions(DEVICE)}
        self.assertIsNone(by[scripts.sha(b)]["gone_at"])
        self.assertEqual(by[scripts.sha(a)]["title"], "My weather")
        self.assertEqual(by[scripts.sha(late)]["gone_at"], 600.0)

    def test_gone_versions_stay_30_days_and_an_apps_newest_always(self):
        old, new, lone = app("1", "Pills"), app("1", "Pills", "gfx.clear(2)\n"), app("2", "Lone")
        t = 1_000_000.0
        self.vault.keep(DEVICE, old, now=t)
        self.vault.keep(DEVICE, lone, now=t)
        self.vault.keep(DEVICE, new, now=t + 10)
        self.vault.seen(DEVICE, {}, asked=t + 20, now=t + 20)                 # all gone (Trash emptied)
        self.vault.seen(DEVICE, {}, asked=t + 29 * DAY, now=t + 29 * DAY)
        self.assertEqual(len(self.vault.versions(DEVICE)), 3)
        self.vault.seen(DEVICE, {}, asked=t + 31 * DAY, now=t + 31 * DAY)
        left = {v["digest"] for v in self.vault.versions(DEVICE)}
        self.assertEqual(left, {scripts.sha(new), scripts.sha(lone)})
        self.vault.seen(DEVICE, {}, asked=t + 400 * DAY, now=t + 400 * DAY)
        self.assertEqual({v["digest"] for v in self.vault.versions(DEVICE)}, left)

    def test_restores_the_version_on_the_badge_not_a_refused_edit(self):
        good, refused = app("1", "Pills"), app("1", "Pills", "error('boom')\n")
        self.vault.keep(DEVICE, good, now=100.0)
        self.vault.seen(DEVICE, {scripts.sha(good): "Pills"}, asked=150.0, now=150.0)
        self.vault.keep(DEVICE, refused, now=200.0)                          # the badge rolled it back
        self.vault.seen(DEVICE, {scripts.sha(good): "Pills"}, asked=300.0, now=300.0)
        self.vault.seen(DEVICE, {}, asked=400.0, now=400.0)                   # then the app left
        [pills] = vault.apps_of(self.vault.versions(DEVICE))
        self.assertEqual([v["digest"] for v in vault.candidates(pills)], [scripts.sha(good)])


class Intent(unittest.TestCase):
    """Each app's asks, kept beside its versions: what badge_program's rebuild writes it again from."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.vault = vault.Vault(LocalSQL(Path(folder.name) / "vault.sqlite3", "app vault"))

    def ask(self, action, words, digest="d"):
        self.vault.add_ask(DEVICE, "1", "Pills", "static" if action != "undo" else None,
                           ["speak"] if action != "undo" else None, {"action": action, "words": words, "digest": digest})

    def test_asks_in_order_and_an_undo_takes_one_back(self):
        self.ask("create", "a medicine log")
        self.ask("edit", "make it blue")
        self.ask("edit", "add a reminder at 9")
        spec = self.vault.spec(DEVICE, "1")
        self.assertEqual([a["words"] for a in spec["asks"]], ["a medicine log", "make it blue", "add a reminder at 9"])
        self.assertEqual((spec["title"], spec["interaction"], spec["allow"]), ("Pills", "static", ["speak"]))
        self.assertIn("1. (create) a medicine log\n2. (edit) make it blue\n3. (edit) add a reminder at 9",
                      vault.as_request(spec))
        self.ask("undo", "")                                   # the reminder is taken back
        spec = self.vault.spec(DEVICE, "1")
        self.assertEqual(spec["interaction"], "static")        # an undo keeps what the app is
        self.assertNotIn("reminder", vault.as_request(spec))
        self.ask("undo", "")                                   # undo again: redo
        self.assertIn("3. (edit) add a reminder at 9", vault.as_request(self.vault.spec(DEVICE, "1")))
        self.assertIsNone(self.vault.spec(DEVICE, "another app"))
        self.assertIsNone(self.vault.spec("another-badge", "1"))

    def test_bounded_and_the_create_stays(self):
        self.ask("create", "a medicine log")
        for i in range(vault.MAX_ASKS + 10):
            self.ask("edit", f"change {i}")
        asks = self.vault.spec(DEVICE, "1")["asks"]
        self.assertEqual(len(asks), vault.MAX_ASKS)
        self.assertEqual(asks[0]["words"], "a medicine log")
        self.assertEqual(asks[-1]["words"], f"change {vault.MAX_ASKS + 9}")


class Titles(unittest.TestCase):
    def test_matches(self):
        self.assertEqual(vault.score("吃药提醒", "吃药提醒"), 4)
        self.assertEqual(vault.score("Medicine Reminder", "medicine reminder"), 4)
        self.assertEqual(vault.score("the medicine app", "Medicine Reminder"), 3)
        self.assertEqual(vault.score("吃药", "吃药提醒"), 3)
        self.assertEqual(vault.score("吃药的应用", "吃药提醒"), 3)
        self.assertGreaterEqual(vault.score("提醒吃药", "吃药提醒"), 1)
        self.assertGreaterEqual(vault.score("pill reminder", "Reminder for pills"), 1)
        for query, title in (("medicine", "Weather"), ("吃药", "天气"), ("app", "Weather"), ("", "Weather")):
            self.assertLess(vault.score(query, title), 1, (query, title))

    def test_prefers_close_matches_then_recent(self):
        versions = [
            {"digest": "1", "app": "a", "title": "Medicine reminder", "first_seen": 300.0,
             "last_seen_on_badge": None, "gone_at": 310.0, "allow": None},
            {"digest": "2", "app": "b", "title": "Medicine", "first_seen": 100.0,
             "last_seen_on_badge": None, "gone_at": 110.0, "allow": None},
            {"digest": "3", "app": "c", "title": "Medicine log", "first_seen": 200.0,
             "last_seen_on_badge": None, "gone_at": 210.0, "allow": None},
        ]
        apps = vault.apps_of(versions)
        self.assertEqual([a["title"] for a in apps], ["Medicine reminder", "Medicine log", "Medicine"])
        best = max(apps, key=lambda a: (vault.score("medicine", a["title"]), a["active"]))
        self.assertEqual(best["title"], "Medicine")
        best = max(apps, key=lambda a: (vault.score("medicine app", a["title"]), a["active"]))
        self.assertEqual(best["title"], "Medicine")
        best = max(apps, key=lambda a: (vault.score("medicine reminder", a["title"]), a["active"]))
        self.assertEqual(best["title"], "Medicine reminder")


class FakeWS:
    closed = False


class RecordingBadge(Session):
    """Answers like the badge's firmware: Kept's catalog, a Kept source, a new app (new@)."""

    def __init__(self, ctx, kept, trash=()):
        super().__init__(FakeWS(), {"node": "badge", "caps": []})
        self.ctx = ctx
        self.device = DEVICE
        self.signing_key = "k" * 64
        self.nonces = ("cnonce", "snonce")
        self.script_hash, self.script_note = "", None                # Home on screen
        self.files = {}                                                # the system shell's libraries
        self.kept = dict(kept)                                         # {code: title}
        self.trash = list(trash)
        self.sent = []

    def answer(self, **m):
        asyncio.get_running_loop().call_soon(scripts.handle, self, self.ctx, {"type": P.SCRIPT_STATUS, **m})

    async def send(self, type_, **kw):
        self.sent.append((type_, kw))
        if type_ != P.SCRIPT:
            return
        name, code = kw["name"], kw["code"]
        assert kw["sig"] == auth.script_sig(self.signing_key, "snonce", "cnonce", name, code)
        if name == "catalog":
            self.answer(name=name, ok=True, apps=[{"title": t, "revision": scripts.sha(c)} for c, t in self.kept.items()])
        elif name.startswith("source@"):
            source = next((c for c in self.kept if scripts.sha(c) == name[7:]), None)
            self.answer(name=name, ok=bool(source), **({"source": source} if source else
                                                       {"error": "Revision unavailable in Kept."}))
        elif name.startswith("new@"):
            identity = code.split("\n", 1)[0].split()[2]
            if name[4:] != self.script_hash:
                self.answer(ok=False, error=scripts.APP_CHANGED, hash=self.script_hash)
            elif any(c.split()[2] == identity for c in [*self.kept, *self.trash]):
                self.answer(ok=False, error="Could not save kept app. Check badge storage.", hash=self.script_hash)
            else:
                self.kept[code] = scripts.APP_HEADER.match(code)[2]
                self.answer(ok=True, hash=scripts.sha(code), note="generated")

    def scripts_sent(self):
        return [kw["name"].split("@")[0] for t, kw in self.sent if t == P.SCRIPT]


class Restore(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.vault = vault.Vault(LocalSQL(root / "vault.sqlite3", "app vault"))
        self.ctx = {"cfg": {"server": {"scripts_dir": str(root / "scripts"), "grants_file": str(root / "grants.json")}},
                    "vault": self.vault, "sessions": {}}
        self.pills = app("1", "吃药提醒", "local d = require('display')\n")
        self.weather = app("2", "Weather")

    def badge(self, kept, trash=()):
        sess = RecordingBadge(self.ctx, kept, trash)
        self.ctx["sessions"] = {sess.id: sess}
        return sess

    async def call(self, sess, **args):
        return await tools.execute(Badge(self.ctx, sess), "app_restore", json.dumps(args))

    async def test_connect_keeps_kept_apps_and_restores_one_emptied_from_trash(self):
        sess = self.badge({self.pills: "吃药提醒", self.weather: "Weather"})
        grants.set_program(self.ctx, self.pills, {"speak"}, "badge")
        await vault.on_connect(sess, self.ctx)
        self.assertEqual(sess.scripts_sent(), ["catalog", "source", "source"])
        self.assertEqual({v["digest"] for v in self.vault.versions(DEVICE)},
                         {scripts.sha(self.pills), scripts.sha(self.weather)})
        await vault.on_connect(sess, self.ctx)                    # known versions are not read again
        self.assertEqual(sess.scripts_sent()[3:], ["catalog"])

        del sess.kept[self.pills]                                 # Trash emptied on the badge
        self.ctx.pop("grants")                                    # a fresh worker: the vault has the grant
        Path(self.ctx["cfg"]["server"]["grants_file"]).unlink()
        listed = await self.call(sess)
        self.assertTrue(listed["ok"])
        status = {a["title"]: a for a in listed["apps"]}
        self.assertEqual(status["Weather"]["status"], "in Kept")
        self.assertEqual(status["吃药提醒"]["status"], "removed")
        self.assertEqual(status["吃药提醒"]["removed"], time.strftime("%Y-%m-%d"))

        sess.sent.clear()
        guess = await self.call(sess, title="提醒我吃药")             # (its words, not its name)
        self.assertFalse(guess["ok"])
        self.assertIn("Which app?", guess["error"])                 # (the model judges which, from the list)
        self.assertEqual([a["title"] for a in guess["apps"]], ["吃药提醒"])
        self.assertNotIn("new", sess.scripts_sent())                # (nothing installed on a guess)
        result = await self.call(sess, title="吃药", caption="正在找回吃药提醒")       # (the model's words)
        self.assertTrue(result["ok"], result)
        self.assertIn("吃药提醒", result["done"])
        self.assertEqual(result["permissions"], ["speak"])
        installs = [kw for t, kw in sess.sent if t == P.SCRIPT and kw["name"].startswith("new@")]
        self.assertEqual([(kw["name"], kw["code"]) for kw in installs], [("new@", self.pills)])
        self.assertEqual(sess.script_hash, scripts.sha(self.pills))
        self.assertIn(self.pills, sess.kept)
        captions = [kw["data"]["caption"] for t, kw in sess.sent if t == P.SHELL_MSG]
        self.assertEqual(captions, ["正在找回吃药提醒", ""])
        self.assertEqual(grants.recorded(self.ctx, self.pills), {"speak"})
        self.assertEqual(scripts.revision_source(self.ctx, sess), self.pills)
        [pills] = [v for v in self.vault.versions(DEVICE) if v["digest"] == scripts.sha(self.pills)]
        self.assertIsNone(pills["gone_at"])

        again = await self.call(sess, title="吃药提醒")
        self.assertTrue(again["ok"])
        self.assertIn("already in Kept", again["done"])

    async def test_a_badge_without_a_shell_is_not_asked_for_kept(self):
        sess = self.badge({self.pills: "吃药提醒"})
        sess.files = None
        await vault.on_connect(sess, self.ctx)
        self.assertEqual(sess.sent, [])

    async def test_no_match_lists_what_can_come_back(self):
        sess = self.badge({self.weather: "Weather"})
        await vault.on_connect(sess, self.ctx)
        result = await self.call(sess, title="medicine")
        self.assertFalse(result["ok"])
        self.assertEqual([a["title"] for a in result["apps"]], ["Weather"])
        self.assertNotIn("new", sess.scripts_sent())

    async def test_an_app_still_in_trash_is_not_duplicated(self):
        sess = self.badge({self.pills: "吃药提醒"})
        await vault.on_connect(sess, self.ctx)
        del sess.kept[self.pills]
        sess.trash.append(self.pills)
        result = await self.call(sess, title="吃药提醒")
        self.assertFalse(result["ok"])
        self.assertIn("Trash", result["error"])
        self.assertEqual(sess.scripts_sent().count("new"), 1)

    async def test_installs_are_kept(self):
        sess = self.badge({})
        scripts.remember_revision(self.ctx, self.pills)
        await asyncio.gather(*list(vault._writes))
        self.assertEqual([v["title"] for v in self.vault.versions(DEVICE)], ["吃药提醒"])
        scripts.remember_revision(self.ctx, "show('no header')")
        await asyncio.gather(*list(vault._writes))
        self.assertEqual(len(self.vault.versions(DEVICE)), 1)
        self.assertEqual(sess.sent, [])


class StoreChoice(unittest.TestCase):
    def setUp(self):
        vault._stores.clear()
        self.addCleanup(vault._stores.clear)

    def test_local_beside_the_registry_cloud_on_the_shared_database(self):
        local = vault.store({"cfg": {"server": {"devices_file": "/private/registry/devices.sqlite3"}}})
        self.assertIsInstance(local.db, LocalSQL)
        self.assertEqual(local.db.path, Path("/private/registry/vault.sqlite3"))
        cloud = vault.store({"cfg": {"server": {"devices_file": "/tmp/jarvis/devices.sqlite3", "shared_registry_required": True,
                                                "registry_url": "libsql://example.invalid", "registry_token": "fixture"}}})
        self.assertIsInstance(cloud.db, CloudSQL)
        self.assertEqual(cloud.db.host, "example.invalid")
        self.assertIsNone(vault.store({"cfg": {"server": {"shared_registry_required": True}}}))
        self.assertIsNone(vault.store({"cfg": {"server": {"scripts_dir": "/x"}}}))


class FakeLibSQL(http.server.BaseHTTPRequestHandler):
    """Turso's /v2/pipeline over an in-memory SQLite database."""
    db = None
    requests = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).requests.append((self.path, self.headers["Authorization"], body))
        values = {"null": lambda a: None, "integer": lambda a: int(a["value"]), "float": lambda a: float(a["value"]),
                  "text": lambda a: a["value"]}
        results = []
        for r in body["requests"]:
            if r["type"] == "close":
                results.append({"type": "ok", "response": {"type": "close"}})
                continue
            args = [values[a["type"]](a) for a in r["stmt"]["args"]]
            try:
                cursor = self.db.execute(r["stmt"]["sql"], args)
            except sqlite3.Error as e:
                results.append({"type": "error", "error": {"message": str(e)}})
                continue
            rows = [[{"type": "null"} if v is None else {"type": "integer", "value": str(v)} if isinstance(v, int)
                     else {"type": "float", "value": v} if isinstance(v, float) else {"type": "text", "value": v}
                     for v in row] for row in cursor.fetchall()]
            results.append({"type": "ok", "response": {"type": "execute", "result": {"cols": [], "rows": rows}}})
        self.db.commit()
        data = json.dumps({"results": results}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Cloud(unittest.TestCase):
    def setUp(self):
        FakeLibSQL.db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        self.addCleanup(FakeLibSQL.db.close)
        FakeLibSQL.requests = []
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FakeLibSQL)     # (HTTPServer looks up its name)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port = server.server_address[1]
        plain = http.client.HTTPConnection

        def loopback(host, port, **kwargs):
            self.assertEqual((host, port), ("127.0.0.1", self.port))
            return plain(host, port, **kwargs)
        self.enterContext(patch("jarvis.registry.http.client.HTTPSConnection", side_effect=loopback))
        self.url = f"https://127.0.0.1:{self.port}"

    def test_vault_on_the_shared_database(self):
        store = vault.Vault(CloudSQL(self.url, "fixture", "app vault"))
        pills, other = app("1", "吃药提醒"), app("1", "吃药提醒", "gfx.clear(3)\n")
        store.keep(DEVICE, pills, now=100.5)
        store.keep(DEVICE, pills, now=200.5)
        store.keep(DEVICE, other, now=300.5)
        store.seen(DEVICE, {scripts.sha(other): "吃药"}, asked=400.0, allow={scripts.sha(other): "speak"}, now=400.25)
        versions = store.versions(DEVICE)
        self.assertEqual([(v["digest"], v["title"], v["first_seen"], v["gone_at"], v["allow"]) for v in versions],
                         [(scripts.sha(other), "吃药", 300.5, None, "speak"),
                          (scripts.sha(pills), "吃药提醒", 100.5, 400.25, None)])
        self.assertEqual(store.code(DEVICE, scripts.sha(pills)), pills)
        self.assertIsNone(store.code(DEVICE, "0" * 64))
        store.seen(DEVICE, {}, asked=400.0 + 31 * DAY, now=400.0 + 31 * DAY)
        self.assertEqual([v["digest"] for v in store.versions(DEVICE)], [scripts.sha(other)])
        paths = {(path, token) for path, token, _ in FakeLibSQL.requests}
        self.assertEqual(paths, {("/v2/pipeline", "Bearer fixture")})
        first = FakeLibSQL.requests[0][2]["requests"]
        self.assertTrue(first[0]["stmt"]["sql"].startswith("CREATE TABLE IF NOT EXISTS jarvis_vault"))
        self.assertTrue(first[1]["stmt"]["sql"].startswith("CREATE TABLE IF NOT EXISTS jarvis_specs"))
        self.assertTrue(first[2]["stmt"]["sql"].startswith("CREATE TABLE IF NOT EXISTS jarvis_usage"))
        self.assertEqual(sum("CREATE TABLE" in r["stmt"]["sql"] for _, _, b in FakeLibSQL.requests
                             for r in b["requests"] if r["type"] == "execute"), 3)    # each table once, first
        self.assertTrue(all("?" in r["stmt"]["sql"] or not r["stmt"]["args"] for _, _, b in FakeLibSQL.requests
                            for r in b["requests"] if r["type"] == "execute"))

    def test_registry_shares_the_runner(self):
        registry = CloudSQLiteRegistry(self.url, "fixture")
        registry.change(lambda state: state["devices"].update(abc={"key": "k"}))
        self.assertEqual(registry.read()["devices"], {"abc": {"key": "k"}})
        reads = [b["requests"] for _, _, b in FakeLibSQL.requests
                 if any(r.get("stmt", {}).get("sql") == registry.select for r in b["requests"])]
        self.assertTrue(reads)
        for read in reads:
            self.assertEqual([r.get("stmt", {}).get("sql") for r in read],
                             ["BEGIN IMMEDIATE", registry.select, "COMMIT", None])

    def test_a_refused_statement_is_an_error(self):
        store = vault.Vault(CloudSQL(self.url, "fixture", "app vault"))
        with self.assertRaises(OSError):
            store.run([("SELECT * FROM missing_table", ())])


if __name__ == "__main__":
    unittest.main()
