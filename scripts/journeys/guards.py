"""One policy for system, app and simulator input."""

from dataclasses import dataclass
from .pixels import crop

QUICK = ("Quick controls", 16, "dim")
TABS = ("Inbox", "Kept", "Trash")
FOOTER_DIALOGS = {
    ("inbox-multi", "Remove"): ("To Trash", 20, "ink"),
    ("trash-cancel", "Empty Trash"): ("Empty", 20, "ink"),
    ("saved-wifi", "Forget"): ("Forget", 18, "accent"),
    ("wifi-manage", "Review 1"): ("Forget", 18, "accent"),
}


def require(value, why):
    if not value:
        raise RuntimeError(why)


# Only these label actions are safe in a normal journey. The same words on
# confirmation pages may have different meanings (e.g. Forget).
READ_ACTIONS = frozenset(
    (
        "Back",
        "Cancel",
        "Close",
        "Resume",
        "Settings",
        "Wi-Fi & Jarvis",
        "Jarvis",
        "Controls & Help",
        "Speaker",
        "Sound & voice",
        "Advanced",
        "Reset pairing",
        "Wi-Fi",
        "Saved networks",
        "Forget",
        "Apps",
        "Change password",
        "abc",
        "b",
        "Show",
        "Hide",
        "< Saved network",
        "More",
        "App info",
        "Preview",
        "Rename",
        "Clear",
        "Del",
        "< Cancel",
        "Remove",
        "Empty Trash",
        *TABS,
    )
)
PREFERENCES = {
    "volume-step": {"+ 10%", "- 10%"},
    "brightness": {"Low", "Mid", "High"},
    "replies": {"Voice replies", "On", "Off"},
    "mute": {"Mute", "Unmute"},
}



def fields(folder):
    """An app's status fields in `folder`, as the shell's library.lua files it (scripts/app_folders.py)."""
    return {"folder": folder, "kept": folder == 1, "tag": "trash" if folder == 2 else ""}

@dataclass(frozen=True)
class Change:
    """One expected final snapshot. Only disposable simulator steps may commit."""

    action: str
    folders: tuple = ()
    active: int | None = None
    delete: int | None = None
    names: tuple = ()          # ((slot, new badge name),): a saved rename

    def expected(self, s):
        folders = dict(self.folders)
        entries = {a["slot"]: a["folder"] for a in s["apps"]}
        require(len(folders) == len(self.folders), "Duplicate fixture slot")
        require(set(folders) <= entries.keys(), "Unknown fixture slot")
        require(len({entries[n] for n in folders}) <= 1, "Batch spans different folders")
        require(
            self.action
            in {
                "Empty",
                "Keep",
                "Save",
                "Run",
                "home",
                "To Trash",
                "Restore",
                "Move to Inbox",
                "To Inbox",
            },
            "Unknown catalog action",
        )
        require((self.action == "Empty") == (self.delete is not None), "Undeclared deletion")
        moves = {
            "Keep": (0, 1),
            "Move to Inbox": (1, 0),
            "Restore": (2, 1),
            "To Trash": (1, 2),
            "To Inbox": (2, 0),
        }
        require(bool(folders) == (self.action in moves), "Undeclared folder change")
        require(
            all(
                (entries[n], v) == moves[self.action]
                or (self.action == "To Trash" and (entries[n], v) == (0, 2))
                for n, v in folders.items()
            ),
            "Invalid folder transition",
        )
        require(
            self.active is None or self.action in {"home", "Run", "To Trash"},
            "Undeclared app switch",
        )
        if self.delete is not None:
            require(
                {n for n, v in entries.items() if v == 2} == {self.delete}
                and self.delete != s["active_slot"],
                "Trash must contain just the stopped fixture",
            )
        names = dict(self.names)
        require(not names or (self.action == "Save" and set(names) <= entries.keys()), "Undeclared rename")
        active = s["active_slot"] if self.active is None else self.active
        apps = [
            dict(a, **(fields(folders[a["slot"]]) if a["slot"] in folders else {}),
                 **({"name": names[a["slot"]]} if a["slot"] in names else {}))
            for a in s["apps"]
            if a["slot"] != self.delete
        ]
        require(
            not active or any(a["slot"] == active and a["folder"] == 1 for a in apps),
            "Invalid active fixture",
        )
        return dict(s, apps=apps, active_slot=active, app_running=bool(active))


