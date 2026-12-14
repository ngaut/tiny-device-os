"""Opening an app by voice: "open my habits", "打开喝水记录". Jarvis could write, edit and restore apps,
but not open one the wearer already has; they had to find its tile in Kept.

open_by_title(hv, title) reads every Kept tile (the badge's `tiles`: Jarvis apps and USB/Inbox ones),
finds the one whose title is the one named (or the only one that contains it) and has the badge open it
(install.open_app: open@<id>)."""
from . import install


def _match(apps, title):
    want = " ".join(str(title or "").split()).casefold()
    exact = [a for a in apps if a["title"].casefold() == want]
    if exact or not want:
        return exact
    return [a for a in apps if want in a["title"].casefold() or a["title"].casefold() in want]


async def open_by_title(hv, title):
    """app_open: the result for the LLM (or the admin API)."""
    sess = getattr(hv, "sess", None)
    if sess is None or getattr(sess, "script_hash", None) is None:
        return {"ok": False, "error": "no badge that runs apps is online"}
    directory = await install.revision_request(sess, hv.ctx, "tiles")
    apps = [a for a in directory.get("apps") or [] if isinstance(a, dict) and isinstance(a.get("title"), str)
            and isinstance(a.get("id"), str)]
    if not directory.get("ok"):
        return {"ok": False, "error": directory.get("error") or "Could not read Kept on this badge."}
    found = _match(apps, title)
    if len(found) != 1:
        names = [a["title"] for a in (found or apps)][:12]
        why = "Several apps match" if found else "No app in Kept has that name"
        return {"ok": False, "error": why, "apps": names, "retryable": True}
    err = await install.open_app(sess, hv.ctx, found[0]["id"])
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "opened": found[0]["title"]}
