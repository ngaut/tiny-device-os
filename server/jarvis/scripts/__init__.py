"""Lua apps for the badge: new behaviour without new firmware.

Every app Jarvis puts on the badge is a Kept app (badge_scripts/DESIGN.md, "Apps on the badge"): its
code starts with "-- jarvis-app <id> <title>", and the badge keeps it in its catalog beside the apps
imported over USB. Jarvis sends it as a signed `script` message (auth.script_sig) named new@<hash>
(a new app), edit@<hash> (the open app, in place) or reset@<hash> (back Home), where <hash> is the
app open now, so Jarvis only ever changes what the wearer sees; the badge answers script_status.
Jarvis never starts an app on connect: the badge starts the Jarvis app that ran last itself. Every
version Jarvis installed is kept in <scripts_dir>/.revisions/ and the vault (vault.py).

The admin API (local-only, like the rest of /api):
    POST /api/script      {"code": "...", "allow"?: [...], "title"?: "..."}  install it as a Jarvis
                          app (a header is added when it has none); pushing again while it is open
                          edits it in place. "code": "" goes Home. A refusal is 422 with the
                          badge's error (the badge keeps running what it ran).
    POST /api/script-msg  {"data": {...}}  to on("message")
    GET  /api/scripts     what the badge runs, and recent script events

Jarvis writes apps too (program(), the badge_program tool): the user asks for a behaviour, the
LLM writes the Lua with the API reference below, the badge checks it by loading it, and an error
goes back to the LLM to fix.

Modules: install (what the badge keeps and runs), prompts (what the writer is told), writer
(lint and the generation loop), runtime (what a running app asks of Jarvis) and widgets
(badge_show and badge_ask). What Jarvis and the tests use is re-exported here; patch a name where it is defined
(scripts.install.try_on), since the modules call each other through their module.
"""
from ..zones import ZONES  # noqa: F401
from .. import protocol as P, grants  # noqa: F401
from . import install  # noqa: F401
from .install import (  # noqa: F401
    APP_CHANGED,
    APP_HEADER,
    MAX_CODE,
    MAX_FILE,
    APP_UI,
    SYSTEM_UI,
    activity,
    check,
    handle,
    libs,
    app_dir,
    install_app,
    push,
    remember_revision,
    revision_request,
    revision_source,
    settled,
    setup,
    sha,
    sync,
    sync_files,
    try_on,
)
from . import prompts  # noqa: F401
from .prompts import (  # noqa: F401
    EXAMPLES,
    GEN_MARK,
    GEN_SYSTEM,
    GROUP_EXAMPLE,
    MOTION_EXAMPLE,
    PERMISSION_API,
    STORE_GUIDE,
    gen_system,
)
from . import making, writer  # noqa: F401
from .writer import (  # noqa: F401
    ANSWERS,
    LOCAL_APP_ACTIVE,
    _code_of,
    _target,
    _what,
    lint,
    program,
    write,
    program_libraries,
)
from . import runtime  # noqa: F401
from .runtime import (  # noqa: F401
    _address_ok,
    _do,
    _public,
    answer_call,
    command_schemas,
    fetch,
    invoke,
    speak,
)
from . import screens, widgets  # noqa: F401
from .screens import BADGE_GLYPHS  # noqa: F401
from .widgets import (  # noqa: F401
    Asking,
    ask,
    show,
    widget_status,
)
