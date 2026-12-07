"""Explicit input tests for a running app."""

import json
import time
from .driver import Skip, case, digest, require
from .pixels import crop


@case("tilt", "motion")
def tilt(r):
    """Inject a brief tilt into a running motion app and verify real input resumes."""
    m = r.status()["motion"]
    if not m["app_requested"]:
        raise Skip("Start a motion app first")
    require(not m["override_active"], "An override is already running")
    r.wake()
    r.c.request("motion.tilt", pitch=90, roll=20, ms=1500)
    r.until(
        lambda s: s["motion"]["injected"] > m["injected"] and s["motion"]["last_simulated"],
        "App did not consume the override",
        2,
    )
    r.until(
        lambda s: not s["motion"]["override_active"]
        and not s["motion"]["last_simulated"]
        and s["motion"].get("sensor"),
        "Physical motion did not resume",
    )


def recipe_steps(plan, active):
    """Validate every step before performing any input. Never dispatch raw USB ops."""
    require(
        type(plan["slot"]) is int and active > 0 and plan["slot"] == active,
        "Wrong running app slot",
    )
    steps = plan["steps"]
    require(isinstance(steps, list) and 1 <= len(steps) <= 64, "Expected 1 to 64 steps")
    for s in steps:
        require(
            {"gesture", "region", "result"} <= set(s) <= {"gesture", "region", "result", "sha256"},
            "Expected gesture, region, result and optional sha256",
        )
        if "sha256" in s:
            require(
                isinstance(s["sha256"], str)
                and len(s["sha256"]) == 64
                and set(s["sha256"]) <= set("0123456789abcdef"),
                "Invalid expected pixel digest",
            )
        g = s["gesture"]
        require(
            isinstance(g, list)
            and len(g) == 5
            and all(type(v) is int for v in g)
            and all(60 <= v < 300 for v in g[:4])
            and 40 <= g[4] <= 2500,
            "Invalid app gesture",
        )
        rect = s["region"]
        require(
            isinstance(rect, list) and len(rect) == 4 and all(type(v) is int for v in rect),
            "Invalid region",
        )
        x, y, w, h = rect
        require(60 <= x < x + w <= 300 and 60 <= y < y + h <= 300, "Region outside app square")
        require(s["result"] in ("changed", "same", "initial"), "Unknown pixel assertion")
    return steps


@case("app-recipe", "recipe")
def app_recipe(r):
    """Run a reviewed JSON sequence on one active Lua app and check each region's pixels."""
    require(r.args.recipe.stat().st_size <= 32768, "Recipe too large")
    source = r.args.recipe.read_bytes()
    steps = recipe_steps(json.loads(source), r.before["active_slot"])
    r.metrics["recipe_sha256"] = digest(source)
    r.wake()
    initial = r.capture()
    r.save("initial")
    for i, step in enumerate(steps, 1):
        rect = step["region"]
        before = crop(r.capture(), *rect)
        time.sleep(0.25)
        require(
            crop(r.capture(), *rect) == before, "Animated assertion region. Choose a stable area."
        )
        r.app_gesture(step["gesture"], rect, before)
        time.sleep(0.35)
        after = crop(r.capture(), *rect)
        r.save(str(i))
        require(not r.status()["panel"], "An app gesture opened a panel")
        expected = step["result"]
        ok = {
            "changed": after != before,
            "same": after == before,
            "initial": after == crop(initial, *rect),
        }
        require(ok[expected], f"Step {i} expected region to be {expected}")
        r.metrics.setdefault("regions", []).append(digest(after))
        if "sha256" in step:
            require(digest(after) == step["sha256"], f"Wrong rendered result at step {i}")
