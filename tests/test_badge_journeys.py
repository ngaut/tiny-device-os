"""The automation must fail closed before unsafe or ambiguous input."""

from copy import deepcopy
from contextlib import nullcontext
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scripts.badge_journeys import CASES, selected, reliability
from scripts.journeys.guards import Change, fields
from scripts.journeys.simulator import Disposable
from scripts.journeys.apps import app_recipe, recipe_steps
from scripts.journeys.system import direct_cloud, health, internet
from scripts.journeys.voice import wifi_handoff
from scripts.journeys.driver import Runner, digest, unchanged, validate
from scripts.journeys.pixels import Labels, ROOT
from scripts.update_badge_ui import LIB, NAMES, compact


def state():
    return dict(
        usb_security="mutual TLS",
        badge="unit",
        firmware_elf_sha256="firmware",
        ui_hashes={n: digest(compact((LIB / (n + ".lua")).read_bytes())) for n in NAMES},
        uptime_ms=1000,
        shell_running=True,
        app_running=False,
        active_slot=0,
        apps=[],
        panel=False,
        finger_down=False,
        key_down=False,
        voice_phase=0,
        ui_update_busy=[],
        shell_input_losses=0,
        app_taps_queued=0,
        app_taps_rejected=0,
        wifi={"networks": []},
    )


