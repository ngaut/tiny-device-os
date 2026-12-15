"""Deterministic app assertions shared by USB and disposable host journeys."""

import json
import time
from .driver import case, require, digest
from .guards import Change
from .pixels import Value, crop
from ..finger import finger_path
from .simulator import Disposable
from .apps import tilt
from .navigation import edit_name, character, tab, selected, HEADER, FIELD

# Three stops, two of them close together: the ui runtime gives a press in both their paddings to
# neither, and the app then asks which one.
PICKER = """-- Stops: a tap picks the stop under the finger; a tap between two stops asks which.
local ui = use 'ui'
local STOPS = {{'west', 32, 80, 'West'}, {'east', 56, 80, 'East'}, {'pier', 180, 120, 'Pier'}}
ui.app{
  init = {selected = nil, choosing = nil},
  view = function(s)
    if s.choosing then
      local items = {}
      for _, stop in ipairs(s.choosing) do items[#items + 1] = {stop[1], stop[4]} end
      return ui.page{ui.title 'Choose a stop', ui.choices(items, {cols = 2}),
                     ui.buttons{{'cancel', 'Cancel', bg = ui.colors.surface}}}
    end
    local board = {w = 240, h = 240}
    for _, stop in ipairs(STOPS) do
      board[#board + 1] = ui.circle{x = stop[2], y = stop[3], r = 8, fill = true, id = stop[1], pad = 24,
        color = stop[1] == s.selected and ui.colors.accent or ui.colors.ink}
    end
    board[#board + 1] = ui.label{x = 120, y = 184, text = s.selected or 'Tap a stop', size = 20, align = 'center'}
    return ui.group(board)
  end,
  update = function(s, e)
    if e.type ~= 'tap' then return end
    if s.choosing then
      if e.tap == 'cancel' then s.choosing = nil
      elseif e.tap then s.selected, s.choosing = e.tap, nil end
    elseif e.tap then s.selected = e.tap
    else                                       -- between stops: the ones within reach
      local near = {}
      for _, stop in ipairs(STOPS) do
        if (stop[2] - e.x) ^ 2 + (stop[3] - e.y) ^ 2 <= 32 * 32 then near[#near + 1] = stop end
      end
      if #near > 1 then s.choosing = near end
    end
  end,
}
"""


def tick(r):
    frame = r.capture()
    for value in range(100):
        if r.labels.find(frame, f"Tick {value}!", 16, "dim", band=(155, 190)):
            return value
    raise RuntimeError("Missing timer")


def score(r, n):
    r.expect(f"Score {n}!", 22, band=(115, 160))


def add(r, n, dx=0):
    score(r, n)
    x, y = r.expect("Add", 18, "bg", "accent", band=(200, 282))
    rect = (100, 224, 160, 36)
    taps = r.status()["app_taps_queued"]
    start = time.monotonic()
    r.app_gesture((x + dx, y, x + dx + 2, y, 82), rect, crop(r.frame, *rect))
    score(r, n + 1)
    require(r.status()["app_taps_queued"] == taps + 1, "Expected exactly one app tap")
    r.metrics.setdefault("tap_to_verified_ms", []).append(round((time.monotonic() - start) * 1000))


@case("fixture", "fixture")
def fixture(r):
    """Verify exact score, advancing timer, panel continuity and tilt with the test app running."""
    require(r.status()["app_running"], "Launch the journey fixture first")
    r.wake()
    r.expect("Journey test", 20, "dim")
    score(r, 0)
    for i, dx in enumerate((-77, 0, 77)):
        add(r, i, dx)
    for open_panel, grid in ((r.grid, True), (r.quick, False)):
        start = tick(r)
        open_panel()
        before = r.status()
        time.sleep(1.2)
        during = r.status()
        require(
            before["panel"]
            and during["panel"]
            and during["motion"]["reads"] > before["motion"]["reads"],
            "App stopped sampling while the panel was fully open",
        )
        r.close(grid=grid)
        score(r, 3)
        require(0 < (tick(r) - start) % 100 < 15, "Timer stalled underneath panel")
    for roll, word in ((-22, "Left"), (22, "Right")):
        r.c.request("motion.tilt", pitch=90, roll=roll, ms=1900)
        r.expect(word, 16, "dim", timeout=1.8)
        r.until(lambda s: not s["motion"]["override_active"], "Tilt did not expire")
    tilt(r)
    add(r, 3)
    score(r, 4)


