"""The full-board xiangqi app on the native simulator: touch snaps to the nearest legal choice.

Run after firmware/ear-voice/tests/host/build.sh. No hardware or external services. Contacts are raw
pointer phases (1 down, 2 move, 0 up), so each check sees the preview while the finger is still down.
Board points are at x = 72 + 27*(file-1), y = 80 + 23*(rank_from_top-1) in screen pixels.
"""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest

from scripts.journeys.simulator import Disposable
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis.zones import ZONES as Z  # noqa: E402 (the screen contract, display.lua)

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "tests/fixtures/xiangqi_full.lua"  # the full-board app, as installed on the badge


def point(file, rank_from_top):
    return 72 + 27 * (file - 1), 80 + 23 * (rank_from_top - 1)


class XiangqiTouch(unittest.TestCase):
    def test_snapping_preview_correction_cancel_move_and_undo(self):
        with TemporaryDirectory() as tmp:
            r = Disposable(SimpleNamespace(screens=False, settings=False), Path(tmp), tmp)
            r.seed()
            r.saved.write_text(APP.read_text())

            def down(x, y):
                r.c.command(f"pointer 1 {x} {y}")

            def drag(x, y):
                r.c.command(f"pointer 2 {x} {y}")

            def up(x, y):
                r.c.command(f"pointer 0 {x} {y}")

            with r.boot():
                r.expect("Red to play", 20)
                r.expect("Touch a piece, lift to pick", 16, "dim")

                # Off-centre landing, 9 px right and 8 px below the C4 pawn: it is previewed while held.
                px, py = point(3, 7)
                down(px + 9, py + 8)
                r.expect("Pawn C4", 20, "accent")
                time.sleep(0.7)                                     # a slow, deliberate release
                up(px + 9, py + 8)
                r.expect("Pawn C4", 20)                              # selected (ink, not preview)
                r.expect("Touch a dot, lift to move", 16, "dim")

                # Its destination is one rank up. Land between the dot and the pawn: the dot is the
                # only destination, and the pawn itself previews "put down"; the nearer one wins.
                dx, dy = point(3, 6)
                down(dx + 6, dy + 4)
                r.expect("Pawn C4 to C5", 20, "accent")
                up(dx + 6, dy + 4)
                r.expect("Black is thinking", 20, "dim", timeout=2)
                r.expect("Red to play", 20)
                r.expect("Undo", 16, "ink", "surface")

                # Correction across a boundary: land nearest the B3 cannon, slide to the A4 pawn.
                cx, cy = point(2, 8)
                down(cx, cy - 3)
                r.expect("Cannon B3", 20, "accent")
                ax, ay = point(1, 7)
                drag(ax + 4, ay + 3)
                r.expect("Pawn A4", 20, "accent")
                # ...then off the board to cancel: nothing is previewed, and lifting picks nothing.
                drag(30, ay)
                r.expect("Red to play", 20)
                up(30, ay)
                r.expect("Touch a piece, lift to pick", 16, "dim")

                # Undo takes back the move and the reply: the pawn is on C4 again.
                down(29, 180)
                up(29, 180)
                r.expect("Red to play", 20)
                down(px, py)
                r.expect("Pawn C4", 20, "accent")
                up(px, py)
                r.expect("Pawn C4", 20)

    def test_game_survives_a_reboot_as_a_kept_app(self):
        # As a Kept app the position is in its store; the C4 pawn's advance is still there after a reboot.
        from scripts.update_badge_ui import package
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".system-ui").write_bytes(package())
            r = Disposable(SimpleNamespace(screens=False, settings=False), root, tmp)
            code = "-- jarvis-app " + "c" * 32 + " Xiangqi\n" + APP.read_text()
            px, py = point(3, 7)
            dx, dy = point(3, 6)
            with r.boot():
                (root / ".candidate").write_text(code)
                r.c.send("candidate new@")
                self.assertEqual(r.c.stream.readline(), b"ok\n")
                r.expect("Red to play", 20)
                r.c.command(f"pointer 1 {px} {py}")
                r.c.command(f"pointer 0 {px} {py}")
                r.expect("Pawn C4", 20)
                r.c.command(f"pointer 1 {dx} {dy}")
                r.c.command(f"pointer 0 {dx} {dy}")
                r.expect("Black is thinking", 20, "dim", timeout=2)
                r.expect("Red to play", 20)
                for _ in range(60):
                    if (root / ".state-01").exists() and b"undo" in (root / ".state-01").read_bytes():
                        break
                    time.sleep(.05)
            with r.boot():
                r.expect("Red to play", 20)
                r.expect("Undo", 16, "ink", "surface")
                r.c.command(f"pointer 1 {dx} {dy}")
                r.expect("Pawn C5", 20, "accent")
                r.c.command(f"pointer 0 {dx} {dy}")


