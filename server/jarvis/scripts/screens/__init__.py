"""Jarvis's screens (badge_show) and data apps (badge_app): what the model wants on the badge, as data
in ui.lua's own words, never code. A screen is a page of rows (a title, text, a big value, stats, a
list, a ring, a bar, a chart, dots, a countdown) or a picture (shapes on the whole round screen). A data
app is a screen with state: {expressions} in its texts, buttons, checklists and choices that change the
state, rows shown only if an expression holds, and names back to their start each day. Every field is
checked here; badge_scripts/lib/screen.lua draws them, in the shell for a screen and inside each data
app (app_code writes the library into the app), so the model changes an app by changing its data.
"""

# (one package of modules, in screen.lua's order: text, pictures, expressions, rows, stored state, apps;
# every name as the one module had it, so callers import screens as before)
from .text import (  # noqa: F401
    BADGE_GLYPHS, RGB, _num, _text, clip, color_of, undrawable, units)
from .pictures import (  # noqa: F401
    NEEDED, POINTS, SHAPES, SHAPE_FIELDS, shapes_of)
from .expressions import (  # noqa: F401
    FUNCS, LATER, WORDS, _ARITH, _CMP, _FN, _TOKEN, _ago, _clock, _eq, _n, _names, evaluate, expr_names, fill, parse, text_of)
from .rows import (  # noqa: F401
    LOG_BYTES, LOG_MOST, APP_ROWS, APP_TAKES, BACK, GAP, KINDS, LINE, LIST, LIST_MOST, LOG_TEXT, NAME, PAGES, ROOM, ROWS, SHOWN, SOUNDS, TAKES, TEXT, _Rules, _head, _lines, _ops, all_rows, derived, item_of, row_of, screen_of)
from .stored import (  # noqa: F401
    _decoded, _minutes_since, log_entries, runs, state_of)
from .apps import (  # noqa: F401
    LUA_WORDS, MARK, _page_rows, app_code, app_of, countdown, definition_of, describe, lua, voice_ops)
