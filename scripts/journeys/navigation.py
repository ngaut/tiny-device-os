"""Journeys that cross screens and check state after returning."""

from .driver import case, require, Skip, TABS
from .pixels import crop

HEADER = (20, 58)
FIELD = (80, 118)
GROUP = (124, 193)


def tab(r, index):
    r.tap(TABS[index], 20, band=(55, 95))
    r.expect(TABS[index], 20, "accent", band=(55, 95))


def selected(r, n):
    r.expect(f"{n} selected", 16, band=HEADER)


def clear(r):
    r.tap("Clear", 16, "accent", band=HEADER)
    r.expect("Tap to select", 16, "dim", band=HEADER)


@case("folder-selection")
def folders(r):
    """Select in Inbox and Trash independently. Clear one, then dismiss and reopen the other."""
    r.count(0, 2)
    r.count(2)
    r.grid(0)
    r.gesture(100, 128)
    r.gesture(180, 128)
    selected(r, 2)
    tab(r, 2)
    r.expect("Tap to select", 16, "dim", band=HEADER)
    r.gesture(100, 128)
    selected(r, 1)
    tab(r, 0)
    selected(r, 2)
    clear(r)
    tab(r, 2)
    selected(r, 1)
    tab(r, 1)
    r.close(grid=True)
    r.grid(2)
    r.expect("Tap to select", 16, "dim", band=HEADER)
    tab(r, 0)
    r.expect("Tap to select", 16, "dim", band=HEADER)
    r.close()


def identity(r):
    """Compare the rendered slot and hash without recording personal app names."""
    r.tap("More", 22)
    r.tap("App info", 22)
    r.expect("App ", 18, "dim", band=(235, 276))
    mark = crop(r.frame, 60, 242, 240, 31)
    r.tap("More", 20, "accent")
    # More's back label is the private app name. Cancel the editor instead.
    r.tap("Rename", 22)
    r.tap("< Cancel", 16, "accent")
    r.expect("Remove", 22, "danger")
    return mark


@case("details-swipe")
def details_swipe(r):
    """Swipe to the next kept app and back. Compare slot and fingerprint even for similar names."""
    r.count(1, 2)
    r.details()
    first = identity(r)
    r.gesture(240, 116, 120, 116, 360)
    require(identity(r) != first, "Swipe stayed on the same app")
    r.gesture(120, 116, 240, 116, 360)
    require(identity(r) == first, "Reverse swipe returned to a different app")
    r.back_to_grid()


def edit_name(r):
    r.details()
    r.tap("More", 22)
    r.tap("Rename", 22)
    r.expect("App name", 16, band=(55, 82))
    return crop(r.frame, 70, 84, 155, 23)


def character(r, group, char):
    r.tap(group, 16, "ink", "surface", band=GROUP)
    r.tap(char, 16, "ink", "surface", band=GROUP)


@case("rename-dismiss")
def rename_dismiss(r):
    """Enter uppercase and digits, swipe out of the keyboard and reopen with the original name."""
    original = edit_name(r)
    r.tap("Clear", 16, "accent", "surface")
    r.tap("ABC", 16, "warn", "surface", band=(250, 305))
    character(r, "ABC", "B")
    r.tap("123", 16, "warn", "surface", band=(250, 305))
    character(r, "123", "2")
    r.expect("B2_", 16, "ink", "surface", band=FIELD)
    if crop(r.frame, 70, 84, 155, 23) == original:
        r.tap("Del", 16, "ink", "surface")
        r.expect("B_", 16, "ink", "surface", band=FIELD)
    r.gesture(180, 343, 180, 120, 340)
    r.leave()
    require(edit_name(r) == original, "Dismissed rename changed the field")
    r.expect("abc", 16, "ink", "surface", band=GROUP)
    r.tap("< Cancel", 16, "accent")
    r.back_to_grid()


def volume(r):
    frame = r.capture()
    if r.labels.find(frame, "Muted", 26, band=(106, 148)):
        return 0
    # A digit plus % could also match the suffix of a longer value.
    for n in range(100, 0, -1):
        if r.labels.find(frame, f"{n}%", 26, band=(106, 148)):
            return n
    raise RuntimeError("Cannot read speaker volume")


@case("volume-step", "settings")
def volume_step(r):
    """Step the sound level once, verify it in Quick controls, then restore it and check both views."""
    r.quick()
    r.tap("Speaker", 18, "accent", "surface")
    r.expect("Sound & voice", 16, "dim")
    before = volume(r)
    if not before:
        r.return_quick()
        raise Skip("Muted. Leave the remembered volume untouched.")
    delta = -10 if before > 10 else 10
    other = before + delta

    def step(amount):
        r.tap("+ 10%" if amount > 0 else "- 10%", 16, "ink", "surface", band=(160, 208))

    def quick_value(n):
        r.footer("Back")
        r.expect(f"{n}%", 16, "ink", "surface", band=(138, 165))

    try:
        step(delta)
        require(volume(r) == other, "Volume did not change by exactly ten")
        quick_value(other)
    finally:
        if r.labels.find(r.capture(), "Quick controls", 16, "dim"):
            r.tap("Speaker", 18, "accent", "surface")
        r.expect("Sound & voice", 16, "dim")
        if volume(r) == other:
            step(-delta)
        require(volume(r) == before, "Original volume was not restored")
    quick_value(before)
    r.close()


@case("panel-snap-back")
def panel_snap_back(r):
    """Release a short closing pull on each panel. Verify it settles and accepts one close tap."""

    def settled():
        r.until(lambda s: s["panel"] and s["panel_offset"] == 0, "Panel closed or remained offset")

    r.quick()
    r.gesture(262, 278, 262, 241, 340)
    settled()
    r.expect("Quick controls", 16, "dim")
    r.close()
    r.grid()
    r.gesture(180, 37, 180, 74, 340)
    settled()
    r.expect("Kept", 20, "accent", band=(55, 95))
    r.close(grid=True)


@case("tile-drag-cancel")
def tile_drag_cancel(r):
    """Cross two adjacent Inbox tiles without selecting either, then verify deliberate taps."""
    r.count(0, 2)
    r.grid(0)
    r.gesture(118, 128, 162, 128, 350)
    r.expect("Tap to select", 16, "dim", band=HEADER)
    r.gesture(180, 128)
    selected(r, 1)
    r.gesture(162, 128, 118, 128, 350)
    selected(r, 1)
    # If the drag silently swapped selections, this would select two.
    r.gesture(180, 128)
    r.expect("Tap to select", 16, "dim", band=HEADER)
    r.close()