SNAP_APP = """local d=use 'display'
local picked='none'
local items={{id='go',x=120,y=180,w=20,h=20,label='Go here'},
             {id='no',x=160,y=180,w=20,h=20,reason='Blocked piece'}}
local s
s=d.picker{live=true,canvas=360,area={60,120,240,120},points=items,snap=34,core=10,label=false,empty='Nothing here',
  paint=function(full,item,message)
    gfx.canvas(360) gfx.clear(d.bg)
    local t,c=picked,d.ink
    if message then t,c=message,d.warn elseif item then t,c=item.label,d.accent end
    d.label(180,30,t,c,20,196)
  end,
  select=function(id) picked='Picked '..id end}
s.draw()
on('finger',s.finger)
"""


class SnapReason(unittest.TestCase):
    def test_reason_only_under_the_finger_and_eligible_wins_nearby(self):
        with TemporaryDirectory() as tmp:
            r = Disposable(SimpleNamespace(screens=False, settings=False), Path(tmp), tmp)
            r.seed()
            r.saved.write_text(SNAP_APP)
            with r.boot():
                r.expect("none", 20)
                # 14 px from the blocked item, 26 px from the eligible one: outside core, so it snaps.
                r.c.command("pointer 1 146 180")
                r.expect("Go here", 20, "accent")
                r.c.command("pointer 0 146 180")
                r.expect("Picked go", 20)
                # Within core of the blocked item: its reason shows, and lifting picks nothing.
                r.c.command("pointer 1 163 183")
                r.expect("Blocked piece", 20, "warn")
                r.c.command("pointer 0 163 183")
                r.expect("Blocked piece", 20, "warn")
                # 20 px from the blocked item (beyond core) and 60 px from the eligible one: the empty
                # message, not the neighbour's reason.
                r.c.command("pointer 1 180 180")
                r.expect("Nothing here", 20, "warn")
                r.c.command("pointer 0 180 180")
                r.expect("Nothing here", 20, "warn")
                # Off the area entirely: no message at all.
                r.c.command("pointer 1 180 270")
                r.expect("Picked go", 20)
                r.c.command("pointer 0 180 270")


# The recorded position: Black's cannon on H1 checks the General through the G1 Elephant.
CHECK = ("setup();board[10][6]=nil;board[10][8]='c';board[3][8]=nil;"
         "board[8][2]=nil;board[8][5]='C';ready();screen.draw()")


