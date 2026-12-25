# App UX: rules, facts, gates

Generated apps are judged by what the wearer sees and feels, not by whether their code ran. Every
UX problem found becomes a **rule**: named, automatic, judged on **facts** the badge measures, enforced
at three **gates**, and kept true by a **corpus** of real apps.

## Rules

| Rule | What the wearer sees | Fact it is judged on |
|---|---|---|
| ux-error | the app stops with an error | an error from init, view, update or tick on any event the check makes up |
| ux-glyph | an empty box instead of a character | text the font cannot draw (`gfx.measure`'s second answer), and the writer's lint on string literals |
| ux-cut | words end in "…" | a text the layout had to cut to fit |
| ux-main | two bright buttons: which one? | more than one main button on a screen |
| ux-contrast | words too faint to read | a text whose colour is within 1.7:1 of the filled rect or disc under its middle, or of the app's background (a background tint used as a text colour) |
| ux-corner | a hard square corner on a rounded panel | a square rect over a rounded rect's corner (a strip along its edge), unless what lies under that corner is the strip's own colour |
| ux-layout | controls too small or overlapping, text on text, text off the glass, a screen that does not fit, one shape drawn twice | the laid-out targets and texts of every screen; a table given as two shapes |
| ux-dead | a tap that changes nothing | a control whose taps change neither the screen nor the state and ask for nothing, in the rounds and from a fresh start |
| ux-slow | a tap or tick that lags | instructions per event (1.5 M), per tick against a quarter of the badge, per frame (42 000, counted as the badge runs it); canvas pixels repainted every frame (33 ms at 0.385 µs a pixel) |
| ux-empty | a blank where a game field or drawing should be | a group taking a row with no shapes |
| ux-stale | a clock or battery level that stops changing | on a screen showing the time or the battery %, the same text a minute later (the made-up clock and battery move on; only the ticks the app asks for run) |

A picture covered by another screen cannot happen: a screen is one tree, drawn once per event.

## Facts

- The check (`lib/check.lua`) lays out every screen with `ui.layout`, which records every text, cut,
  target and main button, and counts instructions per event with `perf()`.
- The kernel counts per callback: run time, Lua instructions, pixels drawn, scene repaint and present
  time (status `app_last_call`), and the rectangles each scene repainted.

## Gates

1. **The check** (badge and `check_app`): runs as Jarvis installs an app, through every event it can
   make up; a broken rule refuses the install with what to change and the events that led there, and
   the writer writes it again. The wearer never sees it.
2. **Corpus** (the test suite, no model calls): `tests/apps/*.lua` are real apps, each with the rule it
   is expected to break (`-- ux-expect: rule`); every rule must catch its cases and pass the good apps,
   and every example in the writer's prompt must pass (`tests/test_app_corpus.py`).
3. **Device** (`scripts/ux_check.py`, over USB): taps every control of the app on screen and reports
   handler and present times, and any tap that changed nothing.

## When a problem is found

1. Name it and add a rule (or sharpen one) here and in `lib/check.lua`.
2. Add the app that showed it to the corpus, expecting the rule.
3. Run the corpus and the device check; fix the platform or the writer's guidance, not one app.
4. Sweep: the corpus shows every other app with the same problem.
