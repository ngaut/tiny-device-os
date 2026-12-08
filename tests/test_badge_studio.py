import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.badge_studio import Access, Handler, HOST, diagnostics
from scripts.studio_access import OwnerKey

TAB = "b" * 32


class StudioRequests:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.owner = OwnerKey(Path(self.tmp.name) / "studio")
        self.key = self.owner.get()
        self.access = Access(self.owner, "0000")
        self.server = SimpleNamespace(access=self.access, badge="0000", key=self.owner, sim=None)

    def request(self, path, events=None, host=HOST, origin="http://" + HOST, frame="", recording="",
                key=None, tab=TAB, control="on"):
        body = json.dumps(events or [])
        wire = (
            f"POST /{path} HTTP/1.0\r\nHost: {host}\r\nOrigin: {origin}\r\n"
            f"X-Touch-Recording: {recording}\r\nX-Tab: {tab}\r\n"
            f"X-Frame: {frame}\r\nX-Control: {control}\r\nX-Session: {self.key if key is None else key}\r\n"
            f"Content-Length: {len(body)}\r\n\r\n{body}"
        )
        output = io.BytesIO()
        sock = SimpleNamespace(
            makefile=lambda *_: io.BytesIO(wire.encode()),
            settimeout=lambda *_: None,
            sendall=output.write,
        )
        Handler(sock, None, self.server)
        head, self.body = output.getvalue().split(b"\r\n\r\n", 1)
        self.headers = dict(
            line.split(": ", 1) for line in head.decode().split("\r\n")[1:] if ": " in line
        )
        return int(output.getvalue().split()[1])


class StudioTest(StudioRequests, unittest.TestCase):
    def test_the_owner_key_opens_studio_and_nothing_else_does(self):
        self.assertEqual(self.request("session"), 200)
        self.assertEqual(json.loads(self.body)["badge"], "0000")
        self.assertEqual(self.request("session", key="a" * 64), 401)
        self.assertEqual(self.request("session", key=""), 401)
        self.assertEqual(self.request("session", host="evil.test:8766"), 403)
        self.assertEqual(self.request("session", origin="null"), 403)
        self.assertEqual(self.request("session", origin="http://localhost:8766"), 403)
        self.assertEqual(self.request("session", tab="short"), 403)

    @patch("scripts.badge_studio.connection")
    def test_denials_never_open_usb(self, connect):
        self.assertEqual(self.request("usb", key="a" * 64), 401)
        self.assertEqual(self.request("usb", host="invalid"), 403)
        self.assertEqual(self.request("usb", origin="null"), 403)
        self.assertEqual(self.request("wifi.join"), 404)
        self.assertEqual(self.request("usb", [1, 1, 1, 1, 100], control="off"), 403)
        self.assertEqual(self.request("usb", recording="start/9999999999/0"), 400)
        self.assertEqual(self.request("usb", [1, 1, 1, 1, 100], recording="read/42/0"), 403)
        self.assertEqual(self.request("usb", [0, 0, 360, 2, 50]), 400)
        self.assertEqual(self.request("usb", [[0, 120, 120], [75, 370, 185], [200, 121, 121]]), 400)
        # A gesture needs the frame this tab last saw.
        self.assertEqual(self.request("usb", [[0, 120, 120], [75, 170, 185], [200, 121, 121]]), 412)
        connect.assert_not_called()

    def test_lock_revokes_every_browser_until_a_new_link(self):
        self.assertEqual(self.request("lock"), 200)
        self.assertEqual(self.request("session"), 401)
        fresh = self.owner.get()
        self.assertNotEqual(fresh, self.key)
        self.assertEqual(self.request("session"), 401)
        self.assertEqual(self.request("session", key=fresh), 200)

    def test_a_flaky_link_never_ends_access(self):
        from scripts.badge_studio import BridgeClosed, ReaderBusy, BadgeAbsent
        for error in (BridgeClosed("busy or stopped"), ReaderBusy("reconnecting"),
                      BadgeAbsent("re-enumerating"), TimeoutError("no link yet"), OSError("unplugged"),
                      RuntimeError("Another USB debug bridge is already running")):
            with patch("scripts.badge_studio.connection", side_effect=error):
                self.assertEqual(self.request("usb"), 503, error)
            self.assertEqual(self.request("session"), 200, error)
        with patch("scripts.badge_studio.connection", side_effect=PermissionError("Wrong badge")):
            self.assertEqual(self.request("usb"), 409)
        self.assertEqual(self.request("session"), 200)

    def test_physical_pose_redaction_and_freshness(self):
        pose = dict(
            age_ms=15, pitch=90, roll=7, yaw=5, accel_g=[0, 0, 1], gyro_dps=[1, 2, 3], still=True
        )
        m = dict(sensor=pose, running=True, last_app={"pitch": 42}, override_active=True)
        s = dict(
            wifi=dict(status="connected", ssid="private", rssi=-40, nearby=["private"]),
            cloud_link=3,
            link_detail="usb:private",
            motion=m,
            apps=["private"],
        )
        result = diagnostics(s)
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result["route"], "Cloud via USB")
        self.assertEqual(result["motion"]["pitch"], 90)
        self.assertEqual(result["rssi"], -40)
        pose["age_ms"] = 251
        self.assertNotIn("pitch", diagnostics(s)["motion"])
        pose["age_ms"] = 0
        m["running"] = False
        self.assertNotIn("pitch", diagnostics(s)["motion"])
        s.update(cloud_link=1, link_detail="private")
        self.assertNotIn("private", json.dumps(diagnostics(s)))