class PieceOwnsTouch(unittest.TestCase):
    def boot(self, tmp, app):
        r = Disposable(SimpleNamespace(screens=False, settings=False), Path(tmp), tmp)
        r.seed()
        r.saved.write_text(app)
        return r

    def test_touch_aimed_at_a_piece_never_commits_a_neighbouring_move(self):
        # Seen on the badge: with the H3 Cannon selected, a touch 12-14 px above the H1 Horse
        # was nearer the Cannon's H2 dot, so lifting retreated the Cannon and lost the Horse.
        with TemporaryDirectory() as tmp:
            r = self.boot(tmp, APP.read_text())
            with r.boot():
                r.expect("Red to play", 20)
                cx, cy = point(8, 8)
                hx, hy = point(8, 10)
                for above in (12, 14):
                    r.c.command(f"pointer 1 {cx} {cy}")
                    r.c.command(f"pointer 0 {cx} {cy}")
                    r.expect("Cannon H3", 20)
                    r.c.command(f"pointer 1 {hx} {hy - above}")
                    r.expect("Horse H1", 20, "accent")
                    r.c.command(f"pointer 0 {hx} {hy - above}")
                    r.expect("Horse H1", 20)
                    r.expect("Touch a dot, lift to move", 16, "dim")
                # Put the Horse down: nothing has moved, so there is still nothing to undo.
                r.c.command(f"pointer 1 {hx} {hy}")
                r.c.command(f"pointer 0 {hx} {hy}")
                r.expect("Red to play", 20)
                # A Black piece explains itself instead of snapping to a nearby choice.
                bx, by = point(2, 1)
                r.c.command(f"pointer 1 {bx + 5} {by + 6}")
                r.expect("Black's Horse", 20, "warn")
                r.c.command(f"pointer 0 {bx + 5} {by + 6}")
                r.expect("Black's Horse", 20, "warn")
                r.expect("Touch a piece, lift to pick", 16, "dim")

    def test_in_check_every_touched_piece_answers(self):
        with TemporaryDirectory() as tmp:
            r = self.boot(tmp, APP.read_text().replace("setup();resume();ready();screen.draw()", CHECK))
            with r.boot():
                r.expect("Check! Red to play", 20)
                # On the pawn, 12 px off centre: it owns the touch and says why it cannot move.
                ex, ey = point(5, 7)
                r.c.command(f"pointer 1 {ex + 8} {ey + 9}")
                r.expect("General in check", 20, "warn")
                r.c.command(f"pointer 0 {ex + 8} {ey + 9}")
                r.expect("General in check", 20, "warn")
                # 20 px off a pawn, on the empty I5 point with no legal choice within reach: still an
                # answer, not silence, and it is about the check rather than the pawn.
                ix, iy = point(9, 7)
                r.c.command(f"pointer 1 {ix} {iy - 20}")
                r.expect("General in check", 20, "warn")
                r.c.command(f"pointer 0 {ix} {iy - 20}")
                r.expect("General in check", 20, "warn")
                # The General in danger is ringed in red on the board.
                frame = r.capture()
                gx, gy = point(5, 10)
                self.assertGreaterEqual(ring_pixels(frame, gx, gy, 14, rgb565(0xE0201A)), 12)
                # The Chariot can take the checking Cannon.
                rx, ry = point(9, 10)
                r.c.command(f"pointer 1 {rx - 4} {ry - 5}")
                r.expect("Chariot I1", 20, "accent")
                r.c.command(f"pointer 0 {rx - 4} {ry - 5}")
                r.expect("Chariot I1", 20)


def rgb565(rgb):
    return ((rgb >> 19) << 11) | (((rgb >> 10) & 0x3F) << 5) | ((rgb >> 3) & 0x1F)


ACCENT = rgb565(0x68E3CE)
WARN = rgb565(0xFFCC71)


def ring_pixels(frame, cx, cy, radius, color):
    """How many of 16 points on a circle (within 1 px) have this colour."""
    import math
    seen = 0
    for k in range(16):
        a = k * math.pi / 8
        hit = False
        for dr in (-1, 0, 1):
            x = round(cx + (radius + dr) * math.cos(a))
            y = round(cy + (radius + dr) * math.sin(a))
            i = 2 * (y * 360 + x)
            hit = hit or int.from_bytes(frame[i:i + 2], "big") == color
        seen += hit
    return seen


