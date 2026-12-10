"""Lua scripts for the badge: new behaviour without new firmware.

The badge runs at most one script (firmware/common/badge_script, PROTOCOL.md "script"). It is a file
on this machine:

    <server.scripts_dir>/badge.lua        e.g. badge_scripts/badge.lua

When a badge connects, its hello names the SHA-256 of the script it keeps
("" for none); if a readable, nonblank server copy differs, the
file is sent, signed with the badge's key over this connection's nonces (auth.script_sig), and the
badge answers script_status. A badge whose hello has no "script" field runs no scripts and is
left alone.

The admin API (local-only, like the rest of /api):
    POST /api/script      {"code": "..."}  save + push now
                          ("code": "" removes the script). When the online badge refuses it, the
                          previous file is put back (the badge keeps running the previous script)
                          and the answer is 422 with the badge's error.
    POST /api/script-msg  {"data": {...}}  to on("message")
    GET  /api/scripts     the file, what the badge runs, and recent script events

Jarvis writes scripts too (program(), the badge_program tool): the user asks for a behaviour,
the local LLM writes the Lua with the API reference below, the badge checks it by loading it, and
an error goes back to the LLM to fix (twice at most). Only a script the badge took is saved; the
one before it is kept in <dir>/.history/.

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
    LOCAL_NOTES,
    MAX_CODE,
    MAX_FILE,
    MAX_FILES,
    MAX_MSG,
    SHELL,
    SHELL_CALL_BASE,
    SHELL_ONLY,
    STATUS_WAIT,
    SYSTEM_UI,
    _FILE,
    _NAME,
    _dir,
    _events,
    _known,
    _sessions,
    _write,
    activity,
    check,
    handle,
    libs,
    path_for,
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
    wanted,
)
from . import prompts  # noqa: F401
from .prompts import (  # noqa: F401
    DISPLAY_GUIDE,
    FRAME_EXAMPLE,
    GEN_MARK,
    GEN_SYSTEM,
    LIBRARY_GUIDES,
    LIVE_PICKER_EXAMPLE,
    LIVE_PICKER_GUIDE,
    MOODS,
    MOTION_DISPLAY_EXAMPLE,
    PERMISSION_API,
    PICKER_GUIDE,
    STACK_EXAMPLE,
    STACK_GUIDE,
    STORE_GUIDE,
    _zoned,
    gen_system,
)
from . import writer  # noqa: F401
from .writer import (  # noqa: F401
    GEN_TEMPERATURES,
    GEN_TRIES,
    LAYOUT,
    LENIENT,
    LOCAL_APP_ACTIVE,
    MIN_GAP,
    MIN_TAP,
    PERM_TEXT,
    _CONTROL,
    _LUA,
    _NEEDS,
    _SCREEN_CALL,
    _USE,
    _arguments,
    _code_of,
    _perm_note,
    _small_control,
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
