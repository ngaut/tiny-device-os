"""The app vault: every version of a Jarvis app that Jarvis installed or read from a badge, so an app
emptied from the badge's Trash can come back (the app_restore tool).

A version is its code, keyed by the badge's device ID and the code's SHA-256 (install.sha). Jarvis
keeps it when it installs it (install.remember_revision) and when a connecting badge's Kept lists a
version the vault lacks (read from the badge over the signed "source@" request). A version Kept no
longer lists is marked gone. An app's newest version is never deleted; an older version gone for
more than KEEP_GONE is.

Each app's intent is kept beside its versions (jarvis_specs): what the wearer asked for, in order
(create, each edit, an undo or rebuild), with its interaction, permissions and the version each ask
produced. The code is what the model made of it; the asks are the source (badge_program's rebuild
writes the app again from them, after a platform change broke it: scripts/writer_replay.py --vault).

Stored like the device registry: vault.sqlite3 next to server.devices_file on the Mac, and the
shared libSQL database (TURSO_DATABASE_URL) in the Cloud, where workers keep nothing.
"""
import json
import asyncio
import logging
import re
import time
from pathlib import Path

from .registry import CloudSQL, LocalSQL

log = logging.getLogger("jarvis.vault")

KEEP_GONE = 30 * 86400
SCHEMA = ("CREATE TABLE IF NOT EXISTS jarvis_vault (device TEXT NOT NULL, digest TEXT NOT NULL, app TEXT NOT NULL, "
          "title TEXT NOT NULL, code TEXT NOT NULL, allow TEXT, first_seen REAL NOT NULL, last_seen_on_badge REAL, "
          "gone_at REAL, PRIMARY KEY (device, digest))")
COLUMNS = ("digest", "app", "title", "first_seen", "last_seen_on_badge", "gone_at", "allow")
# How the wearer uses each app (usage.py): opens, the last, and the time it was on screen. Keyed by the
# app's id for Jarvis's apps (every version together), else by its code's digest (USB and Inbox apps).
USAGE = ("CREATE TABLE IF NOT EXISTS jarvis_usage (device TEXT NOT NULL, app TEXT NOT NULL, opens INTEGER NOT NULL, "
         "last_opened REAL, seconds REAL NOT NULL, PRIMARY KEY (device, app))")
SPECS = ("CREATE TABLE IF NOT EXISTS jarvis_specs (device TEXT NOT NULL, app TEXT NOT NULL, spec TEXT NOT NULL, "
         "updated REAL NOT NULL, PRIMARY KEY (device, app))")
MAX_ASKS = 30                   # the newest asks of an app (its create stays: it says what the app is)
MAX_WORDS = 2000
# Superseded versions only: some newer version of the same app exists.
PRUNE = ("DELETE FROM jarvis_vault WHERE device=? AND gone_at < ? AND EXISTS (SELECT 1 FROM jarvis_vault AS newer "
         "WHERE newer.device=jarvis_vault.device AND newer.app=jarvis_vault.app "
         "AND newer.first_seen > jarvis_vault.first_seen)")
_DIGEST = re.compile(r"[0-9a-f]{64}")


def _header(code):
    from .scripts.install import APP_HEADER
    return APP_HEADER.match(code or "")


def _sha(code):
    from .scripts.install import sha
    return sha(code)


