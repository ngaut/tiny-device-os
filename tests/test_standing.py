"""Standing instructions (server/jarvis/standing.py): triggers, the tools, and real runs through
the Jarvis server with the fake services and a fake badge.
    python tests/test_standing.py"""
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))

import fake_services                      # noqa: E402
import test_e2e as e2e                    # noqa: E402  (its helpers: start, jarvis, raw_badge, check)
from jarvis import protocol as P          # noqa: E402
from jarvis import standing               # noqa: E402

check = e2e.check
FILE = e2e.TMP / "jarvis_test_standing.json"


def unit():
    t0 = time.mktime((2026, 11, 30, 7, 0, 0, 0, 0, -1))          # a Monday, 07:00 local
    d = standing.next_due({"daily": "08:00"}, t0)
    check("daily: the next 08:00 the same day", time.localtime(d)[3:5] == (8, 0) and d - t0 == 3600, d - t0)
    d = standing.next_due({"daily": "06:30"}, t0)
    check("daily: past today, so tomorrow", time.localtime(d).tm_mday == 1 and time.localtime(d)[3:5] == (6, 30))
    d = standing.next_due({"daily": "09:00", "days": [5, 6]}, t0)     # weekends only
    check("daily on weekdays: Monday -> Saturday", time.localtime(d).tm_wday == 5, time.localtime(d))
    check("every: N minutes on", standing.next_due({"every": 10}, t0) == t0 + 600)
    check("once: none after its time", standing.next_due({"at": t0 - 1}, t0) is None
          and standing.next_due({"at": t0 + 5}, t0) == t0 + 5)
    check("an event trigger has no time", standing.next_due({"on": "online"}, t0) is None)
    bad = []
    for args in [{}, {"in_minutes": 5, "daily": "08:00"}, {"every_minutes": 2}, {"on": "laser"}, {"on": "door_open"},
                 {"daily": "25:00"}, {"at": "2020-01-01 08:00"}, {"in_minutes": -3},
                 {"daily": "08:00", "weekdays": ["someday"]}]:
        try:
            standing.trigger_from(args, t0)
            bad.append(args)
        except (ValueError, TypeError):
            pass
    check("bad triggers are refused (none, two, too often, unknown event, bad or past time, bad weekday)",
          not bad, bad)
    trig = standing.trigger_from({"daily": "8:05", "weekdays": ["sat", "sun"]}, t0)
    check("daily with weekdays, '8:05' tidied", trig == {"daily": "08:05", "days": [5, 6]}, trig)
    check("badge:<name> events", standing.trigger_from({"on": "badge:goal"}, t0) == {"on": "badge:goal"})
    check("the badge's gestures and its coming online are events",
          all(standing.trigger_from({"on": e}, t0) == {"on": e} for e in
              ("online", "shake", "tilt_left", "tilt_right", "tip_forward", "tip_back", "face_down")))
    late = time.mktime((2026, 11, 30, 23, 30, 0, 0, 0, -1))
    early = time.mktime((2026, 11, 30, 6, 59, 0, 0, 0, -1))
    noon = time.mktime((2026, 11, 30, 12, 0, 0, 0, 0, -1))
    q = {"quiet": "23:00-07:00"}
    check("quiet hours across midnight", standing._quiet(q, late) and standing._quiet(q, early)
          and not standing._quiet(q, noon) and not standing._quiet({}, late))
    # the file: kept across restarts; a time missed by far while the server was down is skipped
    FILE.unlink(missing_ok=True)
    st = standing.Store(FILE)
    st.items = [{"id": 1, "text": "a", "trigger": {"daily": "08:00"}, "due": time.time() - 7200},
                {"id": 2, "text": "b", "trigger": {"at": time.time() - 7200}, "due": time.time() - 7200},
                {"id": 3, "text": "c", "trigger": {"on": "online"}, "due": None}]
    st.next_id = 4
    st.save()
    st2 = standing.Store(FILE)
    check("after a restart: a missed daily moves to its next time, a missed one-shot goes, events stay",
          [it["id"] for it in st2.items] == [1, 3] and st2.items[0]["due"] > time.time() and st2.next_id == 4,
          st2.items)
    FILE.unlink(missing_ok=True)


