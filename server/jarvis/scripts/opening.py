"""Kept apps by name, by voice: open one ("open my habits", "打开喝水记录"), move one to Trash ("remove
Swatch"), or read what one keeps ("did I drink water today?"). Jarvis could write, edit and restore
apps, but not open one the wearer already has, clear out one never used, or answer from an app's data.

Each reads every Kept tile (the badge's `tiles`: Jarvis apps and USB/Inbox ones), finds the one whose
title is the one named (or the only one containing it), and has the badge act on it: open@, trash@
(install.open_app, install.trash_app) or the data@ read.
"""
from . import install


def named(apps, title):
    """The apps whose title is `title` (case and spacing aside), else those containing it or contained
    in it. Which app other words mean ("the medicine one") is the model's to judge, from the list."""
    want = " ".join(str(title or "").split()).casefold()
    exact = [a for a in apps if a["title"].casefold() == want]
    if exact or not want:
        return exact
    return [a for a in apps if want in a["title"].casefold() or a["title"].casefold() in want]


async def _one(hv, title):
    """(session, the one Kept tile named title, None) or (None, None, the result to give)."""
    sess = getattr(hv, "sess", None)
    if sess is None or getattr(sess, "script_hash", None) is None:
        return None, None, {"ok": False, "error": "no badge that runs apps is online"}
    directory = await install.revision_request(sess, hv.ctx, "tiles")
    apps = [a for a in directory.get("apps") or [] if isinstance(a, dict) and isinstance(a.get("title"), str)
            and isinstance(a.get("id"), str)]
    if not directory.get("ok"):
        return None, None, {"ok": False, "error": directory.get("error") or "Could not read Kept on this badge."}
    found = named(apps, title)
    if len(found) != 1:
        names = [a["title"] for a in (found or apps)][:12]
        why = "Several apps match" if found else "No app in Kept has that name"
        return None, None, {"ok": False, "error": why, "apps": names, "retryable": True}
    return sess, found[0], None


async def open_by_title(hv, title):
    """app_open: the result for the LLM (or the admin API)."""
    sess, tile, said = await _one(hv, title)
    if said:
        return said
    err = await install.open_app(sess, hv.ctx, tile["id"])
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "opened": tile["title"]}


async def remove_by_title(hv, title):
    """app_remove: the Kept app named title to Trash (the wearer asked, or agreed when Jarvis offered:
    apps_list shows which are never used). It stays in Trash, its data with it, until restored there
    or Trash is emptied; Jarvis's own apps can also come back with app_restore."""
    sess, tile, said = await _one(hv, title)
    if said:
        return said
    err = await install.trash_app(sess, hv.ctx, tile["id"])
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "moved_to_trash": tile["title"], "undo": "restore it from Trash on the badge"}


async def data_by_title(hv, title, stop=False, allowed=False, asked_by_owner=False, let_read=False):
    """app_data: what the Kept app named title keeps on the badge (its store: {key: value}), so Jarvis
    answers from the wearer's own records ("did I drink water today?" from the habits app). Only with
    the wearer's consent for that app (grants.readable): the first time the result tells Jarvis to ask;
    when the model judges that the wearer agreed it calls again with allowed (grants.allow_read holds
    it to having asked, and to the wearer's reply). stop: they take it back. The local admin API
    (asked_by_owner) reads without asking, as it may do everything, and with let_read lets Jarvis read
    it from now on (a standing instruction may then watch it)."""
    from .. import grants, usage
    sess, tile, said = await _one(hv, title)
    if said:
        return said
    key = usage._key(hv.ctx, getattr(sess, "device", None), tile["id"])
    if asked_by_owner and let_read:
        grants.let_read(hv.ctx, key, tile["title"])
    if stop:
        was = grants.stop_read(hv.ctx, key)
        return {"ok": True, "app": tile["title"], "reading": "stopped" if was else "was not allowed"}
    if not asked_by_owner and not grants.readable(hv.ctx, key):
        if allowed:
            why = grants.allow_read(hv.ctx, key)
            if why:
                return {"ok": False, "error": why}
        else:
            grants.ask_read(hv.ctx, key, tile["title"])
            return {"ok": False, "needs_consent": True, "app": tile["title"],
                    "say": f"Ask the user whether you may read what {tile['title']} saved on the badge (it goes "
                           "to the model to answer). If their answer agrees, call app_data again with allowed = "
                           "true; if not, leave it unread."}
    answer = await install.revision_request(sess, hv.ctx, "data", tile["id"])
    data = answer.get("data")
    if not answer.get("ok") or not isinstance(data, dict):
        return {"ok": False, "error": answer.get("error") or "Could not read that app's data."}
    return {"ok": True, "app": tile["title"], "data": data or "nothing saved yet",
            "note": "the app's own saved values; their meaning is the app's (read its keys)"}


