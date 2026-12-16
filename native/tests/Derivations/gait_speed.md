# gait_speed

- Origin: none — native-first derivation (plan `2026-12-09-client-ausfuehrung-e7`, Task 3; spec
  `2026-11-25-client-ausfuehrung-design.md` § 5d "the gait clip is scaled to the order's tempo", plan decisions 1–3)
- Executed by: `native/tests/GaitSpeedTests.cs` (`GaitSpeed.FromTracks`, `OrderWalk.ClipRate`); on the real rigs
  `native/Check/ClipFitCheck.cs` ("gait speed walk/run <rig>", on Test3_mia's run "... agrees with the planted-ankle
  cross-check", [i]) and `native/Check/EmbodyWalkCheck.cs` ("click walk clip rate",
  "key walk clip rate")
- Vectors: none

## Derivation

```text
GaitSpeed.FromTracks(tracks, times, unitsPerM) — the speed a clip's own feet walk at, m/s:
  (1) every point to cm, p * 100 / unitsPerM; from every height the lowest contact-point height over all
      points and frames is subtracted (the floor, as the relock measures over its foot points);
  (2) FootLock.GroundHeights (no rest heights: each point's ground is its own 5th percentile, index
      floor(0.05 * (n - 1)) of its sorted heights), FootLock.ContactWeights at fps = (n - 1) / (times[^1] - times[0]),
      FootLock.FootLockPath;
  (3) a CONTACT step f (f -> f + 1) is a step of FootLockPath's rule: the points with min(w[f], w[f+1]) > 0, the
      fully planted ones (>= FootLock.Full) preferred, summed weight >= FootLock.MinWeight; contact time =
      sum of (times[f+1] - times[f]) over the contact steps; a FULL step is a contact step whose used points
      are fully planted;
  (4) speed = sum |path[f+1] - path[f]| / 100 / sum (times[f+1] - times[f]), both over the FULL steps (over all
      contact steps when there is none).
  null: a contact point missing, fewer than 2 times, the whole path's length < MinCycleTravelM (0.2 m), or the
  contact time < MinContactShare (0.2; 0.3 until 2026-12-17, see [l]) * (times[^1] - times[0]).

THE SYNTHETIC FEET (the rig of foot_lock_measure.md [C1]): LeftFoot (10, 8, z), LeftToeBase (10, 3, 12 + z),
the right side at x = -10; z = -b * f cm for the key f at time f / 30 s (the belt: a planted foot slides b cm a
frame backwards). The lowest height over all points is 3 -> feet at 5, toes at 0 after (1); each point's ground
is its own constant height -> height over ground 0 -> band weight 1; vertical speed 0 -> weight 1: every point
FULL in every frame, every step a full contact step, FootLockPath moves the root +b cm a step.

[a] b = 3, 11 keys (f = 0 … 10, 10 steps, 1/3 s): path 10 * 3 = 30 cm in 10 * (1/30) s = 1/3 s
    -> 30 / 100 / (1/3) = 0.9 m/s. 30 cm = 0.3 m >= 0.2 m (far from the bound); contact 1/3 s of 1/3 s = 100 %.
[b] b = 0.5, the same 11 keys: path 10 * 0.5 = 5 cm = 0.05 m < MinCycleTravelM 0.2 m -> null.
[c] the tracks of [a] without RightToeBase: a contact point is missing -> null.
[d] the reference walk (animation-studio/anims/walk.py): SPEED 1.25 m/s, T 1.1 s; gait() moves the planted ball on
    a belt of speed * 100 * T = 137.5 cm per cycle -> 137.5 cm / 1.1 s = 1.25 m/s on the reference rig (height 2.011 m).
    The walk has no flight: some foot is always planted, contact time = the cycle. Retargeted, the feet keep the
    rotations, so the foot's way scales with the leg, taken as the rest hips height over the lowest foot point:
    expected 1.25 * h_hips(model) / h_hips(reference) +- 5 %. The run (run.py: belt 2.6 m/s, T 0.7 s, about one
    flight frame per step, 2 of 21 steps): measured over the contact time it stays the belt ->
    2.6 * h_hips(model) / h_hips(reference) +- 5 % (over the whole clip duration it would read too low by the
    flight time). Measured on the real rigs by ClipFitCheck, never derived from its output.
[e] OrderWalk.ClipRate(v, g, running) = clamp(v / (g ?? the kind's nominal speed, [m]), 0.25, 4.0), not finite -> 1.
    A 1.70 m figure with the reference proportions: g = 1.25 * 1.70 / 2.011 = 1.0567 m/s.
      ClipRate(1.5, 1.0567) = 1.5 / 1.0567 = 1.4195 (the walk NpcWalk.WalkSpeed 1.5 m/s since 2026-12-17)
      ClipRate(3.5, 1.0567) = 3.5 / 1.0567 = 3.3122 (the run NpcWalk.RunSpeed 3.5 m/s on the walk take standing in
                               for the run; 1.4 / 2.52 from 2026-12-10 read 1.3249 / 2.3848; until 2026-12-10 the
                               walk was 3.4 m/s and this row read ClipRate(3.4, 1.0567) = 3.2176)
      ClipRate(5.0, 0.8)    = 5.0 / 0.8 = 6.25 -> 4.0 (MaxClipRate; no figure pace reaches it any more, so the cap
                               is shown on a plain 5 m/s)
      ClipRate(0.2, 1.0567) = 0.2 / 1.0567 = 0.189 -> 0.25 (MinClipRate)
      ClipRate(1.5)         = 1.5 / 1.5 = 1.0
[f] FLIGHT: b = 2, 21 keys (20 steps, 2/3 s); in the keys 9 and 10 all four points 10 cm higher. Ground: index
    floor(0.05 * 20) = 1 of the sorted heights = the point's normal height. Keys 9, 10: 10 cm over ground >= BandHiCm
    5 -> weight 0. Vertical speed: key 8 (h9 - h7) / (2/30) = 150 cm/s >= 30 -> 0; key 11 likewise; keys 7 and 12
    see (h8 - h6) = 0 resp. (h13 - h11) = 0 -> weight 1. So the keys 8 … 11 weigh 0 (at most these; at least 9, 10):
    3 to 5 steps without contact, 15 to 17 contact steps (here: 7 … 11 have no full pair -> steps 0 … 6 and
    12 … 19 = 15). Every contact step moves exactly 2 cm in 1/30 s (all points slide alike, the weight does not
    change the step) -> 0.6 m/s whatever the exact count. Way >= 15 * 2 = 30 cm >= 0.2 m; contact share >= 15/20
    = 75 % >= 30 %. Over the whole duration it would read 15…17 * 2 cm / (2/3 s) = 0.45 … 0.51 m/s.
[g] UNITS: the tracks of [a] in METRES — feet (±0.10, 0.08, -0.03 f), toes (±0.10, 0.03, 0.12 - 0.03 f) — with
    unitsPerM 1: * 100 / 1 gives the cm of [a] -> 0.9 m/s. (Read as cm without the conversion, the path would be
    0.3 units = 0.003 m < 0.2 m -> null.)
[h] TOO LITTLE CONTACT: b = 10, 21 keys; only the keys 0 … 4 at their normal heights, 5 … 20 10 cm higher.
    Ground index 1 -> the normal height. Keys 5 … 20: 10 cm over -> 0; key 4: (h5 - h3) / (2/30) = 150 cm/s -> 0.
    Keys 0 … 3 weigh 1: contact steps 0, 1, 2 (step 3 ends on key 4, weight 0) — 3 of 20 = 15 % < 20 %; the way
    3 * 10 = 30 cm >= 0.2 m -> null for the share alone.
In [a], [f] and [g] every contact step is full (ground keys: height 0 < BandLoCm, no vertical speed), so the rule
"full steps only" changes none of these numbers.
[i] THE RUN ON Test3_mia — an independent cross-check instead of the hips band (orchestrator ruling, plan E7 Task 3).
    Why: the hips scaling of [d] holds for the walk on both bridges rigs and for the run on Soldier, but not for the
    run retargeted onto Test3_mia: GaitSpeed reads 1.7115 m/s there against 2.6 * 0.8465 / 1.1304 = 1.9469 m/s
    (-12 %). A per-frame reading of the clip on that rig shows the planted ankle really slides 5.5 ... 6.9 cm per
    frame at 30 fps (1.65 ... 2.06 m/s, mostly below the 6.5 cm/frame the hips scaling predicts): the retarget, not
    the measurement, departs from the scaling. So there the check asserts that GaitSpeed agrees with a reading of the
    same clip on the same rig BY ANOTHER METHOD; the hips band stays unwidened (± 5 %) everywhere else.
    The method (ClipFitCheck.PlantedAnkleSpeedMS), sharing nothing with GaitSpeed but the sampled tracks — no
    foot-lock weights, no ground percentile, no path, no full-step rule:
      per ankle (LeftFoot, RightFoot) and sample step f -> f + 1 the step is PLANTED when the ankle's height lies
      within 1 cm (PlantedAnkleTolM) of that ankle's lowest height over the clip at BOTH ends;
      speed = mean horizontal ankle displacement over the planted steps * sample rate (n - 1) / (t[^1] - t[0]).
    Why the ankle and 1 cm: in the reference clips (animstudio/gait.py) the sole lies flat between roll_in and
    roll_out of the contact, and while flat the ankle keeps ONE height and moves exactly at the belt speed
    (flat_z = z_mid - belt * phi); the heel pivot before it (run heel_pitch 4 deg) and the ball pivot after it
    (toe_pitch -32 deg) lift the ankle, the ball pivot by several cm. 1 cm over the lowest height admits the flat
    phase plus a retarget's sub-centimetre drift and excludes the roll-out lift; the swing ankle is far above it.
    The method's own arithmetic, asserted in the check on the synthetic belt of [a] (ankles only, 8 cm high = their
    lowest height, so planted; units cm, scale 0.01 m a unit): 3 cm * 30 / s = 0.9 m/s over 2 ankles * 10 steps =
    20 planted steps.
    Assertion: |GaitSpeed - cross| <= 5 % * cross on Test3_mia's run. The cross-check is stated for the run (one
    planted foot at a time, short flat phase); it is not asserted on walks, where the hips band holds.
[j] FULL STEPS ONLY (review fix round 1, minor): the four points of [a] (cm, unitsPerM 100, 30 fps, 21 keys), z =
    -3 f for f <= 10 and z = -30 - (f - 10) after it, every point 3.5 cm higher from frame 10 on.
    Floor: the lowest height is the toes' 3 cm -> toes at 0, ankles at 5. Ground per point = its index-1 value of
    21 sorted heights = its base height (frames 0..9 are the 10 lowest).
    Weights: frames 0..8 full (height 0 over ground, vy 0); frames 9 and 10: central vy = 3.5 / (2/30) = 52.5 cm/s
    >= VyHiCmS 30 -> 0; frames 11..20: Ramp(3.5, 2, 5) = 0.5 and vy 0 -> 0.5 (not >= Full).
    Steps: f = 0..7 full (8 steps, 3 cm each); f = 8, 9, 10 have a zero end -> none; f = 11..19 half weight on all
    four points, sum 2 >= MinWeight (9 steps, 1 cm each). Contact steps 17, full 8.
    Way 8*3 + 9*1 = 33 cm = 0.33 m >= 0.2; contact 17/30 s >= 0.2 * 20/30 s.
    Speed over full steps: 24 cm / (8/30 s) = 0.9 m/s (over all contact steps it would be 33 / (17/30) = 0.5824).
[k] ClipRate fallbacks: gait 0, -1, NaN or +inf -> the walk 1.5 (running false): ClipRate(1.5, 0) = 1.0,
    ClipRate(3.0, -1 | NaN | inf) = 2.0; a speed NaN or +inf -> 1.
[l] THE JOG (2026-12-17; mob1-jog was "gait unmeasured" on many figures): 25 keys (f = 0 … 24, 24 steps, 0.8 s),
    belt b = 10 cm a frame; the left foot and toe planted on the keys 0 … 4, the right ones on 12 … 17, every other
    key 10 cm higher (in the air). Ground index floor(0.05 * 24) = 1 -> the planted height. Weights: a planted key
    whose neighbour is lifted has vy = 10 / (2/30) = 150 cm/s >= 30 -> 0 (left key 4, right keys 12 and 17); the
    lifted keys are 10 cm over -> 0. Full keys: left 0 … 3, right 13 … 16 -> contact steps 0, 1, 2 and 13, 14, 15
    = 6, all full. Way 6 * 10 = 60 cm = 0.6 m >= 0.2; contact 6/30 = 0.2 s of 0.8 s = 25 %: refused while the share
    was 30 %, measured since it is 20 %: 0.6 / 0.2 = 3.0 m/s.
    The real clip (clips-licensed mob1-jog, 25 keys at 30 fps) on the K12 figures: contact share 0.25 … 0.29 on Rosi,
    Vallerie, Kira, Mia (refused before) and 0.33 … 0.46 elsewhere; measured now 2.82 … 3.28 m/s (the probe behind
    this fix, not a check: the licensed clips are not in the fixtures).
[m] THE UNMEASURED FALLBACK KNOWS THE GAIT KIND (2026-12-17): with no usable g, ClipRate rates the order's speed
    against the nominal speed of the clip's gait kind — NpcWalk.RunSpeed 3.5 for a clip that plays the running pose
    (FigureManager.PlaysRunClip: the PLAYED clip's movement pose is "running"), else NpcWalk.WalkSpeed 1.5. Before,
    every clip was rated against the walk: an unmeasured jog at the run 2.52 played at 2.52 / 1.4 = 1.8 on a clip
    whose feet run ~3.2 m/s on their own (it looked far too fast).
      ClipRate(3.5, null, running)  = 3.5 / 3.5 = 1.0
      ClipRate(3.5, null, walk)     = 3.5 / 1.5 = 2.333333  (the walk take standing in for the run)
      ClipRate(1.5, null, running)  = 1.5 / 3.5 = 0.428571
      ClipRate(3.5, 0, running)     = 1.0                    (an unusable g falls back to the kind)
      ClipRate(3.5, 3.2, either)    = 3.5 / 3.2 = 1.09375   (a measured g wins over the kind)
```
