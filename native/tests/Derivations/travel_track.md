# travel_track

- Origin: none — native-first derivation (plan `2026-12-08-client-ausfuehrung-e6`, Task 1 [J]/[W]; spec
  `2026-11-25-client-ausfuehrung-design.md` § 5h, plan decisions 3, 4 and 6)
- Executed by: `scripts/smoke_travel_orders.py` (the server's `travel_engine.journey_state` and
  `motion_orders.travel_window`; the `merge` cases are native-only) and `native/tests/TravelTrackTests.cs`
  (`TravelTrack`: `journeyState`, the `travelWindow` results as merge input, `merge`; `TravelClock`), plus
  `native/tests/TravelRefineTests.cs` (the shown normal [N])
- Vectors: `shared/test-vectors/travel_track.json`

## Derivation

```text
journeyState(waypoints, started_at_s, now_s) — the position on a baked route at a motion second.
Waypoints are [x, z, t_cum], t_cum in real seconds from started_at_s. tau = now - started.
Rules (travel_engine.journey_state): tau < 0 -> the FIRST point (before any zero-time leg);
tau >= t_cum[-1] -> the LAST point, arrived; else the segment i with t_i <= tau < t_(i+1)
(zero-time segments skipped), pos = p_i + (p_(i+1) - p_i) * (tau - t_i) / (t_(i+1) - t_i);
remaining_s = max(0, t_cum[-1] - tau) (a delayed start included).

Route W = [[0,0,0],[10,0,10],[10,10,20]], started 100: segment 0 (0,0)->(10,0) in 10 s,
segment 1 (10,0)->(10,10) in 10 s, 1 m/s, total 20 m.
[J1] now 95: tau -5 < 0 -> (0,0), seg 0, not arrived, remaining 20 - (-5) = 25.
[J2] now 105: tau 5, segment 0, frac 5/10 -> (5,0), remaining 15, progress 5 m.
[J3] now 115: tau 15, segment 1, frac (15-10)/10 = .5 -> (10,5), remaining 5, progress 10 + 5 = 15 m.
[J4] now 125: tau 25 >= 20 -> (10,10), arrived, remaining 0, seg = len - 2 = 1, progress = total = 20.
Seat leg S = [[1,1,0],[0,0,0],[10,0,10]] (the seat (1,1) as a zero-time first point), started 100.
[J5] now 100: tau 0 is not < 0, so no clamp to the seat; segment 0 has span 0 -> skipped;
     segment 1 has t 0..10, frac 0 -> (0,0), seg 1, remaining 10. The point at t = 0 is the
     LAST point with t = 0.

travelWindow(block, now_s) — the window a non-participant sees (plan E6 decision 4), back 5 s,
ahead 30 s of route time: lo = max(0, tau - 5), hi = max(0, tau + 30), both clamped to
t_cum[-1]. The window holds an interpolated edge point at lo when lo lies strictly inside a
segment, every waypoint with lo <= t <= hi (in route order, so the points of a zero-time leg
keep their order), and an interpolated edge point at hi when hi lies strictly inside a segment.
An edge point lies exactly on the route; its time is the edge. t stays route seconds.
[W1] W, now 108: tau 8, lo 3, hi 38 -> clamped 20. lo 3 inside segment 0 -> (3,0) at t 3;
     waypoints with 3 <= t <= 20: (10,0,10), (10,10,20); hi = 20 is the last waypoint itself, no
     extra edge point. -> [[3,0,3],[10,0,10],[10,10,20]].
[W2] W, now 95: tau -5, lo max(0,-10) = 0, hi 25 -> 20: every waypoint -> the whole route.
[W3] L = [[0,0,0],[100,0,100]], now 150: tau 50, lo 45, hi 80, both strictly inside the only
     segment: (45,0) at 45, (80,0) at 80; no waypoint between them, the goal (100,0) is not in
     the window -> [[45,0,45],[80,0,80]].
[W4] S, now 100: tau 0, lo 0, hi 30 -> 10: the seat (1,1,0) and (0,0,0) both have t 0 >= lo,
     kept in route order, then (10,0,10) -> [[1,1,0],[0,0,0],[10,0,10]].
[W5] W, now 200: tau 100, lo 95 -> clamped 20, hi 130 -> 20: only (10,10,20).
```

## Merge, clock and shown normal (plan E6 Task 3, decision 6)