async def state_by_title(hv, title):
    """(state, title) of the Kept data app named title, as its expressions read it (screens.state_of),
    or (None, the result to give). Only an app the wearer let Jarvis read (grants.readable, as app_data):
    a standing instruction watches it with the wearer's consent."""
    from .. import grants, usage
    from . import screens, writer
    sess, tile, said = await _one(hv, title)
    if said:
        return None, said
    if not grants.readable(hv.ctx, usage._key(hv.ctx, getattr(sess, "device", None), tile["id"])):
        return None, {"ok": False, "needs_consent": True, "app": tile["title"],
                      "say": f"Ask the user whether you may read what {tile['title']} saved; if they agree, call "
                             "app_data with allowed = true, then this again."}
    catalog = await install.revision_request(sess, hv.ctx, "catalog")
    revision = next((a.get("revision") for a in catalog.get("apps") or []
                     if isinstance(a, dict) and a.get("title") == tile["title"]), None)
    app = screens.definition_of(await writer._source(sess, hv.ctx, revision)) if revision else None
    if app is None:
        return None, {"ok": False, "error": f"{tile['title']} is not a data app (badge_app makes one): an instruction "
                      "can watch only a data app's values"}
    answer = await install.revision_request(sess, hv.ctx, "data", tile["id"])
    if not answer.get("ok") or not isinstance(answer.get("data"), dict):
        return None, {"ok": False, "error": answer.get("error") or "Could not read that app's data."}
    return screens.state_of(app, answer["data"]), tile["title"]


async def readable_data_apps(hv):
    """[(title, app, data)] for each Kept data app the wearer let Jarvis read (grants.readable), its
    definition and what it saved: for what Jarvis notices on its own (notice.py). [] while no badge that
    runs apps is online."""
    from .. import grants, usage
    from . import screens, writer
    sess = getattr(hv, "sess", None)
    if sess is None or getattr(sess, "script_hash", None) is None:
        return []
    directory = await install.revision_request(sess, hv.ctx, "tiles")
    tiles = [a for a in directory.get("apps") or [] if isinstance(a, dict) and isinstance(a.get("title"), str)
             and isinstance(a.get("id"), str)
             and grants.readable(hv.ctx, usage._key(hv.ctx, getattr(sess, "device", None), a["id"]))]
    if not tiles:
        return []
    catalog = await install.revision_request(sess, hv.ctx, "catalog")
    revisions = {a.get("title"): a.get("revision") for a in catalog.get("apps") or [] if isinstance(a, dict)}
    out = []
    for tile in tiles:
        revision = revisions.get(tile["title"])
        app = screens.definition_of(await writer._source(sess, hv.ctx, revision)) if revision else None
        if app is None:
            continue
        answer = await install.revision_request(sess, hv.ctx, "data", tile["id"])
        if answer.get("ok") and isinstance(answer.get("data"), dict):
            out.append((tile["title"], app, answer["data"]))
    return out