async def turn_after(ctx, seq, timeout=10.0):
    for _ in range(int(timeout / 0.05)):
        if ctx["turn_seq"] > seq:
            return ctx["turns"][0]
        await asyncio.sleep(0.05)
    return {}


async def say(http, sess_id, text):
    async with http.post(f"http://127.0.0.1:{e2e.JV}/api/say", json={"session": sess_id, "text": text}) as r:
        assert r.status == 200, await r.text()


async def live():
    fake = fake_services.make_app()
    fr = await e2e.start(fake, e2e.FAKE)
    base = f"http://127.0.0.1:{e2e.FAKE}/v1"
    FILE.unlink(missing_ok=True)
    (e2e.TMP / "jarvis_test_devices.sqlite3").unlink(missing_ok=True)
    over = {"server": {"device_key": "k", "log_dir": str(e2e.TMP / "jarvis_test_logs"), "standing_file": str(FILE),
                       "devices_file": str(e2e.TMP / "jarvis_test_devices.sqlite3")},
            "llm": {"url": base}, "asr": {"backend": "mlx", "url": base}, "tts": {"backend": "mlx", "url": base}}
    ctx, jr, http = await e2e.jarvis(over)
    try:
        h, rd = await e2e.raw_badge(http)
        await asyncio.sleep(0.3)
        await h.send_state()
        sess = next(iter(ctx["sessions"].values()))

        # "remind me": Jarvis's LLM calls standing_add; when it is due, a turn of its own runs it
        seq = ctx["turn_seq"]
        await say(http, sess.id, "remind me in a moment to stretch")
        added = await turn_after(ctx, seq)
        req = fake["llm_requests"][-1]
        names = [t["function"]["name"] for t in req.get("tools") or []]
        check("the LLM gets standing_add / list / remove; it adds a reminder and says when",
              {"standing_add", "standing_list", "standing_remove"} <= set(names)
              and any(t["name"] == "standing_add" and t["ok"] for t in added.get("tools") or [])
              and "once at" in (added.get("reply") or ""), (names, added.get("tools"), added.get("reply")))
        kept = json.loads(FILE.read_text())
        check("kept in the standing file", len(kept["items"]) == 1
              and kept["items"][0]["text"] == "Tell the user to stretch.", kept)
        async with http.get(f"http://127.0.0.1:{e2e.JV}/api/standing") as r:
            api = await r.json()
        check("/api/standing lists it", len(api["instructions"]) == 1 and api["instructions"][0]["id"] == 1, api)
        seq = ctx["turn_seq"]
        ran = await turn_after(ctx, seq, timeout=6)
        check("when due, it runs as a turn: the instruction, marked, and Jarvis's answer spoken",
              ran.get("transcript", "").startswith("(A standing instruction")
              and "Standing: Tell the user to stretch." in (ran.get("reply") or "")
              and any(e["type"] == P.REPLY and "stretch" in e["text"] for e in h.events),
              (ran.get("transcript"), ran.get("reply")))
        await asyncio.sleep(0.3)
        check("a one-shot is gone after it ran", standing.store(ctx).items == [], standing.store(ctx).items)

        # an event trigger: when the user shakes the badge
        seq = ctx["turn_seq"]
        await say(http, sess.id, "when I shake the badge, tell me the battery")
        await turn_after(ctx, seq)
        st = standing.store(ctx)
        check("an event instruction (shake)", len(st.items) == 1 and st.items[0]["trigger"] == {"on": "shake"},
              st.items)
        seq = ctx["turn_seq"]
        await h.send(P.GESTURE, name="tilt_left")               # another gesture: nothing
        await h.send(P.GESTURE, name="shake")
        ran = await turn_after(ctx, seq)
        req = fake["llm_requests"][-1]                         # (built after the instruction was added)
        note = [m["content"] for m in req["messages"] if m.get("role") == "system"][-1]
        check("a shake runs it (a tilt does not)", "Say the battery level." in (ran.get("transcript") or "")
              and ctx["turn_seq"] == seq + 1, ran.get("transcript"))
        seq = ctx["turn_seq"]
        await h.send(P.GESTURE, name="shake")
        again = await turn_after(ctx, seq, timeout=2)
        check("an event instruction runs at most once a minute", again == {}, again.get("transcript"))

        # busy: a timed instruction that comes during a turn waits for it to end
        st.items.append({"id": 90, "text": "Say tick.", "trigger": {"at": time.time() + 0.5},
                         "due": time.time() + 0.5, "runs": 0, "last": None})
        seq = ctx["turn_seq"]
        await say(http, sess.id, "ponder this")                 # the fake LLM takes 2.5 s
        first = await turn_after(ctx, seq)
        second = await turn_after(ctx, seq + 1)
        check("an instruction due during a turn waits for it, then runs",
              "ponder" in first.get("transcript", "") and "Say tick." in second.get("transcript", ""),
              (first.get("transcript"), second.get("transcript")))

        # quiet hours hold timed instructions
        ctx["cfg"]["standing"]["quiet"] = time.strftime("%H:%M", time.localtime(time.time() - 60)) + "-" + \
            time.strftime("%H:%M", time.localtime(time.time() + 3600))
        st.items.append({"id": 91, "text": "Say quiet.", "trigger": {"at": time.time()},
                         "due": time.time(), "runs": 0, "last": None})
        seq = ctx["turn_seq"]
        held = await turn_after(ctx, seq, timeout=2.5)
        ctx["cfg"]["standing"]["quiet"] = ""
        later = await turn_after(ctx, seq, timeout=4)
        check("quiet hours hold a timed instruction; it runs after them (within the grace time)",
              held == {} and "Say quiet." in later.get("transcript", ""), (held.get("transcript"), later.get("transcript")))

        # the status note shows them; standing_remove takes one away
        check("the live status note lists the standing instructions with their ids",
              "standing instructions: #2 when the user shakes the badge: Say the battery level." in note, note)
        from jarvis.badge import Badge
        from jarvis.tools import execute
        r = await execute(Badge(ctx, sess), "standing_remove", json.dumps({"id": 2}))
        r2 = await execute(Badge(ctx, sess), "standing_remove", json.dumps({"id": 2}))
        lst = await execute(Badge(ctx, sess), "standing_list", "{}")
        check("standing_remove removes it (and says so when there is none); standing_list",
              r.get("ok") and not r2.get("ok") and lst == {"ok": True, "instructions": []}, (r, r2, lst))

        # "online": the badge connecting runs it (a reconnect within the hour does not)
        await execute(Badge(ctx, sess), "standing_add", json.dumps({"instruction": "Say good morning.", "on": "online"}))
        await h.ws.close()
        rd.cancel()
        await asyncio.sleep(0.3)
        seq = ctx["turn_seq"]
        h, rd = await e2e.raw_badge(http)
        ran = await turn_after(ctx, seq)
        check("the badge coming online runs an 'online' instruction", "Say good morning." in ran.get("transcript", ""),
              ran.get("transcript"))
        await asyncio.sleep(1.0)
        await h.ws.close()
        rd.cancel()
        await asyncio.sleep(0.3)
        seq = ctx["turn_seq"]
        h, rd = await e2e.raw_badge(http)
        again = await turn_after(ctx, seq, timeout=2)
        check("a reconnect soon after does not run it again", again == {}, again.get("transcript"))
        await h.ws.close()
        rd.cancel()
    finally:
        await http.close()
        await jr.cleanup()
        await fr.cleanup()
        FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    t = time.time()
    unit()
    asyncio.run(live())
    ok = sum(r[1] for r in e2e.results)
    print(f"{ok}/{len(e2e.results)} passed in {time.time() - t:.1f}s")
    sys.exit(0 if ok == len(e2e.results) else 1)
