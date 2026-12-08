"""Studio's owner key and gesture frames. Never opens a real badge or touches ~/.badge-studio."""

import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from scripts.studio_access import OwnerKey
from tests.test_badge_studio import StudioRequests, TAB

BADGE = "00:01:02:03:00:00"
TAP = [1, 1, 1, 1, 80]
OTHER = "c" * 32


class OwnerKeyFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "studio"

    def test_key_is_private_stable_and_rotates(self):
        owner = OwnerKey(self.dir)
        self.assertIsNone(owner.current())
        key = owner.get()
        self.assertRegex(key, "^[0-9a-f]{64}$")
        self.assertEqual(stat.S_IMODE(os.stat(owner.path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.dir).st_mode), 0o700)
        self.assertEqual(OwnerKey(self.dir).get(), key)          # a Studio restart keeps the link
        self.assertNotEqual(owner.rotate(), key)
        owner.lock()
        self.assertIsNone(OwnerKey(self.dir).current())

    def test_a_running_studio_sees_a_lock_from_the_command_line(self):
        running = OwnerKey(self.dir)
        key = running.get()
        OwnerKey(self.dir).lock()                                # badge_studio --lock elsewhere
        self.assertIsNone(running.current())
        fresh = OwnerKey(self.dir).get()                         # the next Studio start
        self.assertEqual(running.current(), fresh)
        self.assertNotEqual(fresh, key)

    def test_unsafe_files_are_refused(self):
        owner = OwnerKey(self.dir)
        owner.get()
        os.chmod(owner.path, 0o644)
        with self.assertRaises(PermissionError):
            OwnerKey(self.dir).current()
        os.chmod(owner.path, 0o600)
        owner.path.write_text("not a key")
        with self.assertRaises(ValueError):
            OwnerKey(self.dir).current()
        os.chmod(self.dir, 0o755)
        with self.assertRaises(PermissionError):
            OwnerKey(self.dir)


class Gestures(StudioRequests, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.server.badge = ""
        self.access.suffix = ""
        self.mock("connection")
        self.client = self.mock("Client").return_value
        self.status = dict(badge=BADGE, uptime_ms=1000, usb_security="mutual TLS")
        self.client.status.side_effect = lambda: dict(self.status)
        self.mock("decode_screen").return_value = b"pixels"

    def mock(self, name):
        p = patch("scripts.badge_studio." + name)
        self.addCleanup(p.stop)
        return p.start()

    def frame(self, tab=TAB):
        self.assertEqual(self.request("usb", tab=tab), 200)
        return self.headers["X-Frame"]

    def test_a_gesture_acts_once_on_the_frame_its_tab_saw(self):
        frame = self.frame()
        self.assertEqual(self.request("usb", TAP, frame=frame), 200)
        self.client.gesture.assert_called_once_with(*TAP)
        self.assertEqual(self.request("usb", TAP, frame=frame), 412)    # never replayed
        self.assertEqual(self.client.gesture.call_count, 1)

    def test_two_tabs_keep_their_own_frames(self):
        mine, theirs = self.frame(), self.frame(OTHER)
        self.assertEqual(self.request("usb", TAP, frame=mine), 200)        # polling elsewhere
        self.assertEqual(self.request("usb", TAP, frame=theirs, tab=OTHER), 200)  # kept both
        self.assertEqual(self.client.gesture.call_count, 2)
        theirs = self.frame(OTHER)
        self.assertEqual(self.request("usb", TAP, frame=theirs), 412)      # not this tab's frame
        self.assertEqual(self.client.gesture.call_count, 2)

    def test_restart_or_another_badge_discards_pending_gestures(self):
        frame = self.frame()
        self.status["uptime_ms"] = 10                                      # rebooted since
        self.assertEqual(self.request("usb", TAP, frame=frame), 412)
        self.client.gesture.assert_not_called()
        frame = self.frame()
        self.status.update(badge="00:01:02:03:00:01")
        self.server.access.suffix = "0000"
        self.assertEqual(self.request("usb", TAP, frame=frame), 409)
        self.status.update(badge=BADGE, usb_security="none")
        self.assertEqual(self.request("usb"), 409)                         # never without mutual TLS
        self.client.gesture.assert_not_called()

    def test_any_enrolled_badge_without_a_suffix(self):
        self.status.update(badge="AA:BB:CC:DD:EE:FF")
        self.assertEqual(self.request("usb"), 200)


if __name__ == "__main__":
    unittest.main()
