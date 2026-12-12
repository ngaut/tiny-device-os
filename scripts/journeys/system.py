"""Device telemetry, panels, settings and catalog journeys."""

import json
import re
import time
from .driver import cloud_route, QUICK, TABS, Skip, case, require
from .pixels import crop


@case("health")
def health(r):
    """Check firmware, UI hashes, app storage, private USB, memory, battery, uptime and a decodable frame."""
    s = r.status()
    require(s.get("app_storage_mounted") is True, "Writable app filesystem is unavailable or unreported")
    require(s["psram_free"] > 0 and s["internal_heap_free"] > 0, "Missing memory telemetry")
    require(
        s["battery_mv"] > 0 and 0 <= s["battery_percent"] <= 100, "Battery telemetry unavailable"
    )
    r.capture()
    require(r.status()["uptime_ms"] > s["uptime_ms"], "Uptime did not advance")
    r.metrics.update(
        {k: s[k] for k in ("uptime_ms", "internal_heap_free", "psram_free", "battery_percent")}
    )


@case("connectivity")
def connectivity(r):
    """Separate Wi-Fi association, IP and signal from authenticated Jarvis transport."""
    s = r.status()
    net = s["wifi"]
    if net["status"] == "connected":
        require(
            net.get("ip") not in (None, "", "0.0.0.0") and -125 < net["rssi"] < 0,
            "Invalid address or RSSI",
        )
        r.metrics["wifi_dbm"] = net["rssi"]
    r.metrics.update(
        wifi=net["status"],
        jarvis_online=s["cloud_link"] == 3,
        via_usb=s["link_detail"].startswith("usb"),
    )
    if r.args.require_cloud:
        r.until(cloud_route, "No authenticated session with the configured Cloud host", 20)


@case("internet", "network")
def internet(r):
    """Check an independent HTTPS endpoint over Wi-Fi without using the Mac relay."""
    net = r.status()["wifi"]
    if net["status"] != "connected":
        raise Skip("Needs associated Wi-Fi")
    probe = probe_https(r, net, "https://cp.cloudflare.com/generate_204")
    require(
        probe["http_status"] == 204,
        "Unexpected connectivity check response",
    )


@case("direct-cloud", "network")
def direct_cloud(r):
    """Probe HTTPS on the configured Cloud host over badge Wi-Fi, without USB routing."""
    net = r.status()["wifi"]
    if net["status"] != "connected" or not net.get("jarvis"):
        raise Skip("Needs associated Wi-Fi and a configured Cloud host")
    require(re.fullmatch(r"[a-zA-Z0-9.-]{1,63}", net["jarvis"]), "Invalid Cloud host")
    probe_https(r, net, "https://" + net["jarvis"] + "/")


def probe_https(r, net, url):
    _, data = r.c.request("network.probe", url=url)
    probe = json.loads(data)
    code = probe.get("http_status")
    reached = type(code) is int and 200 <= code <= 599
    r.metrics.update(http_status=code, https_reached=reached, wifi_dbm=net["rssi"])
    if re.fullmatch("ESP_[A-Z0-9_]+", probe.get("result", "")):
        r.metrics["network_result"] = probe["result"]
    require(
        reached,
        "Direct HTTPS failed. USB relay and Wi-Fi association are separate checks.",
    )

    return probe


@case("edges")
def edges(r):
    """Top and bottom taps, short pulls and a long edge press never open panels or start voice."""
    r.wake()
    # An app takes touch on the whole screen: a press on the rim that never becomes a pull is the
    # app's tap (one at most), never a panel's.
    app = r.status()["app_running"]
    for y, to, ms in ((10, 10, 75), (350, 350, 75), (10, 29, 360), (350, 331, 360), (10, 10, 740)):
        if app:
            r.queued = r.c.status()["app_taps_queued"]
        r.gesture(180, y, 180, to, ms, panel=False)
        if app:
            taps = r.c.status()["app_taps_queued"]
            require(0 <= taps - r.queued <= 1, "Duplicate app tap")
            r.queued = taps
        r.leave()
        require(r.status()["voice_phase"] == 0, "Unexpected voice session")