```text
merge(started_at_s, windows, now_s) — TravelTrack built from windows[0], every later window merged in
(TravelTrack.Merge), then read at now. Windows are cuts of ONE piecewise linear function t -> (x, z):
Merge inserts each point sorted by t (equal t: insertion order, only on a seat leg) and drops a point
within 1e-6 s of a point the track already held. The known coverage is a set of sections [t_first,
t_last], one per window, overlapping sections joined. A gap between two sections is not bridged: a
time inside it holds at the END of the section before it (the section t reached first), seg = the
segment ending at that point. covered_until_s = started + the last point's t (motion seconds).
points = the merged point count.
[M1] started 0, windows [[45,0,45],[80,0,80]] and [[75,0,75],[100,0,100]]: points t 45, 75, 80, 100
     (4), sections [45,80] u [75,100] = [45,100]. now 90: segments 45-75 (0), 75-80 (1), 80-100 (2);
     90 in segment 2, frac (90-80)/20 = .5 -> (90,0), seg 2, not arrived; covered 0 + 100 = 100.
[M2] started 0, windows [[0,0,0],[10,0,10]] and [[40,0,40],[50,0,50]]: points 0, 10, 40, 50 (4),
     sections [0,10] and [40,50] (a gap 10..40). now 20 lies in the gap -> hold at the end of [0,10]:
     (10,0), the segment ending there is 0; not arrived; covered 50.
[M3] the same, now 45: inside [40,50], segments 0-10 (0), 10-40 (1), 40-50 (2); frac (45-40)/10 = .5
     -> (45,0), seg 2.
[M4] started 100, the seat-leg window [[1,1,0],[0,0,0],[10,0,10]] twice: every point of the second
     copy lies within 1e-6 s of a held one -> still 3 points. now 105, tau 5: segment 0 has span 0
     (skipped), segment 1 runs t 0..10, frac .5 -> (5,0), seg 1; covered 100 + 10 = 110.
[M5] [M2] plus [[5,0,5],[45,0,45]]: points 0, 5, 10, 40, 45, 50 (6); sections [0,10] u [5,45] u
     [40,50] = [0,50], no gap left. now 20: segments 0-5 (0), 5-10 (1), 10-40 (2); 20 in segment 2,
     frac (20-10)/30 = 1/3 -> (10 + 30/3, 0) = (20,0), seg 2; covered 50.
     (The [W] cases replayed natively: a track built from a [W] window agrees with the full route at
     every window point and every midpoint between two of them, and covered_until_s = started + the
     window's last t, e.g. [W3] 100 + 80 = 180.)

TravelClock — the shown travel time (decision 6, clock). Per frame Step(motionNow, dt, frozen) with
motionNow the frame's motion clock: frozen -> Shown stays, nothing else. Else predicted = Shown + dt,
e = motionNow - predicted; |e| > SnapS (2.0) -> Shown = motionNow, Snapped; else
Shown = predicted + clamp(e, -RateMax*dt, +RateMax*dt), RateMax 0.2 (at most 20 % fast or slow).
[C1] Shown 0, dt 0.1, frame k (1..50) at motionNow 1.0 + 0.1 k: k 1 -> predicted 0.1, e 1.0 ->
     +0.02 -> Shown 0.12. Each frame Shown gains 0.12 and the clock 0.1, so e shrinks by 0.02:
     e_k = 1.0 - 0.02 (k - 1) >= 0.02 > 0, the clamp 0.02 holds every frame, Shown_k = 0.12 k.
     k 50: Shown 6.0 = motionNow 1.0 + 5.0 -> e 0 after 5 s (1.0 / 0.2 = 5 s). Never Snapped.
[C2] Shown 10, dt 0.1, motionNow 7.1: predicted 10.1, e -3.0, |e| > 2 -> Snapped, Shown 7.1.
[C3] e exactly -2.0 (Shown 10, motionNow 8.1): |e| = 2.0 is not > 2 -> Shown 10.1 - 0.02 = 10.08.
[C4] frozen, Shown 10, motionNow 50 (e 40): Shown stays 10, not Snapped.

Shown normal (TravelRefine.Turn, review R2 N7) — the drawn normal turns along the shortest arc
toward the raw segment normal (TravelTrack.SegmentNormalAt) by at most (pi/2) * ds for ds metres
walked; exactly pi apart turns counter-clockwise (the angle atan2(z, x) grows). The target of a
step is the normal of the segment at the step's MIDDLE time (the segment walked during it).
Single corner W = [[0,0,0],[10,0,10],[10,10,20]] (1 m/s), the shown normal (0,1) at t 10:
[N1] t 10: nothing walked yet -> (0,1).
[N2] t 10.5: 0.5 m on segment 1 (normal (-1,0), 90 deg further) -> 0.5 * 90 = 45 deg turned:
     angle 135 deg -> (cos 135, sin 135) = (-0.7071, 0.7071).
[N3] t 11: 1 m -> 90 deg -> (-1, 0) (the target reached, no overshoot).
Two corners 0.3 m apart, D = [[0,0,0],[10,0,10],[10,0.3,10.3],[20,0.3,20.3]]: normals (0,1) ->
(-1,0) -> (0,1); steps of ds 0.02 m (<= 0.0233 m, the 60-Hz step at 1.4 m/s), 15 steps per 0.3 m.
[N4] after 0.3 m from the first corner (t 10.3): 0.3 * 90 = 27 deg turned -> angle 117 deg.
[N5] at the segment change no jump: the target is (0,1) now, the angle stays 117 deg (the shown
     normal is state, not the previous segment's normal).
[N6] 0.3 m further (t 10.6): 27 deg back -> 90 deg = (0, 1).
[N7] the largest change per step: (pi/2) * 0.02 = 0.0314 rad; at the 60-Hz step ds 0.0233 m:
     (pi/2) * 0.0233 = 0.0366 rad (one Turn from (0,1) toward (-1,0) by ds 0.0233).
```