@case("finger-picker", "isolated")
def finger_picker(r):
    """Replay imperfect landings on close stops: off-center, between two, dragged away and back, a cell edge."""
    require(isinstance(r, Disposable), "Disposable simulator required")
    r.seed()
    r.saved.write_text(PICKER)
    rect = (60, 245, 240, 40)

    def contact(points):
        r.app_trace(points, rect, crop(r.capture(), *rect))

    with r.boot():
        r.expect("Tap a stop", 20)
        contact(finger_path(240, 180, seed=5, profile="careful"))
        r.expect("pier", 20)
        contact(finger_path(175, 190, seed=11))
        r.expect("pier", 20)
        # Land between stops; the path rolls off to the right before release.
        contact([[0, 104, 140], [65, 109, 144], [230, 109, 144], [410, 106, 141]])
        r.expect("Choose a stop", 20)
        count = r.status()["app_taps_queued"]
        # Down on East, away and back: a drag, never a tap on the choice it began on.
        contact([[0, 255, 146], [180, 190, 120], [320, 185, 125], [650, 257, 147]])
        r.expect("Choose a stop", 20)
        require(r.status()["app_taps_queued"] == count, "Reversed drag was classified as a tap")
        contact(finger_path(272, 140, seed=5, profile="careful"))     # (lands at 283,151: East's corner)
        r.expect("east", 20)
        require(r.status()["app_taps_queued"] == count + 1, "Cell-edge press must select once")


def kept(r):
    return [a["slot"] for a in r.status()["apps"] if a["folder"] == 1]


def details(r, col):
    r.gesture(100 + 80 * col, 130, ms=750)
    r.expect("Remove", 22, "danger")


def remove(r, col, active):
    details(r, col)
    r.tap("Remove", 22, "danger")
    r.expect("Stop this app?" if active else "Move to Trash?", 26)
    r.commit(Change("To Trash", ((r.saved.slot, 2),), active=0), 20, "danger", "rose")
    r.expect("Moved to Trash", 25)
    r.tap("View Trash", 18, "ink", "surface")
    r.expect("Trash", 20, "accent")


@case("lifecycle", "isolated")
def lifecycle(r):
    """Batch Keep, rename, switch, interact, reload asleep, Remove, Restore and permanently delete in isolation."""
    require(isinstance(r, Disposable), "Disposable simulator required")
    r.seed()
    with r.boot():
        r.expect("Journey test", 20, "dim")
        r.commit(Change("home", active=0))
        r.details()
        r.tap("More", 22)
        r.commit(Change("Move to Inbox", ((r.saved.slot, 0),)), 22)
        r.tap("Inbox", 20, band=(55, 95))
        for n, x in enumerate((100, 180), 1):
            r.gesture(x, 128)
            r.expect(f"{n} selected", 16)
        r.commit(Change("Keep", ((1, 1), (r.saved.slot, 1))), 20, "bg", "accent")
        r.tap("Kept", 20, band=(55, 95))
        details(r, 1)
        r.tap("More", 22)
        r.tap("Rename", 22)
        r.tap("Clear", 16, "accent", "surface")
        r.tap("abc", 16, "ink", "surface", band=(122, 180))
        r.tap("b", 16, "ink", "surface", band=(128, 194))
        r.commit(Change("Save", names=((kept(r)[1], "b"),)), 16, "accent", "surface")
        r.expect("Name saved", 18, "warn")
        r.expect("b", 28)
        r.back_to_grid()
        for col, slot in ((0, 1), (1, r.saved.slot)):
            r.grid()
            details(r, col)
            r.commit(Change("Run", active=slot), 24, "bg", "accent")
            r.leave()
            if slot == 1:
                r.expect("Peer app", 20)
        fixture(r)
        r.c.command("sleep")
        r.until(lambda s: not s["backlight"], "Screen did not sleep")
        r.reload()
        require(not r.status()["backlight"], "UI installation woke the screen")
        r.wake()
        add(r, 4)
        r.grid()
        remove(r, 1, True)
        r.gesture(100, 128)
        r.commit(Change("Restore", ((r.saved.slot, 1),)), 20, "bg", "accent")
        r.tap("Kept", 20, band=(55, 95))
        details(r, 1)
        r.expect("b", 28)
        r.commit(Change("Run", active=r.saved.slot), 24, "bg", "accent")
        r.leave()
        add(r, 0)
        r.grid()
        remove(r, 1, True)
        r.tap("Empty Trash", 18, "danger", band=(258, 315))
        r.expect("Cannot restore on badge", 16, "warn")
        r.commit(Change("Empty", delete=r.saved.slot), 20, "danger", "rose")
        r.expect("Trash is empty", 25)
    with r.boot():
        require(
            r.status()["ui_hashes"]["shell"] == digest(r.revision), "UI revision lost on reboot"
        )
        require(
            [a["slot"] for a in r.status()["apps"]] == [1] and not r.saved.exists(),
            "Deleted app returned on reboot",
        )
        r.steps.append("source absent after reboot")


