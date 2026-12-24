"""Jarvis's inbox: what it should hear of that nobody said to it, each as a turn of its own.

Things happen while the wearer is not asking: an app Jarvis was writing in the background is ready or
did not work (scripts/making.py), an app it wrote crashed (scripts/repair.py). Whoever notices posts it
here, as words for the model with what kind of turn it is (grants.KINDS); the inbox starts that turn
when the badge is free: online, nobody talking, no turn running, no question on the screen. So there is
one rule for when Jarvis may start speaking unasked, and the model decides what to say of each thing.

An item waits at most its `keep` seconds (the moment has passed after that: it stays in the event
stream, which the next turn's status note reads); the oldest goes first, one a turn. Kept in memory
only: what waited when Jarvis stopped is in the event stream's log, not said later.
"""
import asyncio
import collections
import logging
import time

log = logging.getLogger("jarvis.inbox")

KEEP = 10 * 60              # seconds an item waits for the badge to be free, unless it says otherwise
MOST = 16                   # items waiting; the oldest gives way


def _items(ctx):
    if "inbox" not in ctx:
        ctx["inbox"] = collections.deque(maxlen=MOST)
    return ctx["inbox"]


def post(ctx, text, *, origin="event", what="", keep=KEEP, app_at_request=None):
    """Jarvis should hear `text` (words for the model, a turn of kind `origin`) once the badge is free.
    what: a few words for the log. Tried at once; the loop (standing.loop) tries again every second."""
    _items(ctx).append({"text": text, "origin": origin, "what": what or text[:60], "until": time.time() + keep,
                        "app_at_request": app_at_request})
    log.info("inbox: %s", what or text[:60])
    task = asyncio.get_running_loop().create_task(tick(ctx))
    ctx.setdefault("inbox_tasks", set()).add(task)
    task.add_done_callback(ctx["inbox_tasks"].discard)


def free(sess):
    """Whether a turn nobody asked for may start on this badge now."""
    turn = getattr(sess, "turn_task", None)
    return not (sess.ws.closed or sess.listening or getattr(sess, "asking", None)
                or (turn is not None and not turn.done()))


async def tick(ctx):
    """Start the turn of the oldest item still worth saying, if the badge is free. True when one started."""
    items = ctx.get("inbox")
    if not items:
        return False
    now = time.time()
    while items and items[0]["until"] < now:
        log.info("inbox: not said in time: %s", items.popleft()["what"])
    if not items:
        return False
    from . import standing
    sess = standing.badge(ctx)
    if sess is None or not free(sess):
        return False
    item = items.popleft()
    from .gateway import start_turn
    log.info("inbox: Jarvis hears: %s", item["what"])
    await start_turn(sess, ctx, text=item["text"], origin=item["origin"], app_at_request=item["app_at_request"])
    return True