class EdgeRowsAndStrips(unittest.TestCase):
    """Seen on the badge: aiming at the bottom row, 25 of 30 contacts landed 27-60 px below it, in the
    shell's swipe-up strip (screen y >= 300), and were dropped without a word."""

    def boot(self, tmp, app):
        r = Disposable(SimpleNamespace(screens=False, settings=False), Path(tmp), tmp)
        r.seed()
        r.saved.write_text(app)
        return r

    def test_recorded_low_contacts_take_the_checking_cannon(self):
        with TemporaryDirectory() as tmp:
            r = self.boot(tmp, APP.read_text().replace("setup();resume();ready();screen.draw()", CHECK))
            with r.boot():
                r.expect("Check! Red to play", 20)
                rx, ry = point(9, 10)
                r.c.command(f"pointer 1 {rx} {ry}")
                r.c.command(f"pointer 0 {rx} {ry}")
                r.expect("Chariot I1", 20)
                hx, hy = point(8, 10)
                # Contacts from the recording, all in the strip below the H1 Cannon: each previews the
                # capture with a clear ring on the Cannon and a magnified Cannon above the finger.
                for x, y in ((266, 347), (255, 331), (261, 314)):
                    r.c.command(f"pointer 1 {x} {y}")
                    r.expect("Take the Cannon", 20, "accent")
                    frame = r.capture()
                    self.assertGreaterEqual(ring_pixels(frame, hx, hy, 18, ACCENT), 12)
                    self.assertGreaterEqual(ring_pixels(frame, hx, hy - 54, 26, ACCENT), 12)
                    # Sliding off the side of the board still cancels.
                    r.c.command("pointer 2 20 250")
                    r.expect("Chariot I1", 20, "ink")
                    r.c.command("pointer 0 20 250")
                    r.expect("Touch a dot, lift to move", 16, "dim")
                r.c.command("pointer 1 261 326")
                r.c.command("pointer 0 261 326")
                r.expect("Black is thinking", 20, "dim", timeout=2)

    def test_a_pull_from_the_strip_still_opens_kept_and_cancels_the_press(self):
        with TemporaryDirectory() as tmp:
            r = self.boot(tmp, APP.read_text())
            with r.boot():
                r.expect("Red to play", 20)
                # The finger lands below the General: the app previews it...
                r.c.command("pointer 1 180 340")
                r.expect("General E1", 20, "accent")
                # ...until the press becomes a pull. A short, slow one settles back (the finger rests
                # before it lifts: no flick), and nothing is picked.
                r.c.command("pointer 2 180 310")
                time.sleep(0.25)
                r.c.command("pointer 0 180 310")
                r.expect("Red to play", 20)
                r.expect("Touch a piece, lift to pick", 16, "dim")
                # A full pull opens Kept as before.
                r.c.command("pointer 1 180 345")
                r.c.command("pointer 2 180 320")
                r.c.command("pointer 2 180 250")
                r.c.command("pointer 2 180 200")
                r.c.command("pointer 0 180 200")
                r.expect("Kept", 20, "accent", band=(55, 95))

    def test_an_empty_point_is_never_blamed_on_a_neighbouring_piece(self):
        with TemporaryDirectory() as tmp:
            r = self.boot(tmp, APP.read_text())
            with r.boot():
                r.expect("Red to play", 20)
                # Seen in review: a touch on the empty E6 river point said "Black's Pawn" (28 px away).
                ex, ey = point(5, 5)
                r.c.command(f"pointer 1 {ex} {ey + 5}")
                r.c.command(f"pointer 0 {ex} {ey + 5}")
                time.sleep(0.4)
                r.expect("Red to play", 20)
                # With a piece selected, an unreachable empty point says so.
                ax, ay = point(1, 10)
                r.c.command(f"pointer 1 {ax} {ay}")
                r.c.command(f"pointer 0 {ax} {ay}")
                r.expect("Chariot A1", 20)
                r.c.command(f"pointer 1 {ex} {ey + 5}")
                r.expect("Not a legal move", 20, "warn")
                r.c.command(f"pointer 0 {ex} {ey + 5}")
                r.expect("Not a legal move", 20, "warn")
                r.expect("Touch a dot, lift to move", 16, "dim")

    def test_touch_above_the_top_row_reaches_it(self):
        with TemporaryDirectory() as tmp:
            r = self.boot(tmp, APP.read_text())
            with r.boot():
                r.expect("Red to play", 20)
                # 28 px above Black's A10 Chariot, in the shell's top strip: it answers, not silence.
                ax, ay = point(1, 1)
                r.c.command(f"pointer 1 {ax} {ay - 28}")
                r.expect("Black's Chariot", 20, "warn")
                r.c.command(f"pointer 0 {ax} {ay - 28}")
                r.expect("Black's Chariot", 20, "warn")
                # Beyond edge.top (30 px past the board, 44 px above the row) nothing is chosen.
                r.c.command(f"pointer 1 {ax + 2} {ay - 50}")
                r.c.command(f"pointer 0 {ax + 2} {ay - 50}")
                r.expect("Red to play", 20)

    def test_the_picker_places_the_magnified_preview(self):
        """The app draws the held item (preview=); the picker places it. On the top rows there is no
        room above, so it may not rise past the board's top edge (the title is there), and it must
        stay clear of the fingertip and inside the safe circle. Lower rows keep it straight above."""
        with TemporaryDirectory() as tmp:
            r = self.boot(tmp, APP.read_text())
            with r.boot():
                r.expect("Red to play", 20)
                board_top = 66
                for (file, rank), what in (((1, 1), "Black's Chariot"), ((9, 1), "Black's Chariot"),
                                           ((2, 3), "Black's Cannon"), ((5, 4), "Black's Pawn")):
                    px, py = point(file, rank)
                    r.c.command(f"pointer 1 {px} {py}")
                    r.expect(what, 20, "warn")
                    time.sleep(0.3)                     # the same reason may already be showing
                    frame = r.capture()
                    found = [(x, y) for y in range(max(0, py - 70), min(360, py + 70))
                             for x in range(max(0, px - 70), min(360, px + 70))
                             if (x - px) ** 2 + (y - py) ** 2 >= 50 ** 2
                             and ring_pixels(frame, x, y, 26, WARN) >= 14]
                    self.assertTrue(found, f"no magnified preview near {what} at {px},{py}")
                    cx = sum(x for x, _ in found) / len(found)
                    cy = sum(y for _, y in found) / len(found)
                    self.assertGreaterEqual(cy - 27, board_top - 1, f"{what}: above the board's top edge")
                    self.assertGreaterEqual((cx - px) ** 2 + (cy - py) ** 2, 53 ** 2, f"{what}: under the finger")
                    self.assertLessEqual((cx - 180) ** 2 + (cy - 180) ** 2, (Z["safe"] - 27 + 1) ** 2, what)
                    if rank >= 4:
                        self.assertEqual((round(cx), round(cy)), (px, py - 54), f"{what}: straight above")
                    r.c.command(f"pointer 0 {px} {py}")
                    r.expect(what, 20, "warn")      # the reason stays after lift