@case("panels")
def panels(r):
    """Swipe each panel open and closed with the same app still active."""
    r.grid()
    r.gesture(180, 55, 180, 295, 420)
    r.leave()
    r.quick()
    r.gesture(180, 300, 180, 55, 420)
    r.leave()


@case("close")
def close(r):
    """Release once with drift at the left, middle and right of Kept Close or Resume."""
    for dx in (-41, 0, 41):
        r.grid()
        r.close(grid=True, dx=dx, drift=3)
    r.quick()
    r.close(dx=22, drift=-3)


@case("imu")
def imu(r):
    """Verify fresh physical IMU samples while the screen is awake."""
    r.wake()
    a = r.until(lambda s: s["motion"].get("sensor"), "No fresh sensor pose")["motion"]
    time.sleep(0.35)
    b = r.status()["motion"]
    require(
        b.get("sensor") and b["samples"] > a["samples"] and b["read_errors"] == a["read_errors"],
        "Sensor stalled or new read errors",
    )
    r.metrics["hz"] = round(b["hz"], 1)


@case("connection-page")
def connection_page(r):
    """Open diagnosis and hold Back across a live status refresh."""
    r.quick()
    r.gesture(180, 81)
    r.expect("Wi-Fi", 16, "accent", "surface", band=(255, 315))
    r.tap("Back", 16, "ink", "surface", band=(255, 315), ms=1250)
    r.expect(*QUICK)
    r.close()


@case("help")
def help_page(r):
    """Read key, power and swipe instructions, then return through Settings."""
    r.settings()
    r.tap("Controls & Help", 22)
    r.expect("3 clicks   Power off")
    r.expect("Swipe up for Kept", 16, "dim")
    r.return_quick(2)


@case("sound")
def sound(r):
    """Visit Sound from both shortcuts and check the displayed voice preference."""
    r.quick()
    r.tap("Speaker", 18, "accent", "surface")
    r.expect("Sound & voice", 16, "dim")
    r.expect("Voice replies", 22)
    r.return_quick()
    r.settings()
    r.tap("Sound & voice", 22)
    r.expect("Voice replies", 22)
    r.return_quick(2)


@case("pairing-cancel")
def pairing(r):
    """Inspect the pairing reset warning, cancel and leave the key alone."""
    r.settings(network=True)
    r.tap("Jarvis", 22)
    r.tap("Advanced", 22)
    r.tap("Reset pairing", 16, "danger", "rose")
    r.expect("Erases the saved key.", 16)
    r.tap("Cancel", 18, "accent", "surface")
    r.expect("Reset pairing", 16, "danger", "rose")
    r.return_quick(4)


@case("nearby")
def nearby(r):
    """Open the nearby Wi-Fi list, wait for scanning to settle and leave without joining."""
    r.quick()
    r.tap("Wi-Fi", 18, "accent", "surface")
    r.until(lambda s: not s["wifi"]["scanning"], "Scan stuck", 15)
    r.expect("Phone", (16, 18), "ink", "surface", band=(255, 310))
    r.tap("Back", (16, 18), "ink", "surface", band=(255, 310))
    r.expect(*QUICK)
    r.close()


@case("saved-wifi")
def saved(r):
    """Review saved networks and the forget warning, cancel and preserve the list."""
    r.settings(network=True)
    r.tap("Saved networks", 22)
    r.expect("Saved networks", 16, "dim")
    if r.before["wifi"]["networks"]:
        r.gesture(140, 78)
        r.expect("Saved network", 16, "dim", band=(25, 55))
        r.tap("Forget", 18, "danger", "surface", band=(254, 310))
        r.expect("Forget network?", 16, "dim")
        r.repeat_footer()
        r.expect("Forget network?", 16, "dim")
        r.tap("Cancel", 18, "accent", "surface")
        r.expect("Saved network", 16, "dim", band=(25, 55))
        r.footer("Back")
    else:
        r.expect("No saved networks", 20)
    r.footer("Back")
    r.expect("Saved networks", 22)
    r.return_quick(2)


