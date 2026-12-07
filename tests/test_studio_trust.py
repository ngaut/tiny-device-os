"""Studio trust tests never open a real badge or change the Mac's registrations."""

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

from scripts.badge_studio import Owner
from scripts.studio_access import Access, TrustStore
from tests.test_badge_studio import StudioRequests

BADGE = "00:01:02:03:00:00"
TAP = [1, 1, 1, 1, 80]


class TrustedBrowser(StudioRequests, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = TrustStore(Path(self.tmp.name))
        self.restart()
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.pub = (
            self.private.public_key()
            .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
            .hex()
        )
        self.usb = self.mock("connection")
        self.client = self.mock("Client").return_value
        self.status = dict(badge=BADGE, uptime_ms=1000, usb_security="mutual TLS")
        self.client.status.return_value = self.status
        self.mock("decode_screen").return_value = b"pixels"
        self.owner = object.__new__(Owner)
        self.owner.server = self.server

    def mock(self, name):
        p = patch("scripts.badge_studio." + name)
        self.addCleanup(p.stop)
        return p.start()

    def restart(self):
        self.server.access = self.access = Access(self.store, self.server.badge)

    def approve(self, scope="trust-view"):
        self.assertEqual(self.request("pair", [self.pub]), 200)
        code = self.body.decode()
        self.assertTrue(self.owner.command([scope, code]).startswith("Authorized"))
        self.assertFalse(self.access.approve(code, True))

    def sign(self, private=None, token=None):
        self.assertEqual(self.request("challenge", [self.pub]), 200)
        message = f"badge-studio/v1:{self.body.decode()}:{token or self.key}".encode()
        sig = (private or self.private).sign(message, ec.ECDSA(hashes.SHA256()))
        return "".join(f"{n:064x}" for n in utils.decode_dss_signature(sig))

    def test_active_long_idle_restart_and_revoke(self):
        self.approve()
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(self.key, self.store.path.read_text())
        wall, mono = time.time(), time.monotonic()
        for elapsed in range(240, 3601, 240):
            with (
                patch("time.time", return_value=wall + elapsed),
                patch("time.monotonic", return_value=mono + elapsed),
            ):
                self.assertEqual(self.request("session"), 200)
                self.assertIsNone(json.loads(self.body)["seconds"])
        self.access.expires = 0
        self.assertEqual(self.request("usb"), 401)
        self.assertEqual(self.request("resume", [self.sign()]), 200)
        self.restart()
        self.key = "b" * 64
        self.assertEqual(self.request("resume", [self.sign()]), 200)
        self.assertEqual(self.request("usb", TAP), 403)
        self.assertEqual(self.request("usb"), 200)
        self.assertEqual(self.request("lock"), 200)
        self.restart()
        self.assertEqual(self.request("challenge", [self.pub]), 403)
        self.assertEqual(self.request("usb"), 403)
        self.assertFalse(self.store.path.exists())

    def test_other_profile_replay_and_revocation(self):
        self.approve()
        self.usb.reset_mock()
        old = self.key
        self.key = "b" * 64
        self.assertEqual(self.request("usb"), 403)
        self.assertEqual(self.request("challenge", ["unknown"]), 403)
        self.assertEqual(
            self.request("resume", [self.sign(ec.generate_private_key(ec.SECP256R1()))]), 403
        )
        self.assertEqual(self.request("resume", [self.sign(token=old)]), 403)
        proof = self.sign()
        self.assertEqual(self.request("resume", [proof]), 200)
        self.assertEqual(self.request("resume", [proof]), 403)
        self.key = old
        self.assertEqual(self.request("usb"), 403)
        proof = self.sign()
        self.owner.command(["lock"])
        self.assertEqual(self.request("resume", [proof]), 403)
        self.usb.assert_not_called()

    def test_disconnect_reboot_changed_badge_and_stale_gesture(self):
        self.approve("trust-control")
        self.assertEqual(self.request("usb"), 200)
        stale = self.access.frame[0]
        self.usb.side_effect = OSError
        self.assertEqual(self.request("usb"), 503)
        self.usb.side_effect = None
        self.assertEqual(self.request("usb", TAP, frame=stale), 412)
        self.status["badge"] = "FF:01:02:03:00:00"
        self.assertEqual(self.request("usb"), 409)
        self.assertEqual(self.body, b"")
        self.status["badge"] = BADGE
        self.assertEqual(self.request("usb"), 200)
        self.status["uptime_ms"] = 10
        self.assertEqual(self.request("usb", TAP, frame=self.access.frame[0]), 503)
        self.assertEqual(self.request("usb"), 200)
        self.client.gesture.assert_not_called()
        fresh = self.access.frame[0]
        self.assertEqual(self.request("usb", TAP, frame=fresh), 200)
        self.assertEqual(self.request("usb", TAP, frame=fresh), 412)
        self.client.gesture.assert_called_once_with(*TAP)

    def test_temporary_access_never_changes_trust(self):
        self.approve()
        self.key = "b" * 64
        self.approve("control")
        self.assertFalse(self.access.trusted)
        self.assertLessEqual(self.access.remaining(), 1800)
        self.assertEqual(self.request("lock"), 200)
        self.assertEqual(self.request("resume", [self.sign()]), 200)
        self.assertFalse(self.access.control)

    def test_no_enrollment_by_http_or_insecure_usb(self):
        self.assertEqual(self.request("pair", [self.pub]), 200)
        code = self.body.decode()
        self.assertEqual(self.request("approve", [code]), 403)
        self.assertFalse(self.owner.command(["trust-view", "invalid"]).startswith("Authorized"))
        self.usb.assert_not_called()
        self.status["usb_security"] = "none"
        self.assertFalse(self.owner.command(["trust-view", code]).startswith("Authorized"))
        self.assertIsNone(self.store.read())