class GuardTests(unittest.TestCase):
    def test_online_badge_with_unmounted_storage_fails_health(self):
        r = Mock()
        r.status.return_value = dict(state(), cloud_link=3, app_storage_mounted=False)
        with self.assertRaisesRegex(RuntimeError, "app filesystem"):
            health(r)
        r.capture.assert_not_called()

    def test_cloud_route_requires_the_configured_host_and_online_state(self):
        from scripts.journeys.driver import cloud_route
        for detail, expected in [("cloud.test","wifi"), ("usb:cloud.test","usb"),
                                 ("usb",None), ("lan.test",None), ("usb:other.test",None)]:
            s = dict(wifi={"jarvis":"cloud.test"}, cloud_link=3, link_detail=detail)
            self.assertEqual(cloud_route(s), expected)
            self.assertIsNone(cloud_route(dict(s, cloud_link=2)))

    def test_registry_matches_documented_cases(self):
        doc = (ROOT / "JOURNEYS.md").read_text()
        for name, (_, fn) in CASES.items():
            self.assertIn("| `" + name + "` |", doc)
            self.assertTrue(fn.__doc__)

    def test_unsafe_groups_require_explicit_flags_even_with_only(self):
        args = SimpleNamespace(only=None, interrupt=False)
        self.assertTrue(all(CASES[n][0] == "usb" for n in selected(args)))
        for name in (
            "mute",
            "volume-step",
            "batch-pages",
            "popup-replaced",
            "tile-offline",
            "invalid-name",
            "popup",
            "lifecycle",
            "wifi-handoff",
            "fixture",
            "owner",
            "interruption",
            "app-recipe",
            "tilt",
            "direct-cloud",
            "voice",
        ):
            args.only = [name]
            with self.assertRaises(ValueError):
                selected(args)
        args.interrupt = True
        self.assertEqual(selected(args), ["voice"])

    def test_wrong_ui_or_busy_input_fails(self):
        baseline = state()
        validate(baseline)
        for field, value in [
            ("usb_security", "plaintext"),
            ("ui_hashes", {}),
            ("voice_phase", 2),
            ("panel", True),
            ("finger_down", True),
            ("ui_update_busy", ["storage"]),
        ]:
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                validate(dict(baseline, **{field: value}))

    def test_invariants(self):
        baseline = state()
        for key in (
            "badge",
            "apps",
            "active_slot",
            "shell_input_losses",
            "app_taps_queued",
            "app_taps_rejected",
            "firmware_elf_sha256",
        ):
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                unchanged(baseline, dict(baseline, **{key: "different"}))
        with self.assertRaises(RuntimeError):
            unchanged(baseline, dict(baseline, uptime_ms=3))
        with self.assertRaises(RuntimeError):
            unchanged(baseline, dict(baseline, wifi={"networks": ["changed"]}))

    def test_confirm_never_tapped_and_forget_requires_detail(self):
        r = self.runner()
        for label in (
            "Empty",
            "Erase key",
            "To Trash",
            "Save",
            "Join",
            "Run",
            "Restore",
            "To Inbox",
        ):
            with self.assertRaises(RuntimeError):
                Runner.tap(r, label)
        r.expect.return_value = (120, 100)
        r.labels.find.return_value = None
        with self.assertRaises(RuntimeError):
            Runner.tap(r, "Forget")
        r.c.gesture.assert_not_called()

    def runner(self):
        r = Runner.__new__(Runner)
        r.name = "close"
        r.args = SimpleNamespace(settings=False)
        r.input_uncertain = False
        r.last_action = r.last_point = None
        r.before = state()
        r.queued = None
        r.steps = []
        r.frame = bytes(259200)
        r.expect = Mock(return_value=(180, 288))
        r.capture = Mock(return_value=r.frame)
        r.labels = Mock()
        r.labels.find.return_value = None
        r.c = Mock()
        r.c.status.return_value = dict(r.before, panel=True, panel_offset=0, backlight=60)
        return r

    def test_footer_repeat_requires_original_point_and_both_dialog_actions(self):
        r = self.runner()
        r.name = "inbox-multi"
        r.tap("Remove", 20, "danger", "surface")
        with self.assertRaises(RuntimeError):
            r.repeat_footer()
        visible = {"Cancel": (120, 215)}
        r.labels.find.side_effect = lambda frame, word, *args, **kw: visible.get(word)
        with self.assertRaises(RuntimeError):
            r.repeat_footer()
        visible["To Trash"] = (240, 215)
        with self.assertRaises(RuntimeError):
            r.gesture(181, 288)
        r.repeat_footer()
        with self.assertRaises(RuntimeError):
            r.repeat_footer()
        self.assertEqual(r.c.gesture.call_count, 2)

    def test_input_cannot_bypass_control_or_screen_guards(self):
        r = self.runner()
        for x, y in ((243, 221), (100, 128), (180, 81)):
            with self.assertRaises(RuntimeError):
                r.gesture(x, y)
        for word, dx in (("Close", 42), ("Close", 40), ("Remove", 1)):
            with self.assertRaises(RuntimeError):
                r.tap(word, dx=dx)
        with self.assertRaises(RuntimeError):
            r.tap("Close", ms=2000)
        with self.assertRaises(RuntimeError):
            r.app_gesture((90, 90, 90, 90, 80), (90, 90, 1, 1), bytes(2))
        r.c.status.return_value["ui_update_busy"] = ["storage"]
        with self.assertRaises(RuntimeError):
            r.tap("Close")
        r.c.gesture.assert_not_called()

    def test_swipes_need_both_the_reviewed_case_and_screen(self):
        for name, g in [
            ("details-swipe", (240, 116, 120, 116, 360)),
            ("rename-dismiss", (180, 343, 180, 120, 340)),
            ("panel-snap-back", (262, 278, 262, 241, 340)),
            ("panel-snap-back", (180, 37, 180, 74, 340)),
            ("tile-drag-cancel", (118, 128, 162, 128, 350)),
            ("batch-pages", (240, 184, 120, 184, 360)),
        ]:
            r = self.runner()
            with self.subTest(name=name):
                r.name = name
                with self.assertRaises(RuntimeError):
                    r.gesture(*g)
                r.name = "close"
                r.labels.find.return_value = (120, 120)
                with self.assertRaises(RuntimeError):
                    r.gesture(*g)
                r.c.gesture.assert_not_called()

    def test_short_kept_launch_and_commit_are_unavailable_on_usb(self):
        r = self.runner()
        r.name = "tile-offline"
        r.labels.find.return_value = (120, 120)
        with self.assertRaises(RuntimeError):
            r.gesture(100, 130)
        r.name = "volume-step"
        with self.assertRaises(RuntimeError):
            r.tap("- 10%")
        r.name = "rename-dismiss"
        for word in ("B", "2", "Save"):
            with self.assertRaises(RuntimeError):
                r.tap(word)
        r.c.gesture.assert_not_called()

    def test_wifi_review_does_not_authorize_confirm_or_arbitrary_rows(self):
        r = self.runner()
        r.name = "wifi-manage"
        r.before["wifi"]["networks"] = ["home", "away"]
        for word in ("Review 1", "Review 2", "Edit", "Forget"):
            with self.assertRaises(RuntimeError):
                r.tap(word)
        with self.assertRaises(RuntimeError):
            r.gesture(140, 140)
        r.labels.find.return_value = (180, 38)
        with self.assertRaises(RuntimeError):
            r.gesture(140, 202)
        r.c.gesture.assert_not_called()

    def test_batch_matches_exact_slots_and_folder(self):
        start = dict(
            state(), apps=[dict(slot=1, **fields(0)), dict(slot=2, **fields(1)), dict(slot=7, **fields(0))]
        )
        trash = Change("To Trash", ((1, 2), (7, 2))).expected(start)
        self.assertEqual([a["folder"] for a in trash["apps"]], [2, 1, 2])
        self.assertEqual(Change("To Inbox", ((1, 0), (7, 0))).expected(trash), start)
        for change in (
            Change("To Trash", ((1, 2), (2, 2))),
            Change("To Trash", ((7, 2), (7, 2))),
            Change("To Inbox", ((1, 0),)),
        ):
            with self.assertRaises(RuntimeError):
                change.expected(start)

    def test_ambiguous_delivery_blocks_all_later_input(self):
        r = self.runner()
        r.c.gesture.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            r.tap("Close")
        with self.assertRaisesRegex(RuntimeError, "unknown"):
            r.tap("Close")
        r.c.gesture.assert_called_once()

    def test_disposable_and_usb_are_exclusive(self):
        args = SimpleNamespace(
            only=None, isolated=True, interrupt=False, badge=None, require_cloud=False
        )
        self.assertTrue(all(CASES[n][0] == "isolated" for n in selected(args)))
        args.badge = "test"
        with self.assertRaises(ValueError):
            selected(args)
        with self.assertRaises(RuntimeError):
            Disposable.connect(None)

    def test_empty_refuses_extra_entries_and_running_app(self):
        old = dict(state(), apps=[dict(slot=1, **fields(2)), dict(slot=65, **fields(2))])
        change = Change("Empty", delete=65)
        with self.assertRaises(RuntimeError):
            change.expected(old)
        old["apps"][0]["folder"] = 1
        self.assertEqual(change.expected(old)["apps"], [old["apps"][0]])
        with self.assertRaises(RuntimeError):
            change.expected(dict(old, active_slot=65))
        with self.assertRaises(RuntimeError):
            Change("Keep", ((6, 1),)).expected(old)

    def test_repeat_counts_skipped_and_unattempted_separately(self):
        results = [dict(case="voice", result=k) for k in ("SKIP", "PASS", "FAIL")]
        s = reliability(results, ["voice", "close"], 4)
        self.assertEqual(
            s["voice"],
            dict(planned=4, attempted=2, passed=1, skipped=1, not_run=1, success_rate=0.5),
        )
        self.assertIsNone(s["close"]["success_rate"])

    def test_recipe_is_bounded_and_validated_before_first_gesture(self):
        good = dict(gesture=[80, 90, 80, 90, 120], region=[100, 100, 50, 20], result="changed")
        plan = dict(slot=5, steps=[good])
        self.assertEqual(recipe_steps(plan, 5), [good])
        with self.assertRaises(RuntimeError):
            recipe_steps(plan, 6)
        for k, v in [
            ("gesture", [180, 5, 180, 200, 100]),
            ("region", [100, 80, 201, 20]),
            ("result", "ignore"),
            ("op", "wifi.join"),
            ("sha256", "bad"),
        ]:
            bad = deepcopy(plan)
            bad["steps"].append(dict(good, **{k: v}))
            with self.assertRaises(RuntimeError):
                recipe_steps(bad, 5)

    def test_trace_recipe_checks_every_sample_before_dispatch(self):
        path = [[0,120,120],[150,200,125],[500,122,121]]
        step = dict(trace=path, region=[100,100,40,40], result="changed")
        self.assertEqual(recipe_steps(dict(slot=2, steps=[step]), 2), [step])
        bad = dict(step, trace=[path[0],[150,35,120],path[-1]])
        with self.assertRaises(ValueError):
            recipe_steps(dict(slot=2, steps=[step,bad]), 2)

    def test_recipe_needs_observed_state_change(self):
        r = Mock()
        r.before = {"active_slot": 8}
        r.metrics = {}
        r.args.recipe.stat.return_value.st_size = 120
        r.args.recipe.read_bytes.return_value = b'{"slot":8,"steps":[{"gesture":[90,90,90,90,80],"region":[101,105,16,16],"result":"changed"}]}'
        r.status.return_value = {"panel": False}
        blank = bytes(259200)
        r.capture.return_value = blank
        with self.assertRaisesRegex(RuntimeError, "expected region"):
            app_recipe(r)
        r.capture.side_effect = [blank, blank, blank, b"\xff" * 259200]
        app_recipe(r)
        r.args.recipe.read_bytes.return_value = r.args.recipe.read_bytes.return_value.replace(
            b'"changed"', b'"changed","sha256":"' + b"0" * 64 + b'"'
        )
        r.capture.side_effect = [blank, blank, blank, b"\xff" * 259200]
        with patch("scripts.journeys.apps.time.monotonic", side_effect=[0, 5]), self.assertRaisesRegex(RuntimeError, "Wrong rendered result"):
            app_recipe(r)


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.r = Mock()
        self.r.metrics = {}
        self.r.status.return_value = dict(
            cloud_link=3,
            link_detail="usb:test.invalid",
            wifi=dict(status="connected", jarvis="test.invalid", rssi=-51),
        )

    def test_internet_requires_the_expected_no_content_response(self):
        r = self.r
        r.c.request.return_value = ("json", b'{"http_status":204,"result":"ESP_OK"}')
        internet(r)
        self.assertTrue(r.metrics["https_reached"])
        r.c.request.return_value = ("json", b'{"http_status":200,"body":"portal"}')
        with self.assertRaisesRegex(RuntimeError, "Unexpected connectivity"):
            internet(r)

    def test_http_response_only_proves_reachability(self):
        r = self.r
        r.c.request.return_value = ("json", b'{"http_status":403,"body":"private"}')
        direct_cloud(r)
        self.assertTrue(r.metrics["https_reached"])
        self.assertNotIn("wifi_authenticated", r.metrics)
        self.assertNotIn("body", r.metrics)
        with self.assertRaisesRegex(RuntimeError, "Unexpected connectivity"):
            internet(r)
        r.c.request.return_value = ("json", b'{"result":"ESP_ERR_HTTP_CONNECT"}')
        with self.assertRaisesRegex(RuntimeError, "Direct HTTPS failed"):
            direct_cloud(r)
        self.assertFalse(r.metrics["https_reached"])

    @patch("scripts.journeys.voice.recover_usb")
    @patch("scripts.journeys.voice.spoken_turn")
    @patch("scripts.journeys.voice.Client")
    @patch("scripts.badge_usb.relay_paused", return_value=nullcontext())
    def test_handoff_checks_exact_authenticated_route_and_restores_even_on_failure(
        self, maintenance, client, speak, recover
    ):
        r = self.r
        r.connect.return_value = nullcontext()
        start = r.status()

        def wait(test, *args):
            self.assertFalse(test(start))
            self.assertFalse(test(dict(start, link_detail="wrong.invalid")))
            self.assertFalse(test(dict(start, link_detail="test.invalid", cloud_link=2)))
            self.assertTrue(test(dict(start, link_detail="test.invalid")))

        r.until.side_effect = wait
        wifi_handoff(r)
        speak.assert_called_once_with(r, False)
        self.assertTrue(r.metrics["wifi_authenticated"])
        r.until.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            wifi_handoff(r)
        self.assertFalse(r.metrics["wifi_authenticated"])
        self.assertFalse(r.metrics["request_completed"])
        self.assertTrue(r.metrics["usb_restored"])
        self.assertEqual(recover.call_count, 2)
        self.assertEqual(speak.call_count, 1)


class PixelTests(unittest.TestCase):
    def test_exact_label_missing_corrupted_and_ambiguous(self):
        with tempfile.TemporaryDirectory() as tmp:
            labels = Labels(tmp)
            spec = ("Empty Trash", 18, "danger", "bg")
            rows, _ = labels.pattern(*spec)
            screen = bytearray(259200)

            def put(y):
                for j, row in enumerate(rows):
                    start = (y + j) * 720 + 160
                    screen[start : start + len(row)] = row

            self.assertIsNone(labels.find(screen, *spec))
            put(256)
            self.assertIsNotNone(labels.find(screen, *spec))
            self.assertIsNone(labels.find(screen, *spec, band=(25, 90)))
            screen[256 * 720 + 166] ^= 1
            self.assertIsNone(labels.find(screen, *spec))
            put(256)
            put(120)
            with self.assertRaisesRegex(ValueError, "Ambiguous"):
                labels.find(screen, *spec)


if __name__ == "__main__":
    unittest.main()