# Shows each finger event as the app hears it, on a 240 square or the whole 360 screen.
FINGER_APP = """local d=use 'display'
CANVAS
local seen='none'
local function draw() gfx.clear(d.bg) d.label(X,Y,seen,d.ink,20,200) gfx.present() end
on('finger',function(s,x,y) seen=s..' '..x..' '..y draw() end)
draw()
"""


class StripRouting(unittest.TestCase):
    """The shell's contract: strip presses reach only full-screen touch apps, and a pull cancels them."""

    def boot(self, tmp, canvas):
        r = Disposable(SimpleNamespace(screens=False, settings=False), Path(tmp), tmp)
        r.seed()
        app = FINGER_APP.replace("CANVAS", "gfx.canvas(360)" if canvas == 360 else "")
        app = app.replace("X,Y", "180,170" if canvas == 360 else "120,110")
        r.saved.write_text(app)
        return r

    def test_square_app_hears_presses_outside_its_square(self):
        # It paints the whole screen: a press above or below its square is its own, in its own
        # coordinates (eyes that follow a finger look down when it touches the bottom).
        with TemporaryDirectory() as tmp:
            r = self.boot(tmp, 240)
            with r.boot():
                r.expect("none", 20)
                for y in (20, 340):
                    r.c.command(f"pointer 1 180 {y}")
                    r.expect(f"down 120 {y - 60}", 20)
                    r.c.command(f"pointer 0 180 {y}")
                    r.expect(f"up 120 {y - 60}", 20)
                self.assertFalse(r.c.status()["panel"])
                r.c.command("pointer 1 180 200")
                r.expect("down 120 140", 20)
                r.c.command("pointer 0 180 200")
                r.expect("up 120 140", 20)

    def test_full_screen_app_hears_strip_presses_until_they_become_pulls(self):
        with TemporaryDirectory() as tmp:
            r = self.boot(tmp, 360)
            with r.boot():
                r.expect("none", 20)
                # A stationary press in either strip is the app's, release included.
                for y in (20, 340):
                    r.c.command(f"pointer 1 200 {y}")
                    r.expect(f"down 200 {y}", 20)
                    r.c.command(f"pointer 0 200 {y}")
                    r.expect(f"up 200 {y}", 20)
                self.assertFalse(r.c.status()["panel"])
                # Once a press becomes a pull the app's press is cancelled. A short pull settles
                # back, so the app shows it heard the cancel and never a release.
                for y0, y1 in ((15, 45), (345, 315)):
                    r.c.command(f"pointer 1 180 {y0}")
                    r.expect(f"down 180 {y0}", 20)
                    r.c.command(f"pointer 2 180 {y1}")
                    r.c.command(f"pointer 0 180 {y1}")
                    r.expect(f"cancel 180 {y0}", 20)
                    time.sleep(0.4)
                    r.expect(f"cancel 180 {y0}", 20)
                    self.assertFalse(r.c.status()["panel"])
                # A full pull from the top still opens quick settings.
                r.c.command("pointer 1 180 15")
                for y in (40, 120, 220):
                    r.c.command(f"pointer 2 180 {y}")
                r.c.command("pointer 0 180 220")
                time.sleep(0.4)
                self.assertTrue(r.c.status()["panel"])


