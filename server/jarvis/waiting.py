"""Words waiting for the rest of them: the wearer paused mid-request, and what they say next is the rest.

Two ways in (turn.py): the model answered a turn only [wait] (they had not finished: the badge listens
on), or the wearer went on speaking while Jarvis still decided (the badge's go-on window, wake_go_on.h),
which cut a turn that had said and done nothing; its words wait, or its audio when it was cut while
being transcribed. The wearer's next turn within KEEP_S takes them: the rest joins them, and when the
rest is a cough (nothing transcribed) they are answered alone, never dropped.

Only a turn started within GO_ON_S of the last one's end is words going on (gateway.py): a later start,
by the key or the name, is a new request, and the one it interrupts is never joined to it.
"""
import time

KEEP_S = 20                 # seconds words wait for the rest of them
GO_ON_S = 3.5               # a start this soon after the last turn ended may be its words going on
                            # (wake_go_on.h: speech begun within 2.5 s of the pause, lasting 240 ms, then
                            # the round trip)


class Waiting:
    def __init__(self):
        self.text = self.pcm = None
        self.at = self.ended_at = 0.0
        self.cutting = False        # a start that goes on is cancelling the turn now (its words wait)

    def keep(self, text=None, pcm=None):
        """These words (or, cut before their transcript, this audio) wait for the rest."""
        self.text, self.pcm = text or None, None if text else pcm
        self.at = time.monotonic()

    def any(self):
        return bool(self.text or self.pcm) and time.monotonic() - self.at < KEEP_S

    def take(self):
        """(text, pcm) of the words waiting, or None; they wait no more."""
        got = (self.text, self.pcm) if self.any() else None
        self.text = self.pcm = None
        return got

    def ended(self):
        """A turn's recording ended: the pause the next words may go on from."""
        self.ended_at = time.monotonic()

    def goes_on(self):
        return time.monotonic() - self.ended_at < GO_ON_S


def of(sess):
    """The session's waiting words (made when first asked)."""
    w = getattr(sess, "waiting", None)
    if w is None:
        w = Waiting()
        sess.waiting = w
    return w
