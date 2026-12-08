# travel_track

- Origin: none — native-first derivation (plan `2026-12-08-client-ausfuehrung-e6`, Task 1 [J]/[W]; spec
  `2026-11-25-client-ausfuehrung-design.md` § 5h, plan decisions 3, 4 and 6)
- Executed by: `scripts/smoke_travel_orders.py` (the server's `travel_engine.journey_state` and
  `motion_orders.travel_window`); the native port `TravelTrack` follows in plan E6 Task 3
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