FILL_APP = """local d=use 'display'
CANVAS
gfx.clear(0x205020) d.label(180,170,'filled',d.ink,20,200) gfx.present()
"""


class StatusOverApps(unittest.TestCase):
    """Lasting shell status never covers a running app. Seen on the badge: while reconnecting, the
    breathing ring covered a full-screen board's edge rows; it also covers a square app's corners.
    A timer line sat on the board's top row."""

    GREEN = rgb565(0x205020)
    # The rim band the ring would cover, a square app's corners, and the old timer line (y 80).
    _s, _q, _r = Z["size"], Z["square"], Z["ring"]
    PROBES = [(_s // 2, _s - _r // 2), (_r // 2, _s // 2), (_s - _r // 2, _s // 2), (_q + 5, _q + 5),
              (_s - _q - 5, _s - _q - 5), (_q + 5, _s - _q - 5), (180, 80), (120, 80)]
    PILL = (Z["pill_y"] - 3, Z["status"])                    # the status band
    ABOVE_SQUARE = (Z["status"] - 4, Z["square"] - 4)          # between the band and a square app

    @staticmethod
    def pixel(frame, x, y):
        i = 2 * (y * 360 + x)
        return int.from_bytes(frame[i:i + 2], "big")

    def run_app(self, canvas, steps):
        with TemporaryDirectory() as tmp:
            r = Disposable(SimpleNamespace(screens=False, settings=False), Path(tmp), tmp)
            r.seed()
            r.saved.write_text(FILL_APP.replace("CANVAS", "gfx.canvas(360)" if canvas == 360 else ""))
            with r.boot():
                time.sleep(1)
                steps(r)

    def covered(self, r, seconds=2.5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            frame = r.capture()
            bad = [p for p in self.PROBES if self.pixel(frame, *p) != self.GREEN]
            if bad:
                return bad
            time.sleep(0.3)
        return []

    def test_offline_shows_the_pill_and_never_the_ring_over_either_app(self):
        for canvas in (360, 240):
            with self.subTest(canvas=canvas):
                def steps(r):
                    r.c.command("disconnect")
                    self.assertEqual(self.covered(r), [])
                    r.expect("Connecting", 14, "bg", "warn", band=self.PILL)
                self.run_app(canvas, steps)

    def test_wifi_off_says_so_instead_of_connecting(self):
        def steps(r):
            r.c.command("nowifi")
            r.expect("No Wi-Fi", 14, "bg", "warn", band=self.PILL)
            self.assertEqual(self.covered(r, 1.5), [])
        self.run_app(360, steps)

    def test_timer_line_stays_off_the_app(self):
        timer = json.dumps({"widget": {"kind": "countdown", "id": "t", "title": "Tea", "seconds": 240,
                                       "total": 240}})
        # A full-screen app: the timer is the status pill. A square app: a backed line above the square.
        for canvas, look in ((360, (14, "bg", "accent", self.PILL)), (240, (16, "accent", "bg", self.ABOVE_SQUARE))):
            with self.subTest(canvas=canvas):
                def steps(r):
                    r.c.command("message " + timer)
                    size, fg, bg, band = look
                    r.expect("Tea", size, fg, bg, band=band)
                    self.assertEqual(self.covered(r, 1.5), [])
                self.run_app(canvas, steps)


if __name__ == "__main__":
    unittest.main()
