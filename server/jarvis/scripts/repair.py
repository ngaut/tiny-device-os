"""When an app Jarvis wrote crashes on the badge, Jarvis says so and offers to fix it.

The badge reports a running app's error (script_error) and Jarvis kept it only for a later edit the
wearer asked for ("it doesn't work"): nothing told the wearer the app had broken, and nothing offered
to mend it. Now the first error of a Jarvis app's revision asks on the badge, "<app> crashed. Fix it?";
"Fix it" has the writer edit that revision with the error named (the model runs only on that tap),
and a card says how it went. One offer a revision, never during a turn or another question."""
import asyncio
import logging
import re

log = logging.getLogger("jarvis.scripts")

FIX_REQUEST = ("Fix the error this app reported while it ran on the badge, and keep everything else as it is. "
               "The error: {error}")


def _title(ctx, sess, digest):
    from .install import APP_HEADER, revision_source
    header = APP_HEADER.match(revision_source(ctx, sess, digest) or "")
    return header[2].strip() if header else ""


def _question(title):
    """The question and its options, in the app's language (its title's), within badge_ask's limits."""
    if re.search(r"[一-鿿]", title):
        short = re.split(r"[：:，,。.！!？?\s]", title)[0][:8] or "应用"
        return f"{short}出错了，修复吗？", ["修复", "以后再说"]
    return "This app crashed. Fix it?", ["Fix it", "Not now"]


def crashed(sess, ctx, error):
    """A running app's error (install.handle): offer the fix once for a Jarvis app's revision."""
    digest = getattr(sess, "script_hash", None)
    if getattr(sess, "script_note", None) != "generated" or not digest:
        return None                                   # (not an app Jarvis wrote: nothing to edit)
    offered = getattr(sess, "fix_offered", None)
    if offered is None:
        offered = sess.fix_offered = set()
    turn = getattr(sess, "turn_task", None)
    if digest in offered or getattr(sess, "asking", None) or (turn is not None and not turn.done()):
        return None
    offered.add(digest)
    task = asyncio.get_running_loop().create_task(offer(sess, ctx, digest, str(error)))
    ctx.setdefault("script_tasks", set()).add(task)
    task.add_done_callback(ctx["script_tasks"].discard)
    return task


async def offer(sess, ctx, digest, error):
    from ..badge import Badge
    from . import install, screens, widgets, writer
    title = _title(ctx, sess, digest)
    question, options = _question(title)
    hv = Badge(ctx, sess)
    hv.app_at_request = (digest, "generated")         # the revision that broke, even if left meanwhile
    answer = await widgets.ask(hv, {"questions": [{"question": question, "options": options,
                                                   "recommended": options[0]}]})
    answers = answer.get("answers") or []
    if not answers or answers[0].get("picked") != [options[0]]:
        log.info("badge: fix of %s declined", digest[:12])
        return {"fixed": False}
    log.info("badge: fixing %s after its error", digest[:12])
    result = await writer.program(hv, FIX_REQUEST.format(error=install.brief(error)[:400]), action="edit")
    zh = options[0] == "修复"
    ok = bool(result.get("ok"))
    text = (("修好了" if zh else "Fixed") if ok else
            (("没能修好：" if zh else "Could not fix it: ") + str(result.get("error") or "")[:200]))
    await widgets.show(hv, {"title": screens.clip(title or ("应用" if zh else "App"), 22),
                            "rows": [{"text": screens.clip(text, screens.TEXT)}]}, keep=False)
    return {"fixed": ok, "result": result}
