# scene_clock

- Origin: none — native-first derivation (plan `2026-12-08-client-ausfuehrung-e5`, Task 3; spec
  `2026-11-25-client-ausfuehrung-design.md` § 5c/5i; plan decisions 3 (start value once at the accept), 4 (joint
  start), 6 (tempo as a stepped revision) and 7 (free pair numbers))
- Executed by: `native/tests/SceneClockTests.cs` ([1]–[6]), `native/tests/PairStartTests.cs` ([7])
- Vectors: none

## Derivation

```text
THE CLOCK
---------
SceneClock counts CLIP seconds on the client's own clock. It is a list of sections; a section starts at a client
time t_s with a clip value b and runs at the tempo v of that section:

  clipT(t) = b + max(0, t - t_s - F) * v        F = frozen client seconds inside the section

A revision with a new tempo closes the running section at its current value and opens the next one there; a
revision with a new clip key opens a section at value 0. A revision's clip_s / clip_at_motion_s are never read
(decision 3: the server's start value is read ONCE, at the accept of a scene already running):

  accept running:  b = clip_s + max(0, motion_now - clip_at_motion_s) * tempo,   t_s = client time of the accept
  accept not running: the clock reads 0 until StartAt(t0), which opens the section b = 0 at t_s = t0.

[1] TEMPO SECTIONS (decision 6: the first revision of the tempo ramp, 0.2 -> 0.264)
  StartAt(0) at tempo 0.2; revision at t = 20 with tempo 0.264.
  clipT(20) = 0.2 * 20 = 4.0          (the section closes at its value)
  clipT(30) = 4.0 + 0.264 * (30 - 20) = 4.0 + 2.64 = 6.64

[2] A FREEZE HOLDS THE CLOCK
  As [1], frozen from 22 to 27 (5 s, inside the second section):
  clipT(25) = 4.0 + 0.264 * (22 - 20) = 4.0 + 0.528 = 4.528   (stands while frozen)
  clipT(30) = 4.0 + 0.264 * (10 - 5) = 4.0 + 1.32 = 5.32

[3] A LATE ACCEPT SEEKS ONCE
  scene clip_s 12.0 at clip_at_motion_s 100.0, tempo 0.5, accepted running at motion 104.0, client time acc = 50:
  clipT(acc) = 12 + (104 - 100) * 0.5 = 12 + 2 = 14.0
  A revision at acc + 1 carrying clip_s 30.0 with the same clip key and tempo changes nothing (no snap):
  clipT(acc + 2) = 14.0 + 2 * 0.5 = 15.0

[4] A NEW CLIP KEY RESTARTS
  StartAt(0) at tempo 0.5: clipT(14.6) = 14.6 * 0.5 = 7.3. A revision with a new clip key at 14.6 (clip_s 99 not read):
  clipT(14.6) = 0;  clipT(15.6) = 1.0 * 0.5 = 0.5 = the tempo.

[5] NOT STARTED READS 0
  Accepted not running (clip_s 40 is not read), tempo 0.5: clipT(3) = 0. A new clip key at 2 keeps it unstarted:
  clipT(4) = 0. StartAt(5.0): clipT(4.9) = 0 (before the start), clipT(6.0) = (6.0 - 5.0) * 0.5 = 0.5.

[6] THE PHASE (= case [3] of pair_realtime.md, clipPhaseAt moved here)
  one-shot of 2.533 s: clipT 10 -> min(10, 2.533) = 2.533; 2.0 -> 2.0; 2.533 -> 2.533
  loop of 2.533 s:     clipT 10 -> 10 - 3 * 2.533 = 10 - 7.599 = 2.401
  no length (0):       clipT 10 -> 10 (the clock itself)

THE JOINT START
---------------
[7] PairStart.StartAt(arrivals, eta_local, now), GraceS = 5.0 (= OrderPlayer.HealGraceS).
  Numbers of decision 7 / Task 6 [N1]: Ann stands at (0; 0), Ben walks from (6; 0) to his access (0.8; 0):
  L = 6 - 0.8 = 5.2 m at 1.4 m/s, issued 0, START_SLACK_S 0.5:
    eta = 0 + 5.2 / 1.4 + 0.5 = 3.7142857 + 0.5 = 4.2142857 (4.2143)
  AllArrived: Ann at 0 (no walk), Ben at 5.2 / 1.4 = 3.7142857 (the client walks without the slack)
    -> T0 = max(0, 3.7143) = 3.7143
  Deadline (Ben not arrived): eta + 5 = 9.2142857
    now 9.2142 < 9.2142857 -> null;  now 9.2143 >= 9.2142857 -> T0 = 9.2142857 (9.2143)
  Empty (only held actors, or none drawn): the max over an empty list is the moment itself -> T0 = now.

FIX ROUND 1 (review M3 / M5)
----------------------------
[8] ACCEPTED IN A FROZEN WORLD
  Case [3] (clip_s 12 at motion 100, tempo 0.5, accepted running at motion 104) at client 50 while frozen:
  clipT(53) = 12 + 4 * 0.5 = 14.0 (stands); thaw at 55: clipT(55) = 14.0; clipT(57) = 14.0 + (57 - 55) * 0.5 = 15.0.

[9] A NEW SCENE ID RESTARTS
  StartAt(0) at tempo 0.5: clipT(4) = 4 * 0.5 = 2.0. A revision to scene sc-2 (same clip key) at 4 is another scene:
  clipT(4) = 0;  clipT(6) = (6 - 4) * 0.5 = 1.0.
```
