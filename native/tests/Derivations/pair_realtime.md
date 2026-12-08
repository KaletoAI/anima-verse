# pair_realtime

- Origin: the browser scene's deleted `smoke_pair_realtime.mjs` @ 011cd048aa3cc2937186d7f35d2203af9491db8a; rewritten on
  `SceneClock` in plan `2026-12-08-client-ausfuehrung-e5` Task 4 (the row clock and its per-poll snap are gone)
- Executed by: `native/tests/PairVectorTests.cs` (fn `sceneClockValue`)
- Vectors: `shared/test-vectors/pair_clip_phase.json`

## Derivation

```text
THE RULE (plan E5 decisions 3 and 6, spec 5c "seek once"). Every animation of a scene runs in REAL time at the
scene's tempo on ONE local clock per order, SceneClock (native/Core/Orders/SceneClock.cs, hand derivation
scene_clock.md). It counts CLIP seconds; its start value is read once — at the accept of a scene already
running (clip_s + max(0, motion_now - clip_at_motion_s) * tempo), else 0 from the joint start StartAt(t0). A
revision's clip_s is never read; a new tempo opens a new section; a frozen world holds the clock. The phase a half
is seeked to is

    phase = loop ? clipT mod clip_duration_s : min(clipT, clip_duration_s)      (no length: the clock itself)

The game-speed factor is no part of it. There is no poll reconciliation any more: the old cases [1] (adopting a
row's clip_s) and [4] (the PAIR_SNAP_S snap) are deleted with the row clock.

THE VECTOR FUNCTION sceneClockValue(spec, field). spec: scene {tempo, clipS, clipAtS}; the accept at client time
acceptAt with motionNow, running and frozen (SceneClock.Accept); ops in client time order — {startAt} = StartAt,
{frozen} = SetFrozen, {tempo} = a revision with that tempo (same clip key); then the clock read at readAt.
field clipT = ClipT(readAt), phase = SceneClock.PhaseOf(clipT, loop, clipDurationS).

============================================================================
[2] A FROZEN WORLD HOLDS THE CLOCK
============================================================================
Started at 0 with tempo 1, a cycle of 0.533 s, frozen from 0.4 on: read at 0.5 -> clipT 0.4, phase 0.4.
Thawed at 1.4 (1.0 s frozen): read at 1.5 -> 0.4 + (1.5 - 1.4) = 0.5 — no jump over the frozen second.
A scene accepted RUNNING in a frozen world takes the server's start value (it stopped there too): clip_s 1.2 at
clip_at 100, accepted at motion 100 -> 1.2 + 0 * 1 = 1.2, held at read 1.0; phase 1.2 - 2 x 0.533 = 0.134.

============================================================================
[3] A ONE-SHOT CLIP HOLDS ITS LAST FRAME
============================================================================
`handshake` as a one-shot of 2.533 s, started at 0, tempo 1: read at 10 -> clipT 10, phase min(10, 2.533) =
2.533 (clamped). Below the end nothing is clamped: read 2.0 -> 2.0; exactly at the end 2.533 -> 2.533. The same
clock in a LOOPING clip of that length wraps instead: 10 - 3 x 2.533 = 10 - 7.599 = 2.401.

============================================================================
[5] TEMPO SECTIONS (the frame advance is the clock's own: no per-frame step)
============================================================================
= case [1] of scene_clock.md: StartAt(0) at tempo 0.2, a revision with tempo 0.264 at 20:
  read 20 -> 0.2 x 20 = 4.0;  read 30 -> 4.0 + 0.264 x 10 = 6.64;
  phase in a 0.533 s cycle: 12 x 0.533 = 6.396, 6.64 - 6.396 = 0.244.
The tempo revision of OrderCheck R20: StartAt(0) at tempo 1, a revision to 0.5 at 2:
  read 4 -> 1 x 2 + 0.5 x 2 = 3.0;  phase 3.0 - 5 x 0.533 = 3.0 - 2.665 = 0.335.

============================================================================
[6] DEGENERATE INPUTS never produce NaN
============================================================================
A clip length of 0 (an order without clip_duration_s) has no cycle to wrap in: the phase is the clock itself,
started at 0, read at 3 -> 3.0 (loop or not). A clock accepted not running and never started reads 0 -> phase 0
(the old case "negative local clock" has no counterpart: the clock cannot run backwards).

WHAT THIS FILE DOES NOT COVER: `Figure.PlayPair` applies the same wrap/clamp once more against the ACTION's own
duration and drives the player's speed from the tempo; the lockstep of two halves on one clock, the joint start and
the freeze in a running world are pinned in PairCheck (Q3, Q3b, Q3c, Q4) and OrderCheck (R18–R26).
```