def check_point(r, g, panel):
    """No unrestricted coordinate taps on system panels, even in app recipes."""
    x, y, u, v, ms = g
    if not panel:
        require(
            x == u == 180
            and (y, v) in {(10, 10), (350, 350), (10, 29), (350, 331), (10, 255), (350, 95)},
            "Unrecognized edge gesture",
        )
        return
    frame = r.capture()

    def has(*pattern, band=(0, 360)):
        return r.labels.find(frame, *pattern, band=band) is not None

    def grid(tab):
        return all(has(t, 20, "accent" if t == tab else "ink", band=(55, 95)) for t in TABS)

    if x == u == 180 and (y, v) in ((55, 295), (300, 55)):
        ok = grid("Kept") if y == 55 else has(*QUICK)
    elif (x, y, u, v, ms) == (180, 343, 180, 120, 340):
        ok = (
            r.name == "rename-dismiss"
            and has("App name", 16, band=(55, 82))
            and has("< Cancel", 16, "accent")
        )
    elif y == v == 116 and ms == 360 and {x, u} == {120, 240}:
        ok = (
            r.name == "details-swipe"
            and has("Kept", 20, "accent", band=(45, 90))
            and has("More", 22)
            and has("Remove", 22, "danger")
        )
    elif y == v == 184 and ms == 360 and {x, u} == {120, 240}:
        ok = r.name == "batch-pages" and grid("Inbox")
    elif (x, y, u, v, ms) == (262, 278, 262, 241, 340):
        ok = (
            r.name == "panel-snap-back"
            and has(*QUICK)
            and has("Close", 18, "ink", "surface", band=(255, 305))
        )
    elif (x, y, u, v, ms) == (180, 37, 180, 74, 340):
        ok = r.name == "panel-snap-back" and grid("Kept")
    elif y == v == 128 and ms == 350 and {x, u} == {118, 162}:
        ok = r.name == "tile-drag-cancel" and grid("Inbox")
    elif (x, y) != (u, v):
        ok = False
    elif 270 <= y <= 300 and ms == 85:
        # Replay only the original footer point, with both dialog actions
        # visibly in the separate row above it on this badge.
        dialog = FOOTER_DIALOGS.get((r.name, r.last_action))
        ok = False
        if dialog and (x, y) == r.last_point:
            word, size, cancel_color = dialog
            ok = has("Cancel", size, cancel_color, "surface", band=(178, 246)) and has(
                word, size, "danger", "rose", band=(178, 246)
            )
    elif (x, y) == (180, 81):
        ok = has(*QUICK)
    elif x == 140 and r.name == "wifi-manage" and ms == 85:
        count = len(r.before["wifi"]["networks"])
        ok = has("Select networks", 16, "dim", band=(20, 55)) and y in {
            78 + i * (39 if count > 3 else 62) for i in range(count)
        }
    elif (x, y) == (140, 78):
        ok = has("Saved networks", 16, "dim", band=(20, 55))
    elif x in (100, 180) and y == 130 and ms >= 600:
        ok = grid("Kept")
    elif x in (100, 180) and y == 130 and ms == 85:
        ok = r.name == "tile-offline" and r.allowed("Run") and grid("Kept")
    elif x in (100, 180) and y == 128 and ms <= 150:
        ok = grid("Inbox") or grid("Trash") or (r.name == "kept-edit-cancel" and grid("Kept")
            and has("Done", 16, "accent", band=(20, 55)))
    elif (x, y) == (180, 26):
        ok = r.name == "app-info" and r.last_action == "Preview" and not has("App info", 22)
    else:
        ok = False
    require(ok, "Unrecognized screen or coordinate target")