class Vault:
    def __init__(self, db):
        self.db = db
        self.ready = False

    def run(self, statements):
        """The rows of each statement; the first call also creates the table, in the same request."""
        first = not self.ready
        if first:
            statements = [(SCHEMA, ()), (SPECS, ()), (USAGE, ()), *statements]
        if isinstance(self.db, LocalSQL):
            rows = self.db.run(statements, check_header=first)
        else:
            rows = self.db.run(statements)
        self.ready = True
        return rows[3:] if first else rows

    def keep(self, device, code, now=None):
        """Keep a Jarvis app's code (it has a jarvis-app header); the same code is kept once."""
        header = _header(code)
        if not header:
            return
        self.run([("INSERT OR IGNORE INTO jarvis_vault (device, digest, app, title, code, first_seen) "
                   "VALUES (?, ?, ?, ?, ?, ?)",
                   (device, _sha(code), header[1], header[2].strip(), code, now or time.time()))])

    def versions(self, device):
        """The badge's versions, newest first, without their code."""
        rows = self.run([(f"SELECT {', '.join(COLUMNS)} FROM jarvis_vault WHERE device=? "
                          "ORDER BY first_seen DESC, rowid DESC", (device,))])[0]
        return [dict(zip(COLUMNS, row)) for row in rows]

    def code(self, device, digest):
        rows = self.run([("SELECT code FROM jarvis_vault WHERE device=? AND digest=?", (device, digest))])[0]
        return rows[0][0] if rows else None

    def seen(self, device, reported, asked, allow=None, now=None):
        """Kept lists `reported` ({digest: title}, read at `asked`): those are on the badge, every other
        version known by then is gone. `allow`: {digest: "internet,speak"} where the grants are known."""
        now = now or time.time()
        allow = allow or {}
        statements = [("UPDATE jarvis_vault SET last_seen_on_badge=?, gone_at=NULL, title=COALESCE(NULLIF(?, ''), title), "
                       "allow=COALESCE(?, allow) WHERE device=? AND digest=?",
                       (now, title, allow.get(digest), device, digest)) for digest, title in reported.items()]
        # A version kept after the read (an install meanwhile) is not judged by it.
        gone = "UPDATE jarvis_vault SET gone_at=? WHERE device=? AND gone_at IS NULL AND first_seen < ?"
        if reported:
            gone += f" AND digest NOT IN ({', '.join('?' * len(reported))})"
        statements.append((gone, (now, device, asked, *reported)))
        statements.append((PRUNE, (device, now - KEEP_GONE)))
        self.run(statements)

    def spec(self, device, app):
        """What app `app` was asked to be ({app, title, interaction, allow, asks}), or None."""
        rows = self.run([("SELECT spec FROM jarvis_specs WHERE device=? AND app=?", (device, app))])[0]
        try:
            return json.loads(rows[0][0]) if rows else None
        except ValueError:
            return None

    def add_ask(self, device, app, title, interaction, allow, ask, now=None):
        """Add one ask ({action, words, digest}) to app's intent; the newest MAX_ASKS stay, the create first."""
        now = now or time.time()
        spec = self.spec(device, app) or {"app": app, "asks": []}
        asks = spec["asks"] + [dict(ask, t=round(now))]
        if len(asks) > MAX_ASKS:
            first = [a for a in asks[:1] if a.get("action") == "create"]
            asks = first + asks[len(asks) - (MAX_ASKS - len(first)):]
        spec.update(title=title, asks=asks)
        if interaction is not None:                  # (an undo keeps what the app was asked to be)
            spec["interaction"], spec["allow"] = interaction, sorted(allow or ())
        self.run([("INSERT INTO jarvis_specs (device, app, spec, updated) VALUES (?, ?, ?, ?) "
                   "ON CONFLICT (device, app) DO UPDATE SET spec=excluded.spec, updated=excluded.updated",
                   (device, app, json.dumps(spec, ensure_ascii=False), now))])

    def used(self, device, app, opened=None, seconds=0.0):
        """One more open of app at `opened` (a time), and/or `seconds` more of it on screen."""
        self.run([("INSERT INTO jarvis_usage (device, app, opens, last_opened, seconds) VALUES (?, ?, ?, ?, ?) "
                   "ON CONFLICT (device, app) DO UPDATE SET opens=jarvis_usage.opens+excluded.opens, "
                   "last_opened=COALESCE(excluded.last_opened, jarvis_usage.last_opened), "
                   "seconds=jarvis_usage.seconds+excluded.seconds",
                   (device, app, 1 if opened else 0, opened, float(seconds)))])

    def usage(self, device):
        """{app: {opens, last_opened, seconds}} for this badge."""
        rows = self.run([("SELECT app, opens, last_opened, seconds FROM jarvis_usage WHERE device=?", (device,))])[0]
        return {r[0]: {"opens": r[1], "last_opened": r[2], "seconds": r[3]} for r in rows}

    def present(self, device, digest, now=None):
        """The badge took this version again (a restore)."""
        self.run([("UPDATE jarvis_vault SET last_seen_on_badge=?, gone_at=NULL WHERE device=? AND digest=?",
                   (now or time.time(), device, digest))])


