"""Real answers for the check's fetch (badge_scripts/lib/check.lua, badge_scripts/DESIGN.md "The check").

The check answered every fetch with {}, so an app was judged only on its empty screen: a weather app
passed with every reading on its data screen cut short, and a crash planted there passed too. Now
Jarvis keeps, per badge, what the last few URLs answered. While it tries on an app that fetches, the
badge has them as the library `samples` (url -> the value an app's fx.fetch gets, false for none), and
the check stops at a URL it lacks with "ux-sample: <url>"; try_on fetches it (no model call, the app's
own request) and tries again. The last round adds "*" = false (the rest answer {}), and the library
goes when the install ends: an install from Kept on the badge, or an older Jarvis, answers {} as before."""
import logging
import math
import re

log = logging.getLogger("jarvis.scripts")

NAME = "samples"
ROUNDS = 4                  # URLs learned per install at most; then the rest answer {}
KEEP = 4                    # URLs kept per badge
LIMIT = 12 * 1024           # bytes of the library: the check loads it into the app's 512 KiB with the app
KEY = 230                   # check.lua keys a URL by its first 230 bytes (the badge passes 255 of a refusal)
_WANTED = re.compile(r"ux-sample: (\S+)")


def fetches(code):
    """Whether the app may call fx.fetch (then the check may ask for samples)."""
    return bool(code) and ".fetch(" in code


def wanted(err):
    """The URL the check asked a sample for, or None."""
    m = _WANTED.search(err or "")
    return m[1] if m else None


def _trim(v, items, text):
    if isinstance(v, str):
        return v[:text]
    if isinstance(v, list):
        return [_trim(x, items, text) for x in v[:items]]
    if isinstance(v, dict):
        return {str(k): _trim(x, items, text) for k, x in v.items()}
    return v


def _lua(v):
    if v is None:
        return "nil"
    if v is True or v is False:
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v) if math.isfinite(v) else "0"
    if isinstance(v, str):
        out = bytearray(b'"')
        for ch in v.encode():
            if ch in (34, 92):
                out += b"\\" + bytes([ch])
            elif 32 <= ch < 127 or ch >= 128:
                out.append(ch)
            else:
                out += b"\\%03d" % ch
        return (out + b'"').decode()
    if isinstance(v, list):
        return "{" + ",".join(_lua(x) for x in v) + "}"
    if isinstance(v, dict):
        return "{" + ",".join(f"[{_lua(k)}]={_lua(x)}" for k, x in v.items() if x is not None) + "}"
    return "nil"


def source(answers, last=False):
    """The library: `return {[url] = answer, ...}` ("*" = false on the last round), trimmed to LIMIT
    (long lists and texts first, then the oldest URLs)."""
    rest = ',["*"]=false' if last else ""
    for items, text in ((48, 300), (16, 120), (6, 60)):
        body = "return {" + ",".join(f"[{_lua(u)}]={_lua(_trim(v, items, text))}" for u, v in answers.items()) + rest + "}"
        if len(body.encode()) <= LIMIT:
            return body.encode()
    if len(answers) > 1:
        return source(dict(list(answers.items())[1:]), last)
    return ("return {" + rest.lstrip(",") + "}").encode()


def files(sess):
    """{name: bytes}: the library while an install is tried on (samples_on), else none (install.sync_files)."""
    if not getattr(sess, "samples_on", False):
        return {}
    return {NAME: source(sess.samples, getattr(sess, "samples_last", False))}


async def learn(sess, ctx, url):
    """Fetch url as the app would and keep its answer (false when it cannot be fetched, or the URL
    reached the check cut to KEY bytes)."""
    from . import runtime
    value = False
    if len(url) < KEY and ctx["cfg"].get("scripts", {}).get("fetch", True):
        try:
            r = await runtime.fetch(ctx, url)
            if int(r.get("status") or 200) < 400:          # (an HTTP error reaches the app as a failure)
                value = r["json"] if "json" in r else r.get("body", False)
        except ValueError as e:
            log.info("badge: no sample for the check: %s", e)
    answers = sess.samples
    answers.pop(url, None)
    answers[url] = value
    while len(answers) > KEEP:
        answers.pop(next(iter(answers)))
    log.info("badge: check sample for %s (%s)", url[:80], type(value).__name__)

