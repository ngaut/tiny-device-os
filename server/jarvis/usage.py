"""Which apps the wearer uses: every app the badge opens (a tap on its tile, Jarvis's app_open, the
app that runs at boot) reaches Jarvis as the badge's activity (scripts/install.py activity), and the
vault keeps the opens, the last one and the time on screen (vault.py jarvis_usage). Jarvis could not
tell an app used daily from one never opened since it was made, so it could neither answer "which
apps do I use?" nor suggest clearing out the rest. Recorded while the badge is online; an app's
versions count together (its id), a USB or Inbox app by its code's digest.

apps_list(hv) is the tool: Kept as the badge lists it (`tiles`), with that use."""
import asyncio
import logging
import time

from . import vault as vaults

log = logging.getLogger("jarvis.usage")
MAX_SPAN = 3 * 3600            # an app left open longer (asleep on the desk) counts this much


def _key(ctx, device, digest):
    """The app's id when the vault knows this version (a Jarvis app), else its digest."""
    v = vaults.store(ctx)
    if v is None:
        return digest
    for row in v.versions(device):
        if row["digest"] == digest:
            return row["app"]
    return digest


def _write(ctx, device, digest, closing, now):
    v = vaults.store(ctx)
    if v is None:
        return
    if closing:
        key, since = closing
        v.used(device, key, seconds=min(MAX_SPAN, max(0.0, now - since)))
    if digest:
        v.used(device, _key(ctx, device, digest), opened=now)


def on_activity(sess, ctx, digest, note, now=None):
    """The badge now runs `digest` (note "generated" or "local app"), or nothing (Home)."""
    device = getattr(sess, "device", None)
    if not device or vaults.store(ctx) is None:
        return
    now = now or time.time()
    closing = getattr(sess, "using", None)
    opening = digest if digest and note in ("generated", "local app") else None
    if (opening or None) == (closing[0] if closing else None):
        return                                   # (told twice: the status reply and the activity note)
    sess.using = (digest, now) if opening else None
    if closing:                                  # (keyed when it closes: the vault may know it by now)
        closing = (_key(ctx, device, closing[0]), closing[1])
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        _write(ctx, device, opening, closing, now)
        return
    task = loop.create_task(asyncio.to_thread(_write, ctx, device, opening, closing, now))
    ctx.setdefault("usage_writes", set()).add(task)
    task.add_done_callback(ctx["usage_writes"].discard)


def _ago(t, now):
    if not t:
        return "never (since Jarvis started counting)"
    days = int((now - t) // 86400)
    return "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago"


async def apps_list(hv):
    """apps_list: the apps in Kept, most used first, each with its opens, the last and its minutes."""
    from .scripts import install
    sess = getattr(hv, "sess", None)
    if sess is None or getattr(sess, "script_hash", None) is None:
        return {"ok": False, "error": "no badge that runs apps is online"}
    tiles = await install.revision_request(sess, hv.ctx, "tiles")
    if not tiles.get("ok"):
        return {"ok": False, "error": tiles.get("error") or "Could not read Kept on this badge."}
    pending = list(hv.ctx.get("usage_writes") or ())
    if pending:                                  # (an app opened a moment ago counts too)
        await asyncio.gather(*pending, return_exceptions=True)
    v, device, now = vaults.store(hv.ctx), getattr(sess, "device", None), time.time()
    use = await asyncio.to_thread(v.usage, device) if v is not None and device else {}
    by_digest = {r["digest"]: r for r in (await asyncio.to_thread(v.versions, device) if v is not None and device else [])}
    apps = []
    for t in tiles.get("apps") or []:
        if not isinstance(t, dict) or not isinstance(t.get("title"), str) or not isinstance(t.get("id"), str):
            continue
        row = by_digest.get(t["id"])
        u = use.get(row["app"] if row else t["id"]) or {}
        apps.append({"title": t["title"], "from": "Jarvis" if t.get("jarvis") else "USB or Inbox",
                     "opens": u.get("opens", 0), "last_opened": _ago(u.get("last_opened"), now),
                     "minutes": round((u.get("seconds") or 0) / 60), "_t": u.get("last_opened") or 0})
    apps.sort(key=lambda a: (a["opens"] > 0, a["_t"]), reverse=True)
    for a in apps:
        del a["_t"]
    return {"ok": True, "apps": apps[:30], "counted": "while the badge was online with this Jarvis"}