_stores = {}


def store(ctx):
    """This Jarvis's vault, or None when it has nowhere to keep one."""
    if "vault" in ctx:
        return ctx["vault"]
    s = (ctx.get("cfg") or {}).get("server") or {}
    try:
        if s.get("registry_url") or s.get("registry_token") or s.get("shared_registry_required"):
            key = ("cloud", s.get("registry_url", ""), s.get("registry_token", ""))
            if key not in _stores:
                _stores[key] = Vault(CloudSQL(key[1], key[2], "app vault"))
        elif s.get("devices_file"):
            path = Path(s["devices_file"]).with_name("vault.sqlite3")
            key = ("local", str(path))
            if key not in _stores:
                _stores[key] = Vault(LocalSQL(path, "app vault"))
        else:
            return None
    except ValueError as e:
        log.warning("app vault unavailable: %s", e)
        return None
    return _stores[key]


def device_of(ctx):
    """The badge this context serves: the device of its connection."""
    devices = {getattr(s, "device", None) for s in (ctx.get("sessions") or {}).values()} - {None, ""}
    return devices.pop() if len(devices) == 1 else None


_writes = set()


def keep(ctx, code):
    """Keep an app Jarvis installs. Written off the event loop: a Cloud write is a network request."""
    vault, device = store(ctx), device_of(ctx)
    if vault is None or not device or not _header(code):
        return None

    def write():
        try:
            vault.keep(device, code)
        except Exception as e:                                       # noqa: BLE001 (never the install's)
            log.warning("app vault: could not keep %s: %s", _sha(code)[:12], e)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        write()
        return None
    future = loop.run_in_executor(None, write)
    _writes.add(future)
    future.add_done_callback(_writes.discard)
    return future


def remember_ask(ctx, code, action, words, interaction, allow):
    """The wearer's ask that produced `code` (a Jarvis app) joins its intent. Off the event loop, like keep."""
    vault, device, header = store(ctx), device_of(ctx), _header(code)
    if vault is None or not device or not header:
        return None
    ask = {"action": action, "words": str(words or "")[:MAX_WORDS], "digest": _sha(code)}

    def write():
        try:
            vault.add_ask(device, header[1], header[2].strip(), interaction, allow, ask)
        except Exception as e:                                       # noqa: BLE001 (never the install's)
            log.warning("app vault: could not keep the ask for %s: %s", header[1][:8], e)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        write()
        return None
    future = loop.run_in_executor(None, write)
    _writes.add(future)
    future.add_done_callback(_writes.discard)
    return future


def intent(ctx, sess, app):
    """App `app`'s intent for this badge, or None (no vault, or an app from before intents were kept)."""
    vault, device = store(ctx), getattr(sess, "device", None) or device_of(ctx)
    if vault is None or not device:
        return None
    return vault.spec(device, app)


def as_request(spec):
    """An app's asks as one request for the writer: what it is, then each change, in order. An undo
    takes the ask before it back out, and an undo right after an undo (redo) puts it back."""
    kept, undone, last = [], [], None
    for a in spec.get("asks", []):
        if a.get("action") == "undo":
            if last == "undo" and undone:
                kept.append(undone.pop())
            elif kept:
                undone.append(kept.pop())
        elif a.get("words"):
            kept.append(a)
            undone.clear()
        last = a.get("action")
    lines = [f"{i}. ({a.get('action')}) {a['words']}" for i, a in enumerate(kept, 1)]
    return ("Write this app again from what the user asked for, in order (a later ask changes an earlier "
            "one):\n" + "\n".join(lines))