@case("wifi-manage")
def wifi_manage(r):
    """Visit Saved from Nearby, review an inactive record without deleting it, and return."""
    r.quick()
    r.tap("Wi-Fi", 18, "accent", "surface")
    r.tap("Saved", 16, "ink", "surface", band=(60, 104))
    r.expect("Saved networks", 16, "dim")
    net = r.until(lambda v: not v["wifi"]["scanning"], "Scan stuck", 15)["wifi"]
    names = net["networks"]
    inactive = next((i for i, n in enumerate(names) if n != net.get("ssid")), None)
    if len(names) > 1 and inactive is not None:
        r.tap("Edit", 18, "accent", "surface", band=(255, 310))
        r.expect("Select networks", 16, "dim")
        r.gesture(140, 78 + inactive * (39 if len(names) > 3 else 62))
        r.tap("Review 1", 18, "accent", "surface", band=(255, 310))
        r.expect("Forget network?", 16, "dim")
        r.expect("Password will be erased", 16, "dim")
        r.repeat_footer()
        r.expect("Forget network?", 16, "dim")
        r.tap("Cancel", 18, "accent", "surface")
        r.expect("Review 1", 18, "accent", "surface")
        r.tap("Cancel", 18, "ink", "surface")
    elif names:
        r.expect("Manage", 18, "accent", "surface")
        r.expect("Nearby", 18, "accent", "surface")
    else:
        r.expect("No saved networks", 20)
    r.metrics["reviewed_inactive"] = len(names) > 1 and inactive is not None
    r.footer("Back")
    r.expect("Phone", (16, 18), "ink", "surface", band=(255, 310))
    r.tap("Back", (16, 18), "ink", "surface", band=(255, 310))
    r.expect(*QUICK)
    r.close()


@case("folders")
def folders(r):
    """Reach Apps through Settings and check all three tabs and any empty states."""
    r.settings()
    r.tap("Apps", 22)
    for tab in (1, 0, 2, 1):
        if tab != 1 or not r.labels.find(r.capture(), "Kept", 20, "accent", band=(55, 95)):
            r.tap(TABS[tab], 20, band=(55, 95))
        r.expect(TABS[tab], 20, "accent", band=(55, 95))
        if not any(a["folder"] == tab for a in r.before["apps"]):
            r.expect(("Inbox empty", "No kept apps", "Trash is empty")[tab], 25)
    r.close(grid=True)


@case("password-cancel")
def password(r):
    """Type one dummy character, verify masking, reveal only that character and discard."""
    if not r.before["wifi"]["networks"]:
        raise Skip("No saved network")
    r.settings(network=True)
    r.tap("Saved networks", 22)
    r.expect("Saved networks", 16, "dim")
    r.gesture(140, 78)
    r.tap("Change password", 16, "ink", "surface")
    r.expect("Password", 16, "ink", "surface")
    r.tap("abc", 16, "ink", "surface", band=(122, 180))
    r.tap("b", 16, "ink", "surface", band=(128, 194))
    r.expect("*_", 16, "ink", "surface", band=(80, 118))
    r.tap("Show", 16, "accent", "surface")
    r.expect("b_", 16, "ink", "surface", band=(80, 118))
    r.tap("Hide", 16, "accent", "surface")
    r.expect("*_", 16, "ink", "surface", band=(80, 118))
    r.tap("< Saved network", 16, "accent")
    r.expect("Change password", 16, "ink", "surface")
    r.footer("Back")
    r.footer("Back")
    r.return_quick(2)


