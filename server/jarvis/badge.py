"""The badge as Jarvis's tools see it: its connection (sess), Jarvis's context (ctx), what it can do
(caps: what its hello reported, and "script" when it runs Lua scripts) and its state (battery...).
The context and connection belong to the badge receiving the tool call."""


class Badge:
    def __init__(self, ctx, sess):
        self.ctx = ctx
        self.sess = sess
        self.turn_messages = []

    @property
    def caps(self):
        out = set(self.sess.caps)
        if getattr(self.sess, "script_hash", None) is not None:
            out.add("script")                          # it runs Lua scripts (scripts.program)
        return out

    @property
    def state(self):
        return self.sess.state

    async def call(self, name, args, timeout=6.0):
        return await self.sess.call(name, args, timeout=timeout)