async def reconcile(sess, ctx):
    """Read the badge's Kept: keep the versions the vault lacks and mark the rest gone. Returns
    {digest: title} of what Kept lists, or None when it could not be read."""
    from . import grants
    from .scripts import install
    vault, device = store(ctx), getattr(sess, "device", None)
    if vault is None or not device or getattr(sess, "script_hash", None) is None:
        return None
    asked = time.time()
    reply = await install.revision_request(sess, ctx, "catalog")
    if not reply.get("ok") or not isinstance(reply.get("apps"), list):
        log.info("app vault: Kept unreadable: %s", reply.get("error"))
        return None
    reported = {a["revision"]: a["title"].strip() for a in reply["apps"]
                if isinstance(a, dict) and isinstance(a.get("revision"), str) and _DIGEST.fullmatch(a["revision"])
                and isinstance(a.get("title"), str)}
    known = {v["digest"] for v in await asyncio.to_thread(vault.versions, device)}
    for digest in reported.keys() - known:
        code = install.revision_source(ctx, sess, digest)
        if not code:
            answer = await install.revision_request(sess, ctx, "source", digest)
            source = answer.get("source")
            code = source if answer.get("ok") and isinstance(source, str) and _sha(source) == digest else None
        if code and _header(code):
            await asyncio.to_thread(vault.keep, device, code, asked)
        else:
            log.info("app vault: could not read %s from the badge", digest[:12])
    allow = {}
    for digest in reported:
        granted = grants.of_digest(ctx, digest)
        if granted is not None:
            allow[digest] = ",".join(grants.clean(granted))
    await asyncio.to_thread(vault.seen, device, reported, asked, allow)
    return reported


async def on_connect(sess, ctx):
    """After the connection's own sync: what the badge keeps goes into the vault."""
    from .scripts import install
    if getattr(sess, "files", None) is None:
        return                      # it keeps no files: no system shell, so no Kept to read
    try:
        await install.settled(sess)
        await reconcile(sess, ctx)
    except asyncio.CancelledError:
        raise
    except Exception as e:                                           # noqa: BLE001 (never the connection's)
        log.warning("app vault: could not record what the badge keeps: %s", e)


# ---------------------------------------------------------------- finding an app by its title
_FILLER = {"app", "apps", "application", "program", "the", "my", "a", "an", "back", "please"}
_CJK_FILLER = ("小程序", "应用", "程序", "软件", "那个", "我的", "的")
_CJK = re.compile(r"[㐀-鿿豈-﫿]+")


def _words(text):
    text = str(text or "").casefold()
    for filler in _CJK_FILLER:
        text = text.replace(filler, " ")
    return [w for w in re.findall(r"[^\W_]+", text) if w not in _FILLER]


def _pairs(text):
    return {run[i:i + 2] for run in _CJK.findall(text) for i in range(len(run) - 1)}


def score(query, title):
    """How well `title` answers `query`: 4 the same, 3 one contains the other, up to 2 for the share of
    the query's words (or Chinese character pairs) in the title; under 1 is no match."""
    q, t = _words(query), _words(title)
    qs, ts = "".join(q), "".join(t)
    if not qs or not ts:
        return 0
    if qs == ts:
        return 4
    if qs in ts or (len(ts) > 1 and ts in qs):
        return 3
    words = sum(w in ts for w in q) / len(q)
    pairs = _pairs(qs)
    shared = len(pairs & _pairs(ts)) / len(pairs) if pairs else 0
    return 2 * max(words, shared)


def apps_of(versions):
    """Versions grouped by app (newest version first), most recently active app first."""
    apps = {}
    for v in versions:
        apps.setdefault(v["app"], []).append(v)
    out = []
    for app, vs in apps.items():
        times = [t for v in vs for t in (v["first_seen"], v["last_seen_on_badge"], v["gone_at"]) if t]
        gone = [v["gone_at"] for v in vs if v["gone_at"]]
        out.append({"app": app, "title": vs[0]["title"], "versions": vs, "active": max(times),
                    "present": any(v["gone_at"] is None for v in vs), "gone_at": max(gone) if gone else None})
    return sorted(out, key=lambda a: a["active"], reverse=True)


def candidates(app):
    """The versions to bring back, best first: those on the badge when the app left it (not one replaced
    or refused earlier), newest first."""
    return [v for v in app["versions"] if v["gone_at"] == app["gone_at"]]