@case("previews")
def previews(r):
    """Check that Kept tile pixels survive a redraw and reopening the grid."""
    r.count(1)
    r.grid()
    time.sleep(1)
    first = crop(r.capture(), 76, 104, 48, 48)
    require(len(set(first[i : i + 2] for i in range(0, len(first), 2))) > 1, "Blank tile")
    r.close(grid=True)
    r.grid()
    time.sleep(0.7)
    require(crop(r.capture(), 76, 104, 48, 48) == first, "Thumbnail changed or vanished")
    r.close(grid=True)


@case("kept-edit-cancel")
def kept_edit_cancel(r):
    """Select a Kept tile using Edit, cancel its removal and resume the original app."""
    r.count(1)
    first = next(app for app in r.before["apps"] if app["folder"] == 1)
    if first["slot"] != r.before["active_slot"]:
        raise Skip("The first tile must be running for a cancel-only removal check")
    r.grid()
    r.tap("Edit", 16, "accent", band=(20, 55))
    r.expect("0 selected", 16, "dim")
    r.gesture(100, 128)
    r.expect("1 selected", 16, "dim")
    r.tap("Move to Trash", 18, "danger", "surface", band=(255, 315))
    r.expect("Remove 1 app?", 25)
    r.tap("Cancel", 20, "ink", "surface")
    r.tap("Done", 16, "accent", band=(20, 55))
    r.close(grid=True)


@case("remove-cancel")
def remove_cancel(r):
    """Hold a kept tile, open Remove and cancel with the app untouched."""
    r.details()
    r.tap("Remove", 22, "danger")
    r.expect("To Trash", 20, "danger", "rose")
    r.tap("Cancel", 20, "ink", "surface")
    r.expect("Remove", 22, "danger")
    r.back_to_grid()


@case("app-info")
def info(r):
    """Open a kept app's information and full preview, then return without running it."""
    r.details()
    r.tap("More", 22)
    r.tap("App info", 22)
    r.expect("App ", 18, "dim", band=(235, 276))
    r.tap("More", 20, "accent")
    r.tap("Preview", 22)
    time.sleep(0.8)
    frame = r.capture()
    if r.labels.find(frame, "No visual preview", 18, "warn"):
        r.back_to_grid()
        raise Skip("First kept app has no full visual preview")
    require(not r.labels.find(frame, "App info", 22), "Preview did not open")
    r.gesture(180, 26)
    r.expect("Remove", 22, "danger")
    r.back_to_grid()


@case("rename-cancel")
def rename_cancel(r):
    """Edit an app name with the shared keyboard, delete and cancel without saving."""
    r.details()
    r.tap("More", 22)
    r.tap("Rename", 22)
    r.expect("App name", 16, band=(55, 82))
    r.tap("Clear", 16, "accent", "surface")
    r.tap("abc", 16, "ink", "surface", band=(122, 180))
    r.tap("b", 16, "ink", "surface", band=(128, 194))
    r.expect("b_", 16, "ink", "surface", band=(80, 118))
    r.tap("Del", 16, "ink", "surface")
    r.expect("App name", 16, "ink", "surface", band=(80, 118))
    r.tap("< Cancel", 16, "accent")
    r.expect("Remove", 22, "danger")
    r.back_to_grid()


@case("inbox-multi")
def multi(r):
    """Select two Inbox apps, cancel batch Remove, clear the selection and close."""
    r.count(0, 2)
    r.grid(0)
    for x, n in ((100, 1), (180, 2)):
        r.gesture(x, 128)
        r.expect(f"{n} selected", 16, band=(20, 58))
    r.tap("Remove", 20, "danger", "surface")
    r.expect("To Trash", 20, "danger", "rose")
    r.repeat_footer()
    r.expect("To Trash", 20, "danger", "rose")
    r.tap("Cancel", 20, "ink", "surface")
    r.expect("Inbox", 20, "accent", band=(55, 95))
    if r.labels.find(r.frame, "Clear", 16, "accent", band=(20, 57)):
        r.tap("Clear", 16, "accent", band=(20, 57))
    else:
        r.gesture(100, 128)
        r.tap("Clear", 16, "accent", band=(20, 57))
    r.close()


