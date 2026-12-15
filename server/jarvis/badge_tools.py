"""The badge program's permissions as Jarvis's tool (badge_permissions): it acts through
scripts/ (the program the badge runs) and grants.py (what a program may do)."""
from . import grants
from .scripts import _target, _what, revision_source


async def permissions_tool(hv, args):
    """badge_permissions: what the badge's program may do; take some back; grant (only in a turn
    the wearer started)."""
    ctx = hv.ctx
    sess = _target(hv)
    action, perms = args.get("action"), set(grants.clean(args.get("permissions")))
    code = (revision_source(ctx, sess) or "") if sess and getattr(sess, "script_note", None) != "local app" else ""
    if action == "list":
        return {"ok": True, "permissions": list(grants.PERMS), "program": _what(code) or ("a program" if code else "none"),
                "granted": grants.clean(grants.of_code(ctx, code))}
    if not perms:
        return {"ok": False, "error": f"name the permissions: {', '.join(grants.PERMS)}"}
    if action == "revoke":
        if not code:
            return {"ok": False, "error": "the badge runs no program"}
        left = grants.revoke(ctx, code, perms)
        return {"ok": True, "done": f"taken back: {', '.join(grants.clean(perms))}", "granted": grants.clean(left)}
    if not grants.wearer_turn():
        return {"ok": False, "error": "only the user can grant permissions"}
    if not code:
        return {"ok": False, "error": "the badge runs no program"}
    if args.get("agreed") is True:                    # the model judged the user's reply agreed
        why = grants.allow(ctx, perms)
        if why:
            return {"ok": False, "error": why}
        return {"ok": True, "done": f"granted: {', '.join(grants.clean(perms))}",
                "granted": grants.clean(grants.of_code(ctx, code))}
    grants.ask(ctx, code, perms)
    return {"ok": True, "asked": grants.clean(perms),
            "done": "not granted yet: ask the user whether it may (name what). If their reply agrees, call "
                    "again with agreed = true."}
