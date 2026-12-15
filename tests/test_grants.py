"""Permissions for the badge's scripts (server/jarvis/grants.py), without a badge: the rules
that decide what a program may do. The full runs through a badge are in test_badge_client.py.
    python tests/test_grants.py"""
import asyncio
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))

from test_e2e import check, results       # noqa: E402
from jarvis import grants, tools          # noqa: E402


def setup():
    d = Path(tempfile.mkdtemp())
    (d / "s").mkdir(parents=True)
    return d, {"cfg": {"server": {"grants_file": str(d / "grants.json"), "scripts_dir": str(d / "s")}}, "sessions": {}}


class Sess:
    def __init__(self, code, runs=None):
        self.node = "badge"
        self.programs = {"h": code}
        self.script_hash = "h" if runs is None else runs


def main():
    d, ctx = setup()
    # a record, an unknown program
    owner = "say('hi')\n"
    check("a program with no record may do nothing, nor one Jarvis does not know",
          grants.running(ctx, Sess(owner)) == set() and grants.running(ctx, Sess(owner, runs="x")) == set())
    grants.set_program(ctx, owner, ["speak"], "badge")
    check("a program may do what its record says", grants.running(ctx, Sess(owner)) == {"speak"})

    # the wearer's answer, judged by the model: held to Jarvis having asked, and to a later turn of theirs
    check("granting before asking is refused", "nothing was asked" in grants.allow(ctx, ["internet"])
          and grants.running(ctx, Sess(owner)) == {"speak"})
    grants.ask(ctx, owner, ["internet"])
    check("agreed in the same turn as the question is refused: their answer comes later",
          "Wait for the user's answer" in grants.allow(ctx, ["internet"]))
    note = grants.turn_started(ctx)
    check("the wearer's next turn tells the model a question is waiting for this answer",
          "may use internet" in (note or "") and "agreed = true" in note, note)
    check("only what was asked can be granted", "asked about internet only" in grants.allow(ctx, ["speak", "converse"]))
    check("the model judged they agreed: granted, on top of what the program had",
          grants.allow(ctx, ["internet"]) is None and grants.running(ctx, Sess(owner)) == {"speak", "internet"})
    check("once: the question is answered", "nothing was asked" in grants.allow(ctx, ["internet"])
          and grants.turn_started(ctx) is None)
    grants.revoke(ctx, owner, ["internet"])
    check("taken back: only what was left", grants.running(ctx, Sess(owner)) == {"speak"})
    grants.ask(ctx, owner, ["converse"])
    ctx["pending_grant"]["t"] -= grants.CONFIRM_S + 1
    grants.turn_started(ctx)
    check("a question left too long is forgotten", "nothing was asked" in grants.allow(ctx, ["converse"])
          and grants.running(ctx, Sess(owner)) == {"speak"})

    # the origin of the turn: who may grant
    async def as_origin(who):
        grants.origin.set((who, frozenset()))
        return grants.wearer_turn()

    async def origins():
        return [await asyncio.create_task(as_origin(w)) for w in ("wearer", "standing", "program")]
    check("only a turn the user started is the user's", asyncio.run(origins()) == [True, False, False])

    # what each call needs
    needs = [("say", {}, "speak"), ("turn", {}, "converse"), ("fetch", {}, "internet"), ("commands", {"list": [{"name": "x"}]}, "commands"), ("commands", {"list": []}, None),
             ("picture", {"source": "https://x/y.png"}, "internet"),
             ("tool", {"name": "status_get"}, None), ("ask", {}, None), ("remember", {}, None), ("clock", {}, None)]
    check("each program call needs its permission; ask, remember, clock and an empty command list need none",
          all(grants.needed(op, a) == w for op, a, w in needs))
    check("a conversation a program starts: its tools follow its permissions, never the admin ones",
          all(grants.tool_ok(t, set()) for t in ("badge_show", "time_now"))
          and not grants.tool_ok("cmd_ping", {"speak", "internet"})
          and grants.tool_ok("cmd_ping", {"commands"})
          and not any(grants.tool_ok(t, set(grants.PERMS)) for t in set(tools.SPECS) - tools.FREE))

    # a grants file that cannot be read: nobody gets anything, and it is not overwritten
    d2, ctx2 = setup()
    (d2 / "grants.json").write_text("{not json")
    check("an unreadable grants.json: no program gets anything, and it is left as it was", grants.running(ctx2, Sess(owner)) == set()
          and (grants.set_program(ctx2, "y", ["speak"]) or True) and (d2 / "grants.json").read_text() == "{not json")

    # records: kept for the apps Jarvis keeps a version of, the oldest others go
    (d / "s" / ".revisions").mkdir()
    (d / "s" / ".revisions" / hashlib.sha256(owner.encode()).hexdigest()).write_text(owner)
    for i in range(80):
        grants.set_program(ctx, f"x = {i}", [], "badge")
    g = json.loads((d / "grants.json").read_text())
    check("old records go (64 kept), never that of an app Jarvis keeps",
          len(g["programs"]) == grants.KEEP_PROGRAMS + 1 and grants.running(ctx, Sess(owner)) == {"speak"},
          len(g["programs"]))
    passed = sum(ok for _, ok in results)
    print(f"\n{passed}/{len(results)} passed")
    return passed == len(results)


if __name__ == "__main__":
    t0 = time.monotonic()
    ok = main()
    sys.exit(0 if ok else 1)