@case("trash-cancel")
def trash(r):
    """Inspect Restore and To Inbox, clear selection and cancel Empty Trash."""
    n = r.count(2)
    r.grid(2)
    r.gesture(100, 128)
    r.expect("Restore", 20, "bg", "accent")
    r.expect("To Inbox", 20, "ink", "surface")
    r.tap("Clear", 16, "accent", band=(20, 57))
    r.tap("Empty Trash", 16 if n > 6 else 18, "danger", band=(258, 315))
    r.expect("Cannot restore on badge", 16, "warn")
    r.repeat_footer()
    r.expect("Cannot restore on badge", 16, "warn")
    r.tap("Cancel", 20, "ink", "surface")
    r.expect("Trash", 20, "accent", band=(55, 95))
    r.tap("Close", 16 if n > 6 else 18, "ink", "surface", band=(255, 315))
    r.leave()


@case("brightness", "settings")
def brightness(r):
    """Switch brightness presets and restore the starting level."""
    r.wake()
    old = r.status()["backlight"]
    choices = {20: "Low", 60: "Mid", 100: "High"}
    if old not in choices:
        raise Skip("Custom brightness cannot be restored by preset")
    r.quick()
    other = 60 if old != 60 else 20
    try:
        r.tap(choices[other], 18, "ink", "surface")
        r.until(lambda s: s["backlight"] == other, "Backlight did not change")
        r.expect(choices[other], 18, "bg", "accent")
    finally:
        if r.status()["backlight"] != old:
            r.expect(*QUICK)
            r.tap(choices[old], 18, "ink", "surface")
            r.until(lambda s: s["backlight"] == old, "Brightness restoration failed")
    r.close()


@case("replies", "settings")
def replies(r):
    """Toggle spoken replies and restore the initial preference."""
    r.quick()
    r.tap("Speaker", 18, "accent", "surface")
    r.expect("Voice replies", 22)
    on, off = ("On", 16, "bg", "accent"), ("Off", 16, "ink", "surface")
    band = (57, 109)
    other, original = (off, on) if r.labels.find(r.frame, *on, band=band) else (on, off)
    r.expect(*original, band=band)
    try:
        r.tap("Voice replies", 22)
        r.expect(*other, band=band)
    finally:
        if r.labels.find(r.capture(), *other, band=band):
            r.tap(*other, band=band)
        r.expect(*original, band=band)
    r.return_quick()


@case("mute", "settings")
def mute(r):
    """Mute then restore a non-muted speaker and compare the displayed volume."""
    r.quick()
    if r.labels.find(r.frame, "Muted", 16, "ink", "surface"):
        r.close()
        raise Skip("Speaker already muted")
    region = (222, 139, 70, 25)
    volume = crop(r.frame, *region)
    try:
        r.footer("Mute")
        r.expect("Muted", 16, "ink", "surface")
    finally:
        if r.labels.find(r.capture(), "Muted", 16, "ink", "surface"):
            r.tap("Unmute", 18, "warn", "surface")
        r.expect("Mute", 18, "ink", "surface")
        require(crop(r.frame, *region) == volume, "Speaker level was not restored")
    r.close()


@case("standby")
def standby(r):
    """Wait for automatic screen-off, check IMU sleep and wake by edge tap."""
    if r.before["app_running"]:
        raise Skip("An app may keep the screen or sensor active")
    r.wake()
    r.until(
        lambda s: not s["backlight"] and not s["motion"]["running"],
        "Standby did not turn off the backlight and motion sensor",
        46,
    )
    r.wake()
    time.sleep(1)
    require(r.status()["backlight"] > 0, "Screen went dark immediately after wake")
