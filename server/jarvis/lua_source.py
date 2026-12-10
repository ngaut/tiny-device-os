"""Lua source as the badge keeps it. No dependencies: the USB tools import it too."""


def compact(src: bytes) -> bytes:
    """A library as the badge keeps it: comment lines blanked and indentation dropped, line for line
    (so an error's line number still points at the source), outside long strings. Saves a tenth or
    more of a library's size on the badge."""
    out, in_long = [], False
    for line in src.decode("utf-8").split("\n"):
        if in_long:
            out.append(line)
            in_long = "]]" not in line
            continue
        s = line.lstrip(" \t")
        if s.startswith("--") and not s.startswith("--["):
            out.append("")
            continue
        out.append(s)
        i = s.find("[[")
        if i >= 0 and "]]" not in s[i:]:
            in_long = True
    return "\n".join(out).encode("utf-8")
