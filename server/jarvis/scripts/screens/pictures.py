"""Pictures: shapes on the round screen (badge_show's and a data app's picture), checked for the badge.
"""

from .text import _num, _text, color_of

# ---------------------------------------------------------------- pictures: shapes on the round screen
SHAPES = 80                         # shapes in a picture
POINTS = 1200                       # numbers in all its polys and paths together
SHAPE_FIELDS = {                    # type: {field: (lo, hi)}; color, fill, text and align are checked apart
    "circle": {"x": (-40, 400), "y": (-40, 400), "r": (1, 200), "width": (1, 40)},
    "rect": {"x": (-40, 400), "y": (-40, 400), "w": (1, 440), "h": (1, 440), "radius": (0, 220)},
    "line": {"x1": (-40, 400), "y1": (-40, 400), "x2": (-40, 400), "y2": (-40, 400), "width": (1, 40)},
    "arc": {"x": (-40, 400), "y": (-40, 400), "r": (1, 200), "from": (-720, 720), "to": (-720, 720), "width": (1, 40)},
    "poly": {}, "path": {"width": (1, 40)},
    "label": {"x": (-40, 400), "y": (-40, 400), "size": (8, 160)},
}
NEEDED = {"circle": ("x", "y", "r"), "rect": ("x", "y", "w", "h"), "line": ("x1", "y1", "x2", "y2"),
          "arc": ("x", "y", "r"), "poly": (), "path": (), "label": ("x", "y")}


def shapes_of(shapes):
    """A picture's shapes, checked and normalized for the badge (raises ValueError naming the shape)."""
    if not isinstance(shapes, list) or not 1 <= len(shapes) <= SHAPES:
        raise ValueError(f"a picture is a list of 1 to {SHAPES} shapes")
    out, points = [], 0
    for i, s in enumerate(shapes, 1):
        kind = s.get("type") if isinstance(s, dict) else None
        if kind not in SHAPE_FIELDS:
            raise ValueError(f"shape {i}: type is one of {', '.join(SHAPE_FIELDS)}")
        d = {"type": kind}
        takes = {"type", "color", *SHAPE_FIELDS[kind], *NEEDED[kind]} | (
            {"points"} if kind in ("poly", "path") else {"text", "align"} if kind == "label" else
            {"fill"} if kind == "circle" else set())
        extra = sorted(set(s) - takes)
        if extra:
            raise ValueError(f"shape {i} ({kind}) does not take {', '.join(extra)}: it takes {', '.join(sorted(takes))}")
        for key in NEEDED[kind]:
            if s.get(key) is None:
                raise ValueError(f"shape {i} ({kind}) needs {', '.join(NEEDED[kind])}")
        for key, (lo, hi) in SHAPE_FIELDS[kind].items():
            if s.get(key) is not None:
                d[key] = round(_num(s[key], f"shape {i} ({kind}): {key}", lo, hi))
        if kind in ("poly", "path"):
            p = s.get("points")
            least = 6 if kind == "poly" else 4
            if (not isinstance(p, list) or len(p) % 2 or not least <= len(p) <= 256
                    or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not -40 <= x <= 400 for x in p)):
                raise ValueError(f"shape {i} ({kind}): points is [x1, y1, x2, y2, ...], {least // 2} to 128 points "
                                 "from -40 to 400")
            d["points"] = [round(x) for x in p]
            points += len(p)
        if kind == "label":
            d["text"] = _text(s.get("text"), f"shape {i} (label)", 40)
            if s.get("align") is not None:
                if s["align"] not in ("left", "center", "right"):
                    raise ValueError(f"shape {i}: align is left, center or right")
                d["align"] = s["align"]
        if s.get("color") is not None:
            d["color"] = color_of(s["color"], f"shape {i}")
        if kind == "circle" and s.get("fill") is not None:
            d["fill"] = s["fill"] in (True, "true")
        out.append(d)
    if points > POINTS:
        raise ValueError(f"a picture's polys and paths have at most {POINTS // 2} points together")
    return out