def question(n, title="Pick a color", multi=False):
    # The screen's words are Jarvis's (badge_ask's words), as it sends them.
    words = dict(cancel="Cancel", sent="Answer sent", failed="Send failed. Tap again", ok="OK", any="Select any")
    return json.dumps(
        {
            "widget": dict(
                kind="ask", id=str(n), question=title, options=["Blue", "Gold"], multi=multi, **words
            )
        }
    )


def answer(r, word, *style, title="Pick a color", ms=85):
    require(
        isinstance(r, Disposable) and word in ("Blue", "Gold", "OK", "Cancel"), "Unknown answer"
    )
    r.expect(title)
    r.permit = word
    try:
        r._send((ms,), r.status()["panel"], label=(word, *style))
    finally:
        r.permit = None


@case("popup-replaced", "isolated")
def popup_replaced(r):
    """Replace a question mid-press. The release must leave the new choices and the app untouched."""
    require(isinstance(r, Disposable), "Disposable simulator required")
    r.seed()
    with r.boot():
        score(r, 0)
        r.c.command("message " + question(1))
        r.expect("Pick a color")
        next_title = "Choose again"
        r.c.command("on_press " + question(2, next_title))
        answer(r, "Blue", 16, "ink", "surface", ms=150)
        r.expect(next_title)
        r.expect("Blue", 16, "ink", "surface")
        answer(r, "Gold", 16, "ink", "surface", title=next_title)
        r.expect("Answer sent", 22, "accent")
        r.c.command('message {"widget":{"kind":"clear"}}')
        score(r, 0)
        r.status()


@case("popup", "isolated")
def popup(r):
    """Answer a question over a live app. Cancel a second, lose the link and answer a fresh question."""
    require(isinstance(r, Disposable), "Disposable simulator required")
    r.seed()
    with r.boot():

        def ask(n, multi=False):
            r.c.command("message " + question(n, multi=multi))
            r.expect("Pick a color")

        def clear():
            r.c.command('message {"widget":{"kind":"clear"}}')
            score(r, 0)
            r.status()

        ask(1)
        answer(r, "Blue", 16, "ink", "surface")
        r.expect("Answer sent", 22, "accent")
        clear()
        ask(2)
        answer(r, "Cancel", 18, "ink", "surface")
        score(r, 0)
        ask(3)
        r.c.command("disconnect")
        score(r, 0)
        r.c.command("online")
        ask(4, True)
        for word in ("Blue", "Gold"):
            answer(r, word, 16, "ink", "surface")
            r.expect(word, 16, "bg", "accent")
        answer(r, "OK", 18, "accent", "surface")
        r.expect("Answer sent", 22, "accent")
        clear()