def _day(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def listing(apps, limit=20):
    out = []
    for a in apps[:limit]:
        if a["present"]:
            out.append({"title": a["title"], "status": "in Kept"})
        else:
            out.append({"title": a["title"], "status": "removed", "removed": _day(a["gone_at"]),
                        "restorable": True})
    return out


# ---------------------------------------------------------------- the app_restore tool
async def restore(hv, title="", caption=""):
    """app_restore: list the apps the vault keeps for this badge, or bring back the removed app whose
    title best matches `title`: it returns to Kept and opens, as a new app from Jarvis does."""
    from . import grants
    from .scripts import install, writer
    ctx, sess = hv.ctx, hv.sess
    if sess is None or getattr(sess, "script_hash", None) is None:
        return {"ok": False, "error": "no badge that runs apps is online"}
    vault, device = store(ctx), getattr(sess, "device", None)
    if vault is None or not device:
        return {"ok": False, "error": "This Jarvis keeps no copies of apps."}
    await install.settled(sess)
    try:
        reported = await reconcile(sess, ctx)
        apps = apps_of(await asyncio.to_thread(vault.versions, device))
    except OSError as e:
        return {"ok": False, "error": f"The app vault is unavailable: {e}"}
    if not str(title or "").strip():
        if not apps:
            return {"ok": True, "apps": [], "note": "Jarvis has no copies of apps from this badge yet."}
        note = "Removed apps can be brought back with app_restore and their title."
        if reported is None:
            note += " Kept could not be read just now, so what is in Kept may be out of date."
        return {"ok": True, "apps": listing(apps), "note": note}
    ranked = sorted(((score(title, a["title"]), a) for a in apps), key=lambda p: (p[0], p[1]["active"]), reverse=True)
    matches = [a for s, a in ranked if s >= 1]
    removed = [a for a in matches if not a["present"]]
    if not removed:
        if matches:
            return {"ok": True, "done": f"“{matches[0]['title']}” is already in Kept on the badge."}
        return {"ok": False, "error": f"No app Jarvis kept matches “{title}”.", "apps": listing(apps, 10)}
    if reported is None:
        return {"ok": False, "error": "Could not read Kept on the badge. Try again in a moment."}
    # Brought back only by its name (the same, or the one removed app containing the words): which app
    # words like "the medicine one" mean is the model's to judge, from the list.
    sure = [a for s, a in ranked if s >= 3 and not a["present"]]
    if len(sure) != 1:
        return {"ok": False, "error": "Which app? Pick the one the user's words mean from these (or ask them) and "
                                      "call again with its exact title.", "apps": listing(removed, 10)}
    app = sure[0]
    others = [a["title"] for a in removed if a is not app][:3]
    await writer.progress(sess, " ".join(str(caption).split())[:40])      # (the model's words, or none)
    try:
        err = "no readable copy"
        for version in candidates(app)[:3]:
            code = await asyncio.to_thread(vault.code, device, version["digest"])
            if not code or _sha(code) != version["digest"]:
                continue
            recorded = grants.recorded(ctx, code)
            allowed = recorded if recorded is not None else set(filter(None, (version["allow"] or "").split(",")))
            install.remember_revision(ctx, code)
            grants.set_program(ctx, code, allowed, "badge")
            target = (sess.script_hash, getattr(sess, "script_note", None))
            err = await install.try_on(sess, ctx, code, target=target, command="new@" + (target[0] or ""))
            if not err:
                await asyncio.to_thread(vault.present, device, version["digest"])
                result = {"ok": True, "done": f"“{app['title']}” is back in Kept and open on the badge "
                                              f"(removed {_day(app['gone_at'])}).",
                          "permissions": grants.clean(allowed)}
                if others:
                    result["also_matching"] = others
                return result
            if err == install.APP_CHANGED or "Could not save" in err:
                break                                    # the badge, not this version: an older one fares no better
    finally:
        await writer.progress(sess, "")
    why = f"The badge could not take “{app['title']}” back: {install.brief(err)}"
    if "Could not save" in err:
        why += " If it is still in Trash on the badge, take it out of Trash there."
    return {"ok": False, "error": why, "retryable": False}
