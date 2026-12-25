"""The badge as Jarvis's tools see it: its connection (sess), Jarvis's context (ctx), what it can do
(caps: what its hello reported, and "script" when it runs Lua scripts) and its state (battery...).
The context and connection belong to the badge receiving the tool call."""


# The languages the badge's system UI speaks (badge_scripts/lib/lang.lua's codes), as the model is told.
LANGUAGES = {"en": "English", "zh": "Simplified Chinese (简体中文)", "zh_tw": "Traditional Chinese (繁體中文)",
             "ja": "Japanese (日本語)", "ko": "Korean (한국어)", "es": "Spanish (Español)", "fr": "French (Français)",
             "de": "German (Deutsch)", "pt": "Portuguese (Português)", "it": "Italian (Italiano)"}


def set_language(ctx, sess, code):
    """The language the wearer chose in the badge's Settings (the shell says it as it starts and on
    coming online): kept for this badge's workspace."""
    if code in LANGUAGES:
        ctx["language"] = code


class Badge:
    def __init__(self, ctx, sess):
        self.ctx = ctx
        self.sess = sess
        self.turn_messages = []
        self.made = None            # {fresh, hash}: a tool of this turn put that app on the screen (eyes.py looks)

    @property
    def caps(self):
        out = set(self.sess.caps)
        if getattr(self.sess, "script_hash", None) is not None:
            out.add("script")                          # it runs Lua scripts (scripts.program)
        return out

    @property
    def language(self):
        """The badge's language as the model is told ("English", "Chinese (简体中文)")."""
        return LANGUAGES[self.ctx.get("language") or "en"]

    @property
    def state(self):
        return self.sess.state