@case("update-recovery", "isolated")
def update_recovery(r):
    """Reject a busy or broken UI and prove the original app and buttons still work."""
    require(isinstance(r, Disposable), "Disposable simulator required")
    r.seed()
    current = r.tmp / ".system-ui"
    update = r.tmp / ".update"
    original = current.read_bytes()
    revision = update.read_bytes()
    with r.boot():
        r.expect("Journey test", 20, "dim")
        add(r, 0)
        r.grid()
        r.c.install(252)
        require(current.read_bytes() == original, "Busy panel allowed install")
        r.close(grid=True)
        broken = revision.replace(b"\0shell\0", b"\0shell\0error('test failed startup')\n", 1)
        for data, code in ((revision[:-1], 255), (broken, 253)):
            update.write_bytes(data)
            r.c.install(code)
            r.status()
            require(current.read_bytes() == original, "Failed install replaced UI")
            score(r, 1)
        add(r, 1)
        update.write_bytes(revision)
        # Force the native file writer to fail after the in-memory swap.
        backup = current.rename(r.tmp / ".original")
        current.mkdir()
        try:
            r.c.install(254)
            r.status()
            score(r, 2)
        finally:
            current.rmdir()
            backup.rename(current)
        r.steps.append("verified rollback after storage failure")
        r.reload()
        r.quick()
        r.close()
        add(r, 2)
        require(current.read_bytes() == revision, "Update lost")


@case("batch-pages", "isolated")
def batch_pages(r):
    """Select across two Inbox pages, cancel, remove and send only those two apps back to Inbox."""
    require(isinstance(r, Disposable), "Disposable simulator required")
    r.seed(peers=7)
    with r.boot():
        r.grid(0)
        r.expect("Tap to select  1/2", 16, "dim", band=HEADER)
        r.gesture(100, 128)
        selected(r, 1)

        def page(forward, total):
            a, b = (240, 120) if forward else (120, 240)
            r.gesture(a, 184, b, 184, 360)
            r.expect(f"{total} selected  {2 if forward else 1}/2", 16, band=HEADER)

        page(True, 1)
        r.gesture(100, 128)
        selected(r, 2)
        page(False, 2)
        page(True, 2)
        r.tap("Remove", 20, "danger", "surface")
        r.expect("Remove 2 apps?", 25)
        r.tap("Cancel", 20, "ink", "surface")
        r.expect("2 selected  2/2", 16, band=HEADER)
        r.tap("Remove", 20, "danger", "surface")
        r.expect("Remove 2 apps?", 25)
        r.commit(Change("To Trash", ((1, 2), (7, 2))), 20, "danger", "rose")
        r.expect("Moved to Trash", 25)
        r.tap("View Trash", 18, "ink", "surface")
        for i, x in enumerate((100, 180), 1):
            r.gesture(x, 128)
            selected(r, i)
        r.commit(Change("To Inbox", ((1, 0), (7, 0))), 20, "ink", "surface")
        r.expect("Trash is empty", 25)
        tab(r, 0)
        r.expect("Tap to select  1/2", 16, "dim", band=HEADER)
        r.close()
        score(r, 0)


@case("tile-offline", "isolated")
def tile_offline(r):
    """Offline, resume a tile after cancelling Remove, switch by tap and check a fresh session."""
    require(isinstance(r, Disposable), "Disposable simulator required")
    r.seed()
    with r.boot():
        r.c.command("disconnect")
        add(r, 0)
        r.grid(0)
        r.gesture(100, 128)
        r.commit(Change("Keep", ((1, 1),)), 20, "bg", "accent")
        tab(r, 1)
        details(r, 1)
        r.expect("Running", 18, "warn")
        r.tap("Remove", 22, "danger")
        r.expect("Stop this app?", 26)
        r.tap("Cancel", 20, "ink", "surface")
        r.expect("Running", 18, "warn")
        r.tap("Kept", 20, "accent", band=(45, 90))
        r.expect("Inbox", 20, band=(55, 95))

        def launch(slot):
            r.commit(Change("Run", active=slot), tile=True)
            r.leave()

        launch(r.saved.slot)
        add(r, 1)
        r.grid()
        launch(1)
        r.expect("Peer app", 20)
        r.grid()
        launch(r.saved.slot)
        add(r, 0)
        r.c.command("online")
        score(r, 1)
        r.status()


