import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.badge_studio import Access, Handler, HOST, diagnostics


class StudioRequests:
    def setUp(self):
        self.access = Access()
        self.key = "a" * 64
        self.server = SimpleNamespace(access=self.access, badge="0000")

    def request(self, path, events=None, host=HOST, origin="http://" + HOST, frame=""):
        body = json.dumps(events or [])
        wire = (
            f"POST /{path} HTTP/1.0\r\nHost: {host}\r\nOrigin: {origin}\r\n"
            f"X-Frame: {frame}\r\nX-Control: on\r\nX-Session: {self.key}\r\nContent-Length: {len(body)}\r\n\r\n{body}"
        )
        output = io.BytesIO()
        sock = SimpleNamespace(
            makefile=lambda *_: io.BytesIO(wire.encode()),
            settimeout=lambda *_: None,
            sendall=output.write,
        )
        Handler(sock, None, self.server)
        self.body = output.getvalue().split(b"\r\n\r\n", 1)[1]
        return int(output.getvalue().split()[1])


class StudioTest(StudioRequests, unittest.TestCase):
    def test_approval_is_scoped_single_use_and_expires(self):
        code = self.access.pair(self.key)
        self.assertFalse(self.access.valid(self.key))
        self.assertTrue(self.access.approve(code, False))
        self.assertFalse(self.access.approve(code, True))
        self.assertFalse(self.access.valid(code))
        self.assertFalse(self.access.control)
        self.assertTrue(self.access.valid(self.key))
        self.access.expires = 0
        self.assertFalse(self.access.valid(self.key))
        self.assertFalse(self.access.approve("unknown", True))

    @patch("scripts.badge_studio.connection")
    def test_denials_never_open_usb(self, connect):
        self.assertEqual(self.request("usb"), 403)
        self.access.approve(self.access.pair(self.key), False)
        self.assertEqual(self.request("usb", [1, 1, 1, 1, 100]), 403)
        self.assertEqual(self.request("usb", host="invalid"), 403)
        self.assertEqual(self.request("usb", origin="null"), 403)
        self.assertEqual(self.request("wifi.join"), 404)
        self.assertEqual(self.request("lock"), 200)
        self.assertEqual(self.request("usb"), 403)
        self.access.approve(self.access.pair(self.key), True)
        self.assertEqual(self.request("usb", [0, 0, 360, 2, 50]), 400)
        connect.assert_not_called()

    @patch("scripts.badge_studio.connection", side_effect=OSError)
    def test_disconnect_locks_session(self, connect):
        self.access.approve(self.access.pair(self.key), True)
        self.assertEqual(self.request("usb"), 503)
        self.assertEqual(self.request("usb"), 403)
        connect.assert_called_once()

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