## Late start, trim and the segment cursor (plan E7 Task 4)

```
Late start (OrderPlayer, M7). A travel read with lag = motion_now - issued > LagFreshS (2 s) is a
late start. Its first StepTravel compares the shown point P with Q = track.At(clock.Shown) taken
BEFORE this frame's clock step, i.e. the track point at the motion second of the accepting read
(the time P was shown at). |P - Q| > 0.01 m -> the blend (P, now) over PairBlend.BlendS 0.4 s:
drawn = P + (Q(t) - P) * k, k = (now - start) / 0.4, Q(t) the track point of the frame.
Route R = [[0,0,0],[1000,0,1000]] from motion 100 (1 m/s +x): Q(m) = (m - 100, 0). Issued 100,
read at motion 110 (lag 10 s), frames at client i/60 with motion 110 + i/60, blend start client 0.
[L1] P = (0, 5): frame 0 k 0 -> (0, 5). Client 0.2: k 0.5, Q = (10.2, 0) ->
     (0 + 10.2 * 0.5, 5 + (0 - 5) * 0.5) = (5.1, 2.5). Client 0.4: k 1 -> Q = (10.4, 0). No heal
     (a blend is never clamped, the heal grace does not run during it).
[L2] P = (0, 0), the route's FIRST point, 10 m from Q(110): blends as well -> client 0.2:
     (10.2 * 0.5, 0) = (5.1, 0); client 0.4: (10.4, 0). (Measured against the first track point
     the distance would be 0 and the figure would jump onto Q.)
[L3] P = (10, 0) = Q(110), first frame at client 1/60: |P - Q(110)| = 0 -> no blend, the frame
     draws Q(110 + 1/60) = (10.0167, 0) at once. (Against Q after the frame's step the distance
     would be 1/60 = 0.0167 > 0.01: a 0.4 s blend from a point already on the track.)

Trim (TravelTrack.Trim, M8). cut = (motionS - StartedAtS) - WindowBackS (5 s). Every point with
t < cut is dropped except the last of them (it starts the segment the cut runs through), so At
for any time >= cut reads the same two points as before. Sections ending before the kept point
go; one reaching across it starts at it. Only window tracks are trimmed, at the shown time.
[K1] Straight route x = t, waypoints every second 0..1000, started 0. Windows [tau - 5, tau + 30]
     (clipped to 0..1000, edges interpolated = waypoints here) for tau = 0, 6, ..., 990, Trim(tau)
     after each merge. After merge + trim at tau: the last point before tau - 5 is tau - 6 (the
     previous window reached back to tau - 11), then tau - 5 ... tau + 30 (36 points) -> 37 points;
     the plan's bound 35 s * 1 point/s + 2 edge points + 1 hold point + 1 spare = 39 <= 40.
     An untrimmed track with the same merges agrees on [tau - 5, tau + 30] (± 1e-9): both
     interpolate the same two points there.

Segment cursor (TravelTrack.Locate). The points are in time order (Merge inserts sorted), so every
segment before index c ends at or before t_c: for tau >= t_c the scan from c returns the same
first segment with span > 0 and tau < t1 as the scan from 0. tau < t_c -> scan from 0. Merge and
Trim reset c to 0. [K2] 10 000 random times on a route with zero-time segments, a speed change
and a gap: every answer (pos, seg, arrived, speed, progress) is bit-equal to a fresh track's.
```
