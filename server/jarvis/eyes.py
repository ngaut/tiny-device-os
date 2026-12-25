"""Jarvis's look at an app it wrote: the badge's own picture of what the app shows now.

The model wrote apps blind and then told the wearer what was on the screen from what it had meant to
draw ("the logo is centred now" over a screen that showed nothing; "What changed?" "I can't honestly
say"). The badge answers the signed read named screen (abi/kernel.toml: the running app's own layer
at half size; never the shell's layer, whose panels show the wearer's networks and settings), and the
model gets that picture where it speaks of the app: in the turn that tells the wearer a background
app is finished (scripts/making.py, through inbox.py), and in the turn that made or changed a data
app, right after the tool that did (turn.py). It goes with that turn's model calls only: the
conversation keeps the words, not the pixels, so no later turn pays for it. A model service that
refuses pictures gets the words alone (backends.py).

A picture shows what the app holds, so it follows the rule for reading an app's data (grants.readable).
Jarvis looks only at the app this turn is about (the one it made, by its hash: never whatever app the
wearer opened meanwhile), and then at an app made just now, which holds nothing of the wearer's yet, or
one whose code keeps nothing (it never touches its store: a logo, an animation). An app that keeps data
and was changed, and any app that reads the memory apps share (fx.recall: a new app can show what
another remembered), is looked at only where the wearer let Jarvis read it; otherwise the turn says
what the writer reported, as before.

No picture is no failure: no app on the screen (the wearer went Home), a badge whose firmware does not
know the read, a slow link. The turn then says what the writer reported.
"""
import asyncio
import base64
import io
import logging
import re

log = logging.getLogger("jarvis.eyes")

SETTLE = 1.0                # seconds an app runs before the look: past its first frame
WAIT = 8.0                  # seconds for the badge's answer (about 90 KB): then the turn goes without
SHOWN = 360                 # the picture's side as the model gets it (the badge sends half the screen's 360)
# What the turn's words say of the picture; the model decides what to tell. SEEN: the turn that tells of a
# finished background app starts nothing (grants.KINDS result), so a bad screen is offered, never
# rewritten by itself. NOW: the turn that just made the app can still change it.
SEEN = (" (The picture is that app's screen on the badge right now. Say what it shows, not what was meant. "
        "If it plainly is not what they asked for, as nothing to see, words cut off or too small to read, "
        "say so in a few words and offer to fix it.)")
NOW = ("(The picture is the app's screen on the badge right now, as the user sees it. Say what it shows, not "
       "what was meant. If it plainly is not what they asked for, as nothing to see, words cut off, or smaller "
       "than they asked, change it now, once, or say what is wrong.)")
MOST = 2                    # looks in one turn: what it made, and its one fix
STORE = re.compile(r"\bstore\b|\bScreen\.app\b")     # code that keeps data of its own (its store; a data app's state)
SHARED = re.compile(r"\brecall\b")                   # code that reads the memory all apps share (fx.recall)


def png(screen):
    """The badge's {w, h, rgb565} as PNG bytes, SHOWN a side; ValueError when it is not that."""
    from PIL import Image
    w, h = screen.get("w"), screen.get("h")
    if not (isinstance(w, int) and isinstance(h, int) and 16 <= w <= 360 and 16 <= h <= 360):
        raise ValueError("no size")
    raw = base64.b64decode(screen.get("rgb565") or "", validate=True)
    if len(raw) != w * h * 2:
        raise ValueError(f"{len(raw)} bytes for {w} x {h}")
    rgb = bytearray(w * h * 3)
    for i in range(w * h):
        v = raw[2 * i] | raw[2 * i + 1] << 8
        r, g, b = v >> 11, v >> 5 & 63, v & 31
        rgb[3 * i:3 * i + 3] = (r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2)
    img = Image.frombytes("RGB", (w, h), bytes(rgb)).resize((SHOWN, SHOWN), Image.BICUBIC)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


async def app_screen(sess, ctx):
    """What the running app shows now, as PNG bytes; None when there is no picture to have."""
    from .badge import Badge
    from .scripts import install
    if "script" not in Badge(ctx, sess).caps:                        # (a badge that runs no apps)
        return None
    # The read goes on past WAIT (it keeps the install lock until the badge has answered): a request
    # dropped half way left the badge still sending, and it refused the next install as "storage busy".
    read = asyncio.ensure_future(install.revision_request(sess, ctx, "screen"))
    ctx.setdefault("looks", set()).add(read)
    read.add_done_callback(lambda t: (ctx["looks"].discard(t), t.cancelled() or t.exception()))
    try:
        answer = await asyncio.wait_for(asyncio.shield(read), WAIT)
    except Exception as e:                                           # noqa: BLE001 (the link, the lock, too slow)
        log.info("no look at the app: %r", e)
        return None
    if not answer.get("ok") or not isinstance(answer.get("screen"), dict):
        log.info("no look at the app: %s", answer.get("error") or "the badge sent no picture")
        return None
    try:
        return await asyncio.get_running_loop().run_in_executor(None, png, answer["screen"])
    except Exception as e:                                           # noqa: BLE001 (not a picture)
        log.warning("the badge's picture of the app could not be read: %s", e)
        return None


def allowed(ctx, sess, fresh, made=None):
    """Why Jarvis may not look at the app on the screen, or None when it may. made: the hash of the app
    the turn is about (another app on the screen is never looked at); fresh: it was made just now."""
    from . import grants, usage
    from .scripts import install
    digest = getattr(sess, "script_hash", None)
    if not digest:
        return "no app is on the screen"
    if made and digest != made:
        return "another app is on the screen"
    source = install.revision_source(ctx, sess, digest)
    kept = not source or SHARED.search(source) or (not fresh and STORE.search(source))
    if kept and not grants.readable(ctx, usage._key(ctx, getattr(sess, "device", None), digest)):
        return "it holds what the wearer has not let Jarvis read"
    return None


async def look(sess, ctx, fresh=False, made=None, note=SEEN, settle=None):
    """app_screen once the app has run a moment, for a turn (turn.run_turn's picture): {url: the PNG as
    a data URL, note: what the turn's words say of it}; None without one, or when Jarvis may not look.
    Never raises: a look that fails is a turn without a picture."""
    def refused():
        try:
            return allowed(ctx, sess, fresh, made)
        except Exception as e:                                       # noqa: BLE001 (the vault, the grants file)
            return f"it could not be checked ({e!r})"
    why = refused()
    if not why:
        await asyncio.sleep(SETTLE if settle is None else settle)
        data = await app_screen(sess, ctx)
        why = refused() or (None if data else "")                    # (the wearer may have opened another meanwhile)
    if why is not None:
        if why:
            log.info("no look at the app: %s", why)
        return None
    log.info("looked at the app on the badge (%d KB)", round(len(data) / 1024))
    return {"url": "data:image/png;base64," + base64.b64encode(data).decode(), "note": note}
