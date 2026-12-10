# follow_formation

- Origin: none — native-first derivation (plan `2026-12-08-client-ausfuehrung-e6`, Task 1 [F]; spec
  `2026-11-25-client-ausfuehrung-design.md` § 5h "a row behind the leader, offset sideways", plan decision 10)
- Executed by: `scripts/smoke_travel_orders.py` (the server's `motion_orders.formation_slot`,
  `travel_orders.slot_point` and `travel_orders.inward_slot_point`) and `native/tests/FollowTrailTests.cs`
  (`FollowFormation.Slot`, `FollowTrail.SlotPoint`, `FollowTrail.InwardSlotPoint`; the trail wiring follows in
  plan E6 Task 5; `inwardSlotPoint` is plan E7 Task 7, I2)
- Vectors: `shared/test-vectors/follow_formation.json`

## Derivation

```text
formationSlot(i) = (back, side): back = FOLLOW_ROW_M * (i // 2 + 1) with FOLLOW_ROW_M 1.2,
side = +FOLLOW_SIDE_M (0.6) for an even i, -0.6 for an odd i — rows of two behind the leader.
[F1] i 0: 1.2 * 1 = 1.2, even -> (1.2, 0.6).
[F2] i 1: 1 // 2 = 0 -> 1.2, odd -> (1.2, -0.6).
[F3] i 2: 2 // 2 = 1 -> 2.4, even -> (2.4, 0.6).
[F4] i 3: 3 // 2 = 1 -> 2.4, odd -> (2.4, -0.6).
[F5] i 4: 4 // 2 = 2 -> 3.6, even -> (3.6, 0.6).

slotPoint(prefix, pos, i, heading) — the follower's place: the polyline pts = prefix + [pos]
(the walked part of the leader's route, ending at the leader), the point B that lies `back` metres
back along pts from its END (zero-length segments skipped), plus side * n, where n is the left
normal (-dz, dx) / |d| of the segment B lies on, d = its direction of travel. When pts is shorter
than `back` (or has no length at all), B continues straight behind the polyline's first point:
B = first - u * (back - walked), u = the direction of the first segment with length, else the
normalised `heading` (the direction of the route's first segment), else +x; n = the left
normal of u.
[P1] prefix (0,0)-(10,0), pos (10,0), i 0 -> back 1.2, side +0.6. pts (0,0),(10,0),(10,0):
     the last segment has no length; 1.2 m back on (0,0)-(10,0) is B = (8.8, 0); d = +x,
     n = (-0, 1) = (0, 1) -> (8.8, 0 + 0.6) = (8.8, 0.6).
[P2] same, i 3 -> back 2.4, side -0.6: B = (7.6, 0) -> (7.6, -0.6).
[P3] no prefix, pos (10,0), heading +x (the first segment runs +x), i 0: pts = (10,0) alone,
     walked 0 < 1.2 -> B = (10,0) - (1,0) * 1.2 = (8.8, 0), n = (0,1) -> (8.8, 0.6) = [P1].
[P4] same, i 3 -> B = (10,0) - (1,0) * 2.4 = (7.6, 0) -> (7.6, -0.6) = [P2].
[P5] prefix (9,0)-(10,0), pos (10,0), i 2 -> back 2.4, side +0.6: walked 1 < 2.4, u = +x from the
     first segment, B = (9,0) - (1,0) * 1.4 = (7.6, 0) -> (7.6, 0.6).
[P6] prefix (0,0),(10,0),(10,10), pos (10,10), i 0 -> back 1.2: on the last segment (10,0)-(10,10)
     B = (10, 8.8); d = +z = (0,1), n = (-1, 0) -> (10 - 0.6, 8.8) = (9.4, 8.8).

inwardSlotPoint(prefix, pos, i, heading) — the slot mirrored to the front (plan E7 Task 7, I2: an
arriving follower whose slot behind the leader lies outside the leader's location takes the slot INSIDE,
ahead of the leader): pos + back * d + side * n, d = the direction of the LAST segment with length of
prefix + [pos] (zero-length segments skipped), else the normalised heading, else +x; n = (-d_z, d_x)
(the same left normal as slotPoint). Rounded to 3 decimals.
[I1] prefix (-10,0), pos (0,0), i 0 -> back 1.2, side +0.6: the last segment (-10,0)-(0,0), d = (1, 0),
     n = (0, 1) -> (0 + 1.2, 0 + 0.6) = (1.2, 0.6).
[I2] same, i 1 -> side -0.6 -> (1.2, -0.6).
[I3] no prefix, pos (0,0), heading (0,1), i 0: no segment, d = (0, 1), n = (-1, 0)
     -> (0 + 0, 0 + 1.2) + 0.6 * (-1, 0) = (-0.6, 1.2).
[I4] no prefix, no heading, pos (5,5), i 2 -> back 2.4, side +0.6: d = +x, n = (0, 1)
     -> (5 + 2.4, 5 + 0.6) = (7.4, 5.6).
[I5] prefix (0,0),(10,0),(10,10), pos (10,10), i 0: the segment (10,10)-(10,10) has no length, the
     last one with length is (10,0)-(10,10), d = (0, 1), n = (-1, 0) -> (10 - 0.6, 10 + 1.2) = (9.4, 11.2).
```
