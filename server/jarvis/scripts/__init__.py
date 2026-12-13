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
(badge_show and badge_ask). Everything is re-exported here; patch a name where it is defined
(scripts.install.try_on), since the modules call each other through their module.
"""
from ..zones import ZONES  # noqa: F401
from .. import protocol as P, grants, conversation, auth  # noqa: F401
from . import install  # noqa: F401
from .install import (  # noqa: F401
    APP_CHANGED,
    APP_HEADER,
    MAX_CODE,
    MAX_FILE,
    MAX_FILES,
    MAX_MSG,
    SHELL,
    SHELL_CALL_BASE,
    APP_UI,
    STATUS_WAIT,
    SYSTEM_UI,
    _FILE,
    _NAME,
    _dir,
    _events,
    _known,
    _sessions,
    activity,
    check,
    handle,
    libs,
    app_dir,
    as_app,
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
    transfer_wait,
    try_on,
)
from . import prompts  # noqa: F401
from .prompts import (  # noqa: F401
    BACKGROUND_EXAMPLE,
    BOARD_EXAMPLE,
    EXAMPLES,
    FRAME_EXAMPLE,
    GEN_MARK,
    GEN_SYSTEM,
    GROUP_EXAMPLE,
    LIBRARY_GUIDES,
    MOTION_EXAMPLE,
    PAGE_EXAMPLE,
    PERMISSION_API,
    STORE_GUIDE,
    _zoned,
    gen_system,
)
from . import writer  # noqa: F401
from .writer import (  # noqa: F401
    GEN_TEMPERATURES,
    GEN_TRIES,
    LOCAL_APP_ACTIVE,
    LOOKS,
    PERM_TEXT,
    _LUA,
    _NEEDS,
    _USE,
    _code_of,
    _perm_note,
    _target,
    _what,
    language_note,
    lint,
    program,
    program_blocked,
    program_dialogue,
    program_libraries,
    spoken_language,
)
from . import runtime  # noqa: F401
from .runtime import (  # noqa: F401
    ASK_ANSWER,
    ASK_PROMPT,
    ASK_SYSTEM,
    CMD_PREFIX,
    FETCH_BODY,
    FETCH_BYTES,
    IMAGE_BYTES,
    IMAGE_PIXELS,
    INVOKE_WAIT,
    JSON_DEPTH,
    MEMORY_BYTES,
    MEMORY_KEYS,
    PICTURE,
    RATES,
    SCRIPT_TOOLS,
    _address_ok,
    _brief,
    _command_nodes,
    _cut,
    _depth,
    _do,
    _get_public,
    _image_bytes,
    _invoke_ids,
    _memory,
    _memory_path,
    _public,
    _public_resolver,
    _rate_ok,
    answer_call,
    command_schemas,
    fetch,
    invoke,
    picture,
    speak,
)
from . import widgets  # noqa: F401
from .widgets import (  # noqa: F401
    ASK_WAIT,
    Asking,
    BADGE_GLYPHS,
    COLORS,
    SHELL_WAIT,
    WIDGETS,
    _home_node,
    _num,
    _shell_ready,
    _units,
    _widget_ids,
    ask,
    questions_of,
    reshow,
    show,
    undrawable,
    widget_of,
    widget_status,
)