@case("invalid-name", "isolated")
def invalid_name(r):
    """Reject an empty name, correct it without reopening, and verify the running app retains state."""
    require(isinstance(r, Disposable), "Disposable simulator required")
    r.seed()
    with r.boot():
        add(r, 0)
        edit_name(r)
        r.tap("Clear", 16, "accent", "surface")
        r.commit(Change("Save"), 16, "accent", "surface")
        r.expect("Enter a name", 16, "danger")
        character(r, "abc", "b")
        r.commit(Change("Save", names=((kept(r)[0], "b"),)), 16, "accent", "surface")
        r.expect("Name saved", 18, "warn")
        r.expect("b", 28)
        r.back_to_grid()
        edit_name(r)
        r.expect("b_", 16, "ink", "surface", band=FIELD)
        r.tap("< Cancel", 16, "accent")
        r.back_to_grid()
        add(r, 1)


@case("widget-readability", "isolated")
def widget_readability(r):
    """Check rendered digits, Chinese text, line breaks, timer and list overflow with native fonts."""
    require(isinstance(r, Disposable), "Disposable simulator required")
    r.seed()
    with r.boot():
        r.commit(Change("home", active=0))

        def show(name, **fields):              # a screen as Jarvis sends it (scripts/screens.py's rows)
            r.c.command(
                "message "
                + json.dumps({"widget": dict(kind="screen", id=name, **fields)}, ensure_ascii=False)
            )

        # A screen the shell cannot lay out closes by itself, and the next one shows.
        show("broken", rows=[{"k": "chart", "values": "not numbers"}])
        show("card", title="Today", rows=[{"k": "text", "text": "Listen first\n再试一次", "lines": 3}])
        r.expect("Today", 20, "accent")
        r.expect("Listen first", 18)
        r.expect("再试一次", 18)
        show("counter", title="Total", rows=[{"k": "big", "text": "1234567890"}])
        r.expect("Total", 20, "accent")
        r.expect(Value("1234567890"), tuple(range(56, 15, -1)), "accent")   # (a value: tabular digits)
        show("progress", title="Reading", rows=[{"k": "big", "text": "19 / 30"}, {"k": "bar", "fraction": 19 / 30}])
        r.expect(Value("19 / 30"), tuple(range(56, 15, -1)), "accent")
        show("countdown", title="Break", rows=[{"k": "countdown"}], seconds=3665, total=4200)
        r.expect("Break", 20, "accent")
        require(
            any(
                r.labels.find(r.frame, Value(word), size)
                for word in ("1:01:05", "1:01:04", "1:01:03")
                for size in range(48, 15, -1)
            ),
            "Missing full timer value",
        )
        show("list", title="Plan", rows=[{"k": "list", "items": [f"Item {i}" for i in range(1, 8)]},
                                         {"k": "note", "text": "and one more", "lines": 2}])
        r.expect("• Item 7", 18)
        r.expect("and one more", 16, "dim")
        r.status()


@case("fixture-preview", "fixture")
def fixture_preview(r):
    """Match both known swatch colors in the active app and in its reopened Kept tile."""
    r.wake()
    s = r.status()
    kept = [app["slot"] for app in s["apps"] if app["folder"] == 1]
    require(s["active_slot"] in kept, "Launch the Kept preview swatch fixture first")
    pos = kept.index(s["active_slot"]) % 6
    colors = (bytes.fromhex("07e0"), bytes.fromhex("001f"))

    def swatch(points):
        frame = r.capture()
        return tuple(crop(frame, x, y, 1, 1) for x, y in points) == colors

    end = time.monotonic() + 2
    while not swatch([(120, 180), (240, 180)]):
        require(time.monotonic() < end, "Running screen does not match the preview fixture")
        time.sleep(0.08)
    x, y = 71 + pos % 3 * 80, 100 + pos // 3 * 83
    for _ in range(2):
        r.grid()
        end = time.monotonic() + 3
        while not swatch([(x + 13, y + 21), (x + 44, y + 21)]):
            require(time.monotonic() < end, "Expected green and blue inside the active tile")
            time.sleep(0.08)
        r.close(grid=True)