def checked_input(r, g, panel, label, band, dx, drift, region):
    """Resolve the target and verify live ownership immediately before dispatch."""
    if label is not None:
        word = label[0]
        editor_key = r.name == "rename-dismiss" and word in {"ABC", "123", "B", "2"}
        manage_key = r.name == "wifi-manage" and word in {"Saved", "Edit", "Review 1"}
        kept_key = r.name == "kept-edit-cancel" and word in {"Edit", "Done", "Move to Trash"}
        if kept_key:
            require(r.labels.find(r.capture(), "Kept", 20, "accent", band=(55, 95)), "Expected Kept grid")
        require(r.allowed(word) or editor_key or manage_key or kept_key, "Action forbidden: " + word)
        require(
            (not dx and not drift)
            or (word in ("Close", "Resume") and abs(dx) <= 41 and abs(drift) <= 3),
            "Offset outside reviewed target",
        )
        x, y = r.expect(*label, band=band)
        if word in PREFERENCES["replies"]:
            require(
                r.labels.find(r.frame, "Sound & voice", 16, "dim", band=(20, 55))
                and r.labels.find(r.frame, "Voice replies", 22, band=(55, 112))
                and 58 <= y < 107
                and (word == "Voice replies" or 216 <= x < 294),
                "Not the voice preference row",
            )
        if manage_key:
            if word == "Saved":
                require(
                    x > 218
                    and 60 <= y <= 97
                    and r.labels.find(r.frame, "Wi-Fi", 16, "dim", band=(20, 55)),
                    "Saved requires Wi-Fi picker",
                )
            else:
                title = "Saved networks" if word == "Edit" else "Select networks"
                require(
                    y >= 255 and r.labels.find(r.frame, title, 16, "dim", band=(20, 55)),
                    "Expected Wi-Fi manager",
                )
        if editor_key:
            require(
                r.labels.find(r.frame, "< Cancel", 16, "accent")
                and r.labels.find(r.frame, "App name", 16, band=(55, 82))
                and (124 <= y <= 194 or (word in {"ABC", "123"} and x < 145 and 250 <= y <= 305)),
                "Not an app keyboard key",
            )
        if word == "Close" and abs(dx) > 22:
            require(
                r.labels.find(r.frame, "Kept", 20, "accent", band=(55, 95)),
                "Wide target requires Kept grid",
            )
        if word == "Forget":
            require(
                r.labels.find(r.frame, "Change password", 16, "ink", "surface"),
                "Never confirm Forget",
            )
        g = (x + dx, y, x + dx + drift, y, g[-1])
    elif region is not None:
        require(
            r.name
            in (
                "app-recipe",
                "finger-picker",
                "lifecycle",
                "fixture",
                "update-recovery",
                "tile-offline",
                "invalid-name",
            )
            and not panel
            and r.before["app_running"]
            and r.before["active_slot"] > 0
            and all(60 <= v < 300 for v in g[:4]),
            "Unapproved app input",
        )
        rect, expected = region
        require(crop(r.capture(), *rect) == expected, "App changed before input")
    else:
        check_point(r, g, panel)
    s = r.status()
    require(
        s["voice_phase"] == 0
        and s["panel"] == panel
        and not (set(s["ui_update_busy"]) - {"panel"}),
        "Screen, storage or voice changed before input",
    )
    if panel or region:
        require(
            (not panel or s["panel_offset"] == 0) and s["backlight"] > 0,
            "Panel moving or asleep",
        )
    require(
        40 <= g[4] <= 2500
        and (
            not label
            or g[4] <= 150
            or (r.name == "connection-page" and label[0] == "Back" and g[4] == 1250)
        ),
        "Invalid gesture duration",
    )
    return g, s
