#!/usr/bin/env python3
"""Smoke run for FREE WALKING over ``POST /play/pos``
(Seamless World, E4 task 5).

Runs against a THROWAWAY storage directory — never touches a real world.
Route level: the handler function of ``app/routes/play.py`` is called
directly (a minimal request stand-in supplies the JSON body), so the whole
gate chain runs exactly as it does behind uvicorn — without a server.

WHAT THE ROUTE IS. The metre world has no cells, so it has no compass step
either: the client walks freely and REPORTS where it stands. The server is
not asked for permission per boundary any more, it JUDGES a reported point —
which is why the gates that used to sit on the step have to sit here, all of
them (the E3-C1 lesson: a derived location change that skips the entry gates
is a hole in every rule the world has).

The validation chain, in the order the route applies it:

  1. auth — the logged-in user's active avatar; a party FOLLOWER owns no
     movement at all (403 ``party_follower``, the same sentence
     ``/play/travel`` refuses with),
  2. the numbers are finite (400 — a NaN sails through every later
     comparison and poisons the JSON encoder),
  3. the REASON (plan E4, decision 2): every report names why it is sent —
     one of ``stop``, ``room``, ``action``, ``tick``, ``location``.
     Missing or unknown is a 400 (case [24]), checked after the stamp
     fields; every report with valid fields is counted per reason under
     ``hot_path client_exec_pos_reasons`` (case [27]),
  4. STALE: a report whose ``seq`` is not newer than the last ACCEPTED one is
     dropped SILENTLY (200 ``{ok: false, stale: true}``) — case [21],
  5. THROTTLE BY REASON: a ``tick`` needs ``_POS_REPORT_INTERVAL_S`` = 1.5 s
     since the last accepted report, every event reason only
     ``_POS_EVENT_INTERVAL_S`` = 0.2 s. Excess is dropped SILENTLY (200
     ``{ok: false, throttled: true}``) — case [13],
  6. plausible step against the time elapsed since the LAST ACCEPTED report:
     allowance = max(5 m, 3 × travel_speed × elapsed, 3 × 1.5 m/s × elapsed).
     THREE terms: the floor, the travel-speed term and the free-walk term.
     Both speeds are metres per REAL second — movement runs in real time
     since 2026-11-05, so the game clock's factor is in none of them, and a
     frozen or slow world (factor 0) collects no 409s from an honest walker.
     At the default travel_speed 1.4 m/s the travel term is 4.2 m per elapsed
     second and the free-walk term (the client's walk, 1.5 m/s since
     2026-12-17) 4.5 m per elapsed second (4.2 at the 1.4 m/s from
     2026-12-10, 10.2 at the 3.4 m/s before), so every number below is set by
     the floor or the free-walk rate 4.5. Generous on purpose — this is an
     anti-teleport bound, not a precision anticheat (409 ``too_far`` + the
     last valid point). ``elapsed`` is the CLIENT's own ``t_ms`` difference
     when the report is stamped (clamped from below by
     ``_POS_ELAPSED_FLOOR_S`` = 0.25 s, case [25]), the server's
     processing-time difference when it is not (case [21]),
  7. the LOCATION of the point (``location_at_point``) — derived FIRST,
     because it decides whether the terrain check applies at all,
  8. terrain ``passability_at`` at the reported point, ONLY OUT IN THE
     WILDERNESS (409 ``impassable`` + the last valid point) — inside a placed
     footprint the FOOTPRINT WINS (decision 2026-08-13, case [20]),
  9. the LOCATION TRANSITION derived from the point, through the FULL gate
     (see below),
 10. the SLOPE PROBE AT THE POINT, only when the last point AND the reported
     one lie in the wilderness (plan E4, decision 4): the ground under the
     point against the ground one metre (``_POS_SLOPE_PROBE_M`` =
     ``relief.STEP_DISTANCE_M``) back along the walking direction, through
     ``relief.slope_blocks`` (409 ``too_steep``) — case [23]. Inside a
     footprint the navmesh decides (case [23b]); ``stand_height_at`` is
     never read (case [26]).

THE REASONS IN THIS FILE. Every body carries a ``reason``: the transition
cases ([4]–[11], [15]–[17], [20], [B], [F], [Q], [28]) send ``location``, the
rest ``tick``. Both throttle intervals are 0 outside the cases that are about
the throttle ([13], [25] set the real ones under a fake clock) — the same
setting the file used for the single interval before, so no case has to
sleep for the throttle.

A running journey is CANCELLED by the first accepted report — free walking
overrides travel deliberately (``set_character_pos`` does it: a position
write that is not a travel step ends the journey).

THE TRANSITION GATE. ``location_at_point`` derives the location of the
reported point; compared with the avatar's current one that is one of four
cases:

  * same location, or wilderness → wilderness: accepted, nothing but the
    point is written;
  * ENTRY (derived, different, non-empty): ``boundary_entry.may_enter``
    judges the point against ``worldmap_payload.location_entry_geometry``. A FENCED
    plot (non-empty ``boundary_openings``) requires crossing within
    ``GATE_TOLERANCE_M`` (1.5 m) of a gate (else 403 ``no_opening``). The
    entered room comes from ``room_at_point`` (level-0 room outline, else
    ``__floor__0`` inside the building contour, else ``__ground__``); if that
    room is walled, the point must satisfy ``at_door`` for one of its level-0
    outside doors (|along| ≤ width/2 + 0.3 m, |across| ≤ 1.5 m, else 403
    ``no_door``). Then ``accessible_when`` and ``check_access`` run. The
    location is written through ``save_character_current_location`` (which
    discovers the place) and the derived room replaces the arrival-room
    default;
  * EXIT (current non-empty → empty or another): ``boundary_entry.may_leave``
    with the room the avatar stands in — a fenced plot requires a gate, and
    leaving a walled room requires one of its level-0 outside doors (except
    under the no-trap rule: an unfenced location with zero level-0 outside
    doors lets one leave from any room; ``entry_room`` is never an exit rule)
    — AND ``rules.check_leave``, the rule half every other movement path asks
    before it moves anybody;
  * location → location (adjacent or nested footprints): EXIT check, then
    ENTRY check.

THE WORLD used below (all grass unless painted):

    HALL    (50, 50)   w 10, yaw 0, gate edge 0 at 0.5 → (50, 45) (fenced),
                       rooms ground + foyer + hall (no layouts), entry_room "hall"
    LOCKED  (150, 50)  w 10, gate edge 0 at 0.5 → (150, 45),
                       accessible_when ["has_item:silver_key"]
    GATE    (250, 50)  w 10, gate edge 0 at 0.5 → (250, 45),
                       behind a block rule (action "enter")
    OPEN    (350, 50)  w 10, gate edge 0 at 0.5 → (350, 45) (fenced), NO entry_room
    SQUARE  (0, 200)   w 40, NO gates at all (unfenced), no entry_room
    HUT     (0, 200)   w 8, INSIDE the square, gate edge 2 (south) at
                       0.5 → (0, 204) (fenced), rooms ground + foyer + hall
    BLUFF   (600, 50)  w 10, gate edge 0 (north) at 0.5 → (600, 45), ON
                       PAINTED ROCK
                       (rock x ∈ [596, 604], z ∈ [46, 54] — strictly inside
                       the footprint, so the approach outside stays grass)
    BLDG_B  (100, 100) yaw 0, boundary ±5 × ±3 (x 95..105, z 97..103), NO gates,
                       entry_room "hall":
                       - room "hall": local x -5..1, z -3..3, walled, south
                         outside door (edge "S", at 0.5, w 1.2) → local (-2, 3)
                         → world (98, 103), outward (0, 1), along-limit 0.6 + 0.3 = 0.9 m
                       - room "kitchen": local x 1..5, z -3..3, walled, east
                         outside door (edge "E", at 0.5, w 0.9) → local (5, 0)
                         → world (105, 100), outward (1, 0), along-limit 0.45 + 0.3 = 0.75 m
    PLOT_F  (300, 100) boundary ±20, gate edge 0 at 0.5 → (300, 80) (fenced)
    PLOT_Q  (500, 100) boundary ±20, NO gates (unfenced), walled room "shop"
                       at local ±5, entry_room "shop"
    a deep-water rectangle x ∈ [-10, 10], z ∈ [6, 26]
    a rock rectangle  x ∈ [640, 650], z ∈ [40, 50] (wilderness, case [20])

HAND-DERIVED EXPECTATIONS (the gate points first, since every fenced-plot case
rests on them — ``opening_world_points`` puts the point on the boundary EDGE
the gate names (v6 Nr. 5) and maps local → world through the pin; on a square
edge 0 is the north side (z = −w/2) and edge 2 the south. At yaw 0 the map is
the identity, so HALL's edge-0 gate at 0.5 sits at (50, 50 − 5) = (50, 45)):

  [1] wilderness → wilderness is free: (0, 0) → (0, 3) is accepted with
      ``location_id: ""`` and ``room_id: ""``.

  [2] The deep-water rectangle is a wall: from (0, 3) the point (0, 7) lies
      inside it and is 4 m away — INSIDE the step allowance of case [3], so
      the terrain is really what refuses it → 409 ``impassable``, and the
      answer hands back the LAST VALID point (0, 3) so the client can snap
      the figure onto it. The MESSAGE names the ground it refused on — the
      catalog's display name for `deep_water` is "Deep water", so it reads
      "You cannot walk there — that is Deep water." (finding B1). Plain
      `water` is SWIMMABLE since round 2 of the acceptance — a wall of water
      is its own kind now.

  [3] Anti-teleport. The reports follow each other within milliseconds, so
      both speed terms (3 × 1.4 × elapsed and 3 × 1.5 × elapsed, well under
      0.1 m here) stay far below the floor: max(5, ~0.004, ~0.005) = 5 m.
      (0, 3) → (3, 5) is √(3² + 2²) = 3.606 m ≤ 5 → accepted;
      (3, 5) → (500, 0) is ≈ 497 m > 5 → 409 ``too_far`` + (3, 5) back.

  [4] ENTRY through the gate. Standing at (50, 43.5) (wilderness, north of
      HALL), the reported point (50, 46.4) is inside the footprint
      (x ∈ [45, 55], z ∈ [45, 55]) and |46.4 − 45| = 1.4 m ≤ 1.5 m from the
      gate (50, 45) → accepted. HALL has no room layouts, so ``room_at_point``
      returns ``__ground__`` (NOT ``entry_room`` "hall"), and HALL joins
      ``known_locations`` — arrival discovers.

  [5] The same step 20 cm further in is refused: (50, 46.6) is 1.6 m > 1.5 m
      from the gate → 403 ``no_opening`` + the last valid point.

  [6] ``accessible_when`` is a WALL, not a hint (backend-status-3d.md,
      bdd8598): the entry at (150, 46.4) — 1.4 m from LOCKED's gate — is
      refused with 403 ``not_accessible`` without the silver key and accepted
      with it in the inventory.

  [7] A block rule (action "enter") on GATE refuses the entry at
      (250, 46.4) with 403 ``block_enter`` and the RULE's own sentence.

  [8] LEAVING is ``may_leave``. Standing in fenced HALL's room "foyer" at
      (50, 52), the reported point (50, 56) leaves over the south edge — 11 m
      from the only gate → 403 ``leave_blocked``.

  [9] From the ground ACROSS THE GATE it works: standing on ``__ground__`` at
      (50, 46), the point (50, 44) is 1 m ≤ 1.5 m from the gate (50, 45) →
      accepted, and the avatar stands in the wilderness afterwards (location
      and room both empty).

  [10] ``entry_room`` is no longer an exit rule: standing in "hall" at
      (50, 52) in fenced HALL, the southern point (50, 56) is 11 m from the
      gate → 403 ``leave_blocked``.

  [11] Fenced OPEN (gate at (350, 45), no ``entry_room``): standing on OPEN's
      ground at (350, 52), (350, 56) is 11 m from the gate → 403
      ``leave_blocked``.

  [12] A running journey dies with the first accepted report: after
      ``POST /play/travel`` the profile holds a journey and a movement
      target; one accepted point later both are gone.

  [13] THE THROTTLE BY REASON (plan E4, decision 2), on a FAKE clock
      (``time.monotonic`` is replaced for the case and restored after it, so
      no machine speed can move the outcome — E7 finding B5) with the real
      intervals, ``tick`` 1.5 s and events 0.2 s, and steps of 0.5 m (far
      inside the 5 m floor, so only the throttle decides):
        t = 0.00  tick  (0, 0.5)  accepted (park forgot the report clock),
        t = 1.00  tick  (0, 1.0)  1.00 < 1.5  -> throttled,
        t = 1.60  tick  (0, 1.0)  1.60 >= 1.5 -> accepted,
        t = 1.75  stop  (0, 1.5)  0.15 < 0.2  -> throttled,
        t = 1.85  stop  (0, 1.5)  0.25 >= 0.2 -> accepted — exactly the
                  client's minimum spacing of 0.25 s, which the event
                  interval stays 50 ms under (second review K4).
      A throttled report writes nothing: after t = 1.00 the avatar still
      stands on (0, 0.5).

  [14] A party follower is refused with 403 ``party_follower``; a non-finite
      coordinate is a 400.

  [15] An UNFENCED location (no ``boundary_openings``) has a freely walkable
      boundary: SQUARE spans x, z ∈ [−20, 20] around (0, 200), so (0, 185) is
      inside it and 15 m from every corner → accepted, room ``__ground__``.
      The rule gates still run and the place is discovered on arrival.

  [16] Nested footprints. HUT (8 m, fenced, south gate at (0, 204)) sits
      inside SQUARE (40 m, unfenced) on the same centre, so HUT covers
      z ∈ [196, 204] and ``location_at_point`` gives the SMALLEST match:
      (0, 200) is the hut, (0, 205.2) is the square. Walking out of the hut
      from ``__ground__`` is an EXIT plus ENTRY in ONE report —
      |205.2 − 204| = 1.2 m ≤ 1.5 m from HUT's gate, and SQUARE is unfenced
      → accepted into SQUARE (``__ground__``). The way BACK requires HUT's
      gate: (0, 203) (1 m from (0, 204)) is let in (room ``__ground__``) and
      (0, 197) (7 m from (0, 204)) is refused with 403 ``no_opening``.

  [17] ``rules.check_leave`` is a gate here too. The geometry of case [9]
      verbatim (from ``__ground__`` across HALL's gate), but with a block rule
      ``action="leave"`` on HALL: 403 ``block_leave`` with the rule's own
      sentence. Every other movement path asks that rule (travel route,
      ticker, SetLocation skill, scheduler); walking out must not be the one
      hole in it.

  [18] Walking WAKES a sleeping avatar — the same rule ``/play/enter-room``
      and ``/play/travel`` apply. A REFUSED report wakes nobody: it moved
      nobody.

  [19] The allowance follows REAL time. The game clock stands (factor 0)
      for this run, and that changes nothing: after 1.3 s the travel term
      is 3 × 1.4 × 1.3 = 5.46 m and the free-walk term 3 × 1.5 × 1.3 = 5.85 m,
      so a 5.05 m step — outside the bare floor — is allowed (5.05 / 4.5 =
      1.122 s is the least wait; 5.05 / 4.2 = 1.202 s at the 1.4 m/s walk of
      2026-12-10, 0.55 s and 3 × 3.4 × 0.55 = 5.61 m at the 3.4 m/s before); the
      next report has elapsed ≈ 0, the allowance is the floor again, and
      20 m is far outside it.

  [20] FOOTPRINT WINS (decision 2026-08-13, acceptance finding B1 — and the
      prerequisite for E8's plateau, where the ground under a footprint is
      levelled). Painted terrain judges the WILDERNESS; inside a placed
      footprint it is not asked at all. BLUFF sits at (600, 50) with 10 m
      width, so it covers x, z ∈ [595, 605] × [45, 55], and the rock is
      painted x ∈ [596, 604], z ∈ [46, 54] — strictly inside it, so the
      approach from the north stays grass. Three probes, and the middle one
      is the counter-probe that would have failed under the old order:
        a) the ROCK IS REALLY THERE: ``passability_at(600, 46.4)`` is False
           and ``kind_at`` says "rock" — without this line the case could
           pass on a world where nothing was painted at all;
        b) entering at (600, 46.4) — 1.4 m ≤ 1.5 from the gate (600, 45),
           and on that very rock — is ACCEPTED, room ``__ground__``; walking
           on within the place to (600, 48) (1.6 m, deeper into the rock) is
           accepted too: the ground inside is nobody's gate;
        c) DELETE the location and report the identical point from the
           identical parking spot: now it is wilderness rock and comes back
           409 ``impassable`` with the catalog's name ("Rock").
      Plus the wilderness half, untouched: a rock patch x ∈ [640, 650],
      z ∈ [40, 50] with no location anywhere near it refuses (645, 42).

  [21] THE ORDERING PAIR ``seq`` + ``t_ms`` (2026-08-23) — the answer to the
      snap-back loop a BLOCKED EVENT LOOP produces. The client gives a report
      8 s and then aborts it, but the request keeps running on the server and
      is processed late; taken as the newest point it drags the server's
      baseline seconds behind the figure, and every honest report after it
      looks like a 12 m stride in 0.4 s. Four probes (the game clock stands
      at factor 0, which no term of the allowance reads):
        a) two stamped reports, ``seq`` 1 then 5, land the avatar on
           (800, 803) — plain wilderness grass, nothing near it;
        b) THE LEFTOVER: ``seq`` 2 at (800, 802). One metre away, grass, in
           the wilderness — it would sail through every single gate, which is
           the point: only the ORDER refuses it. Answer 200
           ``{ok: false, stale: true}``, and the stored point stays
           (800, 803). No correction is sent, so nothing snaps back;
        c) THE STALLED SERVER: the client walked 20 m while the loop was
           blocked for 5 s and its clock says so (``t_ms`` 2000 → 7000), while
           the gap between the two handler runs is ≈ 0. Client-measured
           elapsed 5.0 s → allowance max(5, 3 × 1.4 × 5.0, 3 × 1.5 × 5.0)
           = max(5, 21, 22.5) = 22.5 m, and
           20 m is inside it → accepted (3 s and 30.6 m at the 3.4 m/s before
           2026-12-10; 3 s now gives 13.5 m < 20);
        d) THE COUNTER-PROBE, the same 20 m from the same point with NO stamp:
           elapsed is the server's ≈ 0, the allowance falls back to the 5 m
           floor and it is refused ``too_far`` — which is both halves at once,
           the proof that (c) was really the client's clock and the proof that
           an unstamped client is judged exactly as before (a 2 m step right
           after it is accepted, so what refuses is the distance and not a
           block).
      Plus the RELOAD: A/40 at 90000 ms is replaced by B/1 at 30 ms.
      B is a new session token, so its first report has no time or order
      baseline; 1 m of displacement is accepted. A stays retired until restart.

  [22] ONE REPORT AT A TIME PER AVATAR, AND THE SECOND IS DROPPED
      (2026-08-24). The route hands everything after the body parse to the
      threadpool, so the event loop stops being the thing that serialized two
      reports of the same avatar. What serializes them now is a per-avatar
      lock — taken WITHOUT WAITING: parking each contended one on the lock would tie a
      threadpool worker to it (the shared executor is what the move off the
      event loop was meant to protect), while the point it carries is stale by
      the time the lock is free anyway. So with the avatar's lock taken by the
      test, a report started in another thread comes back AT ONCE with 200
      ``{ok: false, superseded: true}`` and writes nothing — the client reads
      every ``ok: false`` the same way (not taken, report again), and the report after the release is an ordinary
      acceptance. Two DIFFERENT avatars get two different locks, which is what
      keeps two players out of each other's way.

  [23] THE SLOPE PROBE AT THE POINT, wilderness only (plan E4, decision 4;
      second review W1). ``relief.ground_at`` is patched for the case to
      g(x, z) = 0 for x <= 1000 and 2·(x − 1000) beyond, on the line
      z = −500, far from every location. The probe is
      dh = g(p) − g(p − 1.0·d) with d the unit vector from the last point to
      the reported one, judged by ``slope_blocks(dh, 1.0, max_step, 40)``;
      at dist = 1.0 the step rule (``dist < STEP_DISTANCE_M``) is false, so
      only the slope limit counts:
        a) park (999, −500), tick to (1001, −500): d = (1, 0), probe point
           (1000, −500), dh = 2.0 − 0 = 2.0 over 1.0 m, atan(2.0) = 63.43° >
           40 -> 409 ``too_steep`` with the SLOPE sentence and (999, −500)
           back;
        b) park (1002, −500), tick to (1001, −500): d = (−1, 0), probe point
           (1002, −500), dh = 2.0 − 4.0 = −2.0 -> a descent, accepted;
        c) second patch g = tan(39°)·(x − 1000) = 0.80978·(x − 1000): park
           (1000, −500), tick to (1001, −500): dh = 0.80978 over 1.0 m =
           39° <= 40 -> accepted. (The old 0.5 m probe would have read
           dh = 0.405 > 0.4 over 0.5 m and refused it as a STEP — W1.)
        d) ``game.max_step_height_m`` = 0.2, the same 39° report -> still
           accepted: no step rule at 1.0 m;
        e) the same point (1001, −500) once more with another ``yaw``: the
           distance is 0, there is no direction, no probe — accepted, and
           ``ground_at`` was not asked at all (a call counter stays 0).
      THE DIRECTION is the report's ``dir`` (the client's walking direction
      over its last 0.25 m, unit vector (sin dir, cos dir)); a)–c) send it
      (EAST = π/2, (1, 0); b) −π/2). Without ``dir`` the chord last → reported
      point stands in for it only up to ``_POS_SLOPE_CHORD_MAX_M`` = 1.5 m
      (closing review E4, Important 1: over 2 s of walking the chord is not the
      step). Second patch g = tan(50°)·(x − 1000), tan(50°) = 1.19175:
        f) zigzag: legs at 60° to the fall line rise atan(1.19175·cos 60°) =
           atan(0.59588) = 30.79° <= 40. Park (1000, −500), report (1002, −500)
           with the last leg's dir 5π/6 = (0.5, −0.866): probe point
           (1001.5, −499.134), dh = 1.19175·0.5 = 0.59588 -> accepted, though
           the chord points straight up the 50° fall line. RED: the same
           report with dir EAST: dh = 1.19175 over 1.0 m, 50° > 40 -> 409;
        g) the same 2.0 m chord without dir: 2.0 > 1.5 -> no probe, accepted,
           ground_at not asked (counter 0);
        h) park (1000, −500), report (1001, −500) without dir: chord 1.0 <=
           1.5 -> probe along it, 50° > 40 -> 409 ``too_steep``;
        i) dir "x" or true -> 400 "dir must be a number", NaN -> 400
           "dir must be finite".

  [23b] INSIDE A FOOTPRINT NO HEIGHT REFUSAL. The old refusal of 5cc2caebb:
      YARD (40 m at (1000, 1000), no openings) carries a stubbed walkable
      block of 0.8 m at (1010, 1000) (``model_surface._scene_specs``); park
      (1009.3, 1000), report (1010, 1000) — on 5cc2caebb that was 0.8 m over
      0.7 m, 409 ``too_steep`` as a STEP. Both points lie in YARD, so the
      probe does not run (decision 4: the navmesh decides in a footprint) ->
      200, accepted.

  [24] THE REASON IS REQUIRED. Without ``reason`` -> 400 with the detail
      "reason must be one of stop, room, action, tick, location"; "walk" ->
      the same 400; each of the five reasons, each in a session of its own
      (a new token takes over, so no baseline is shared) -> 200 ``ok``.

  [25] THE ELAPSED FLOOR IS 0.25 s (decision 3). A new session at (0, −100)
      with ``t_ms`` 1000 is accepted without a baseline. A ``stop`` with
      ``t_ms`` 1100 to (6, −100), the fake clock 0.3 s later (0.3 >= 0.2,
      not throttled): elapsed = max(0.25, 0.1) = 0.25 s, allowance =
      max(5, 3·1.4·0.25 = 1.05, 3·1.5·0.25 = 1.125) = 5 m, and 6 > 5 -> 409
      ``too_far``. The same step to (4.9, −100) (4.9 <= 5) is accepted.
      Clamped at ``_POS_REPORT_INTERVAL_S`` = 1.5 s instead, the allowance
      would have been 3·1.5·1.5 = 6.75 m and the 6 m jump accepted.

  [26] NO ``stand_height_at``. ``app.core.model_surface.stand_height_at`` is
      replaced for the WHOLE run by a function that records the call and
      raises; every case above runs green and the record stays empty. (The
      reader itself keeps its checks in
      ``scripts/smoke_walk_gate_scene_cache.py`` [S7]/[S8].)

  [27] THE REASON COUNTER. ``hot_path_stats.count`` is replaced by a
      recorder for the case: three valid reports ``tick``, ``stop``,
      ``tick`` count ``client_exec_pos_reasons`` as tick: 2, stop: 1, each
      with ``flush=False`` (the route runs in the threadpool, but the flush
      stays with the next ordinary count); a 400 without ``reason`` counts
      nothing.

  [28] A ROOM CHANGE WRITES NO SERVER STAND POINT FOR THE AVATAR (decision
      5b, second review B1). Fixture B (below): park (106.2, 100), a STAMPED
      ``location`` report (session "sess28AAAA", seq 1) to (104.6, 100) enters
      "kitchen" through its east door (case [B3]). The position write puts
      the avatar into Fixture B's arrival room "hall" first (``entry_room``),
      so writing the room at the point, "kitchen", is a REAL room change —
      afterwards the avatar's snapshot holds pos (104.6, 100) and origin
      {session "sess28AAAA", seq 1}, the report's own. On cef52b225 that room
      write ran ``stand_up``, which moved the avatar off the point 0.4 m in
      front of the wall and cleared the origin (null). Then
      ``POST /play/enter-room`` (the route function) into "hall" with
      ``walked: true`` (the native client after a door): pos and origin stay
      those of the report. COUNTER-PROBE: a party follower standing at
      (103, 100) in "kitchen" is dragged into "hall" and DOES get a stand
      point — "hall" spans world x [95, 101], so its new x is <= 101 and its
      origin is null. SECOND COUNTER-PROBE (review Important 1, the HUD
      "Follow" button moves no figure): party left, a walked enter-room back
      into "kitchen" keeps the point (104.6, 100) and its origin; then
      enter-room into "hall" WITHOUT ``walked`` stands the avatar up inside
      "hall" — x <= 101, origin null — so room and point agree.

  [29] A party LEADER's accepted report walks its free follower (plan E7
      Task 7): the avatar parked at (1000, 1000) in YARD, a follower at
      (1003, 1000) beside it, the party formed; a first report (a tick) at
      (1000, 1002) with ``dir`` 0 — heading (sin 0, cos 0) = (0, 1). The trail
      has no segment yet, so slot 0 lies 1.2 m back along the heading plus
      0.6 along n = (-1, 0): (1000 - 0.6, 1002 - 1.2) = (999.4, 1000.8).

  [B] Building outside doors on Fixture B at (100, 100), yaw 0, unfenced:
      hall south door (98, 103), outward (0, 1), w 1.2 (|along| ≤ 0.9, |across| ≤ 1.5);
      kitchen east door (105, 100), outward (1, 0), w 0.9 (|along| ≤ 0.75, |across| ≤ 1.5).
        [B1] (98, 104.2) → (98, 102.6): along 0.0 ≤ 0.9, across -0.4 (|0.4| ≤ 1.5)
             → accepted, room "hall".
        [B2] (99.2, 104.2) → (99.2, 102.6): along 1.2 > 0.9, across -0.4
             → 403 ``no_door``.
        [B3] (106.2, 100) → (104.6, 100): along 0.0 ≤ 0.75, across -0.4 (|0.4| ≤ 1.5)
             → accepted, room "kitchen".
        [B4] in "kitchen" (104.6, 100) → (105.8, 100): along 0.0 ≤ 0.75, across 0.8 ≤ 1.5
             → accepted (wilderness).
        [B5] in "kitchen" (104.6, 102) → (105.6, 102.4): along 2.4 > 0.75, across 0.6
             → 403 ``leave_blocked``.
        [B6] in "hall" (101.0, 102.0) → (101.0, 104.0): along 3.0 > 0.9, across 1.0
             → 403 ``leave_blocked``.

  [F] Fenced plot Fixture F at (300, 100), boundary ±20, gate at (300, 80):
      enter (300, 81.4) (dist 1.4 ≤ 1.5) → accepted, room ``__ground__``;
      enter (310, 81) (dist 10.05 > 1.5) → 403 ``no_opening``;
      leave from ``__ground__`` to (310, 79) (dist 10.05 > 1.5) → 403 ``leave_blocked``;
      leave from ``__ground__`` to (300, 79) (dist 1.0 ≤ 1.5) → accepted.

  [Q] Unfenced plot Fixture Q at (500, 100), boundary ±20, walled "shop" at
      local ±5, ``entry_room`` "shop":
      enter (500, 81) (outside "shop") → accepted, room ``__ground__`` (NOT "shop");
      leave from ``__ground__`` to (500, 79) → accepted.

  [ER] ``POST /play/enter-room`` for a room outside the current location while
      standing in the wilderness (location "") → 409
      ``{"reason": "not_in_location", "location_id": ""}``.

NOTE ON THE PARKING HELPER. ``park()`` writes the avatar's point directly
(``set_character_pos``) and forgets the report clock — it is WORLD SETUP, not
a call of the route: walking the 45 m up to HALL through the route would be a
hundred accepted reports and would say nothing the cases above do not. The
first report after a park therefore has no baseline to measure against, which
is exactly the rule the route applies to a fresh session (a takeover, an
admin move): the step check needs a previous ACCEPTED report and skips
without one. Cases [3] and [13] are the ones that supply that baseline.

Usage:  ./.venv/bin/python scripts/smoke_play_pos.py
"""
import asyncio
import math
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
REPO = Path(__file__).resolve().parents[1]

STORAGE = Path(tempfile.mkdtemp(prefix="play-pos-smoke-"))
os.environ["ANIMATION_CLIPS_DIR"] = tempfile.mkdtemp(
    prefix="play-pos-smoke-clips-")

from app.core import paths  # noqa: E402
paths.init(STORAGE)
from app.core import db  # noqa: E402
db.init_schema()

from fastapi import HTTPException  # noqa: E402

from app.core import terrain_query, travel_engine  # noqa: E402
from app.core.party_engine import add_to_party, leave_party  # noqa: E402
from app.core.game_time import GameTime  # noqa: E402
from app.core.timeutils import set_game_factor, set_game_time  # noqa: E402
from app.models import terrain  # noqa: E402
from app.models.account import set_active_character  # noqa: E402
from app.models.character import (  # noqa: E402
    get_character_current_location, get_character_current_room,
    get_character_pos, get_known_locations, get_movement_target,
    is_character_sleeping, save_character_current_room, save_character_profile,
    set_character_pos, set_is_sleeping, set_known_locations)
from app.models.inventory import add_item, add_to_inventory  # noqa: E402
from app.models.rules import add_rule, delete_rule  # noqa: E402
from app.models.world import (  # noqa: E402
    GROUND_ROOM_ID, _load_world_data, upsert_locations, add_location,
    delete_location, update_location_position)
from app.core import avatar_position  # noqa: E402
from app.routes.play import play_enter_room, play_pos, play_travel  # noqa: E402

FAILURES = []
CHECKED = 0

# Game time is the world calendar — a canonical stamp, never a date.
START_GT = GameTime.parse("Y0001-D001T12:00:00")
USER = {"username": "demo", "role": "user"}
AVATAR = "demo_avatar"


def check(label, actual, expected):
    global CHECKED
    CHECKED += 1
    ok = actual == expected
    print(f"  {'✓' if ok else '✗'} {label}: {actual!r}"
          + ("" if ok else f" — expected {expected!r}"))
    if not ok:
        FAILURES.append(label)


def check_true(label, cond, detail=""):
    global CHECKED
    CHECKED += 1
    ok = bool(cond)
    print(f"  {'✓' if ok else '✗'} {label}" + (f": {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


class _FakeRequest:
    """Minimal stand-in: the route only ever awaits ``request.json()``."""

    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload


def patch_location(location_id: str, **fields) -> None:
    """Merge top-level fields into a stored location (rooms, entry_room, …)."""
    data = _load_world_data()
    for loc in data.get("locations", []):
        if loc.get("id") == location_id:
            loc.update(fields)
    upsert_locations(data["locations"], sync_world=True)


def set_map3d(location_id: str, **fields) -> None:
    """Merge fields into a location's map3d blob (boundary, openings).

    A ``plan_width_m`` handed in is DRAWN as the centred square of that edge
    (clockwise in map view) and the width is kept alongside — exactly what
    ``_sanitize_map3d`` stores for such an outline. Since 2026-08-19 the width
    alone is no shape at all: a location without a drawn boundary has no area
    anywhere, so every fixture that wants ground has to say so.
    """
    width = fields.get("plan_width_m")
    if width:
        _h = round(float(width) / 2.0, 2)
        fields.setdefault("boundary", [[-_h, -_h], [_h, -_h],
                                       [_h, _h], [-_h, _h]])
    data = _load_world_data()
    for loc in data.get("locations", []):
        if loc.get("id") == location_id:
            map3d = dict(loc.get("map3d") or {})
            map3d.update(fields)
            loc["map3d"] = map3d
    upsert_locations(data["locations"], sync_world=True)


def place(name: str, x: float, z: float, *,
          entry_room: str = "", width: float = 10.0, edge: int = 0,
          openings: bool = True) -> str:
    """A location at (x, z) with ONE authored fence gate (default: edge 0, the
    NORTH side of the square boundary).

    ``openings=False`` draws none at all — an unfenced plot.
    """
    loc_id = add_location(name=name, description="play/pos smoke")["id"]
    update_location_position(loc_id, x, z)
    set_map3d(loc_id, plan_width_m=width,
              boundary_openings=[{"edge": edge, "at": 0.5, "width_m": 4.0,
                                  "type": "passage"}]
              if openings else [])
    patch_location(loc_id,
                   rooms=[{"id": GROUND_ROOM_ID, "name": "Ground"},
                          {"id": "foyer", "name": "Foyer"},
                          {"id": "hall", "name": "Hall"}],
                   entry_room=entry_room)
    return loc_id


def report(x: float, z: float, seq: int = None, t_ms: float = None,
           session: str = "sessAAAA01", reason: str = "tick", yaw=None,
           dir=None):
    """POST /play/pos → ("ok", payload) or ("refused", (status, detail)).

    ``session``/``seq``/``t_ms`` form the client's report stamp (case [21]) and are only
    put into the body when given — every other case here reports UNSTAMPED,
    which is the behaviour the pair must leave untouched. ``reason`` is always
    sent (``None`` leaves it out, case [24]). Any other exception — such as
    the forbidden ``stand_height_at`` of case [26] — comes back as
    ("error", repr) so the run reports it instead of dying on it.
    """
    payload = {"x": x, "z": z}
    if reason is not None:
        payload["reason"] = reason
    if yaw is not None:
        payload["yaw"] = yaw
    if dir is not None:
        payload["dir"] = dir
    if seq is not None:
        payload["seq"], payload["t_ms"], payload["session"] = seq, t_ms, session
    try:
        return "ok", asyncio.run(play_pos(_FakeRequest(payload), user=USER))
    except HTTPException as exc:
        return "refused", (exc.status_code, exc.detail)
    except Exception as exc:  # noqa: BLE001 — reported as a failing check
        return "error", _Error(repr(exc))


def report_sync(body: dict):
    """The same report through ``take_report`` directly — no event loop,
    for the cases that replace ``time.monotonic`` (the loop reads it too)."""
    try:
        return "ok", avatar_position.take_report(AVATAR, dict(body))
    except avatar_position.PositionRefused as exc:
        return "refused", (exc.status_code, exc.detail)
    except Exception as exc:  # noqa: BLE001
        return "error", _Error(repr(exc))


class _Error(dict):
    """What an unexpected exception comes back as: an empty mapping (so
    ``payload.get(...)`` reads None and the check fails) that ALSO unpacks
    like a refusal ``(status, detail)`` with status 500 (so ``refusal_of``
    reads it too)."""

    def __init__(self, text: str):
        super().__init__()
        self.text = text

    def __iter__(self):
        return iter((500, {"reason": "error", "message": self.text}))

    def __getitem__(self, i):
        return (500, {"reason": "error", "message": self.text})[i]

    def __repr__(self):
        return f"error({self.text})"


class FakeClock:
    """A settable ``time.monotonic`` for the throttle cases: ``at(t)`` puts it
    ``t`` seconds after the case's own zero."""

    def __init__(self):
        self.zero = time.monotonic() + 1000.0
        self.now = self.zero

    def at(self, t: float) -> None:
        self.now = self.zero + t

    def __call__(self) -> float:
        return self.now


def park(x: float, z: float, room: str = "") -> None:
    """World setup, not a move: put the avatar at a point and forget BOTH
    report baselines (the server's clock and the client's ordering pair), so
    the next report is judged like a session's first one."""
    set_character_pos(AVATAR, x, z)
    if room:
        save_character_current_room(AVATAR, room)
    avatar_position._pos_report_at.pop(AVATAR, None)
    avatar_position._pos_client_at.pop(AVATAR, None)
    avatar_position._pos_session_current.pop(AVATAR, None)
    avatar_position._pos_session_retired.pop(AVATAR, None)
    avatar_position._pos_session_seq.pop(AVATAR, None)


def refusal_of(res):
    status, detail = res[1]
    detail = detail if isinstance(detail, dict) else {"message": detail}
    return status, detail.get("reason"), detail.get("pos"), \
        detail.get("location_id"), detail.get("message")


# ── the world ───────────────────────────────────────────────────────────
set_game_factor(0.0)
set_game_time(START_GT)

HALL = place("Smoke Hall", 50.0, 50.0, entry_room="hall")
LOCKED = place("Smoke Vault", 150.0, 50.0, entry_room="hall")
GATE = place("Smoke Gate", 250.0, 50.0, entry_room="hall")
OPEN = place("Smoke Clearing", 350.0, 50.0)
# The nested pair: a 40 m square WITHOUT openings (x, z ∈ [-20, 20] + 200) and
# an 8 m hut in its middle (z ∈ [196, 204]) whose S gate sits at (0, 204).
SQUARE = place("Smoke Square", 0.0, 200.0, width=40.0, openings=False)
HUT = place("Smoke Hut", 0.0, 200.0, width=8.0, edge=2, entry_room="hall")
BLUFF = place("Smoke Bluff", 600.0, 50.0, entry_room="hall")
# Case [23]: the baked-surface yard — 40 m without openings (x, z ∈ [980,
# 1020] around (1000, 1000)), far from every other fixture, on flat ground.
YARD = place("Smoke Yard", 1000.0, 1000.0, width=40.0, openings=False)

# Fixture B: unfenced building at (100, 100), boundary +-5 x +-3 (x 95..105, z 97..103),
# hall south door (98, 103) out (0, 1) w 1.2, kitchen east door (105, 100) out (1, 0) w 0.9.
BLDG_B = add_location(name="Fixture B", description="building doors smoke")["id"]
update_location_position(BLDG_B, 100.0, 100.0, 0.0)
set_map3d(BLDG_B,
          boundary=[[-5.0, -3.0], [5.0, -3.0], [5.0, 3.0], [-5.0, 3.0]],
          plan_width_m=10.0)
patch_location(
    BLDG_B,
    entry_room="hall",
    rooms=[
        {"id": GROUND_ROOM_ID, "name": "Ground"},
        {
            "id": "hall", "name": "Hall",
            "layout": {
                "x": -5.0, "y": -3.0, "w": 6.0, "d": 6.0, "level": 0,
                "openings": [
                    {"edge": "S", "at": 0.5, "width_m": 1.2,
                     "type": "door", "to": "outside"},
                ],
            },
        },
        {
            "id": "kitchen", "name": "Kitchen",
            "layout": {
                "x": 1.0, "y": -3.0, "w": 4.0, "d": 6.0, "level": 0,
                "openings": [
                    {"edge": "E", "at": 0.5, "width_m": 0.9,
                     "type": "door", "to": "outside"},
                ],
            },
        },
    ],
)

# Fixture F: fenced plot at (300, 100), boundary +-20, gate edge 0 at 0.5 -> (300, 80).
PLOT_F = add_location(name="Fixture F", description="fenced plot smoke")["id"]
update_location_position(PLOT_F, 300.0, 100.0, 0.0)
set_map3d(PLOT_F,
          boundary=[[-20.0, -20.0], [20.0, -20.0], [20.0, 20.0], [-20.0, 20.0]],
          plan_width_m=40.0,
          boundary_openings=[{"edge": 0, "at": 0.5, "width_m": 3.0, "type": "passage"}])

# Fixture Q: unfenced plot at (500, 100), boundary +-20, walled room "shop" at local +-5,
# entry_room "shop".
PLOT_Q = add_location(name="Fixture Q", description="unfenced yard + walled room")["id"]
update_location_position(PLOT_Q, 500.0, 100.0, 0.0)
set_map3d(PLOT_Q,
          boundary=[[-20.0, -20.0], [20.0, -20.0], [20.0, 20.0], [-20.0, 20.0]],
          plan_width_m=40.0)
patch_location(
    PLOT_Q,
    entry_room="shop",
    rooms=[
        {"id": GROUND_ROOM_ID, "name": "Ground"},
        {
            "id": "shop", "name": "Shop",
            "layout": {"x": -5.0, "y": -5.0, "w": 10.0, "d": 10.0, "level": 0},
        },
    ],
)
patch_location(LOCKED, accessible_when=["has_item:silver_key"])
add_item(name="Silver Key", description="opens the vault", item_id="silver_key")
terrain.save_area({"kind": "deep_water",
                   "polygon": [[-10, 6], [10, 6], [10, 26], [-10, 26]],
                   "z_order": 0})
# Case [20]: rock STRICTLY INSIDE the bluff's footprint (x, z ∈ [595, 605]),
# so the approach from the north is grass and only the inside is rock…
terrain.save_area({"kind": "rock",
                   "polygon": [[596, 46], [604, 46], [604, 54], [596, 54]],
                   "z_order": 0})
# …and a second patch far out in the wilderness, where the rule is unchanged.
terrain.save_area({"kind": "rock",
                   "polygon": [[640, 40], [650, 40], [650, 50], [640, 50]],
                   "z_order": 0})

save_character_profile(AVATAR, {"current_location": "", "language": "en"},
                       create_new=True)
set_character_pos(AVATAR, 0.0, 0.0)
set_known_locations(AVATAR, [])
set_active_character(AVATAR)

# The throttle is the ONE rule that is about wall time — the route reads both
# intervals from module attributes, so the smoke SETS them instead of racing
# the clock. Everywhere but cases [13] and [25] both are 0: no report is ever
# dropped, so no case has to sleep FOR THE THROTTLE. (Case [19] does sleep,
# and deliberately: what it measures IS real elapsed time — the real-speed
# term of the step allowance. That sleep is open and stable, it only ever
# grants MORE allowance.)
#
# Cases [13] and [25] put the REAL intervals back and replace the clock
# itself (``FakeClock``), never racing the machine (E7 finding B5: with a
# wall clock the outcome depended on how fast this box ran two calls).
REAL_TICK_INTERVAL = avatar_position._POS_REPORT_INTERVAL_S
REAL_EVENT_INTERVAL = getattr(avatar_position, "_POS_EVENT_INTERVAL_S", None)
avatar_position._POS_REPORT_INTERVAL_S = 0.0
avatar_position._POS_EVENT_INTERVAL_S = 0.0

# Case [26]: the route must never read a stand height any more. Replaced for
# the WHOLE run; every call is recorded and raises.
from app.core import model_surface as _model_surface  # noqa: E402
STAND_HEIGHT_CALLS: list = []


def _forbidden_stand_height(*args, **kwargs):
    STAND_HEIGHT_CALLS.append(args)
    raise RuntimeError("stand_height_at must not be read by /play/pos")


_model_surface.stand_height_at = _forbidden_stand_height


def main() -> int:
    print("\n[1] wilderness → wilderness is free")
    status, payload = report(0.0, 3.0)
    check("the call succeeded", status, "ok")
    check("accepted", (payload or {}).get("ok"), True)
    check("the answered point", (payload or {}).get("pos"), {"x": 0.0, "z": 3.0})
    check("no location out there", (payload or {}).get("location_id"), "")
    check("no room out there", (payload or {}).get("room_id"), "")
    check("the stored point followed", get_character_pos(AVATAR),
          {"x": 0.0, "z": 3.0})

    print("\n[2] impassable terrain is a wall (409 + the last valid point)")
    res = report(0.0, 7.0)
    status, reason, pos, loc_id, _msg = refusal_of(res)
    check("refused", res[0], "refused")
    check("the status", status, 409)
    check("the reason", reason, "impassable")
    # The message NAMES THE GROUND (E4 acceptance finding B1). The display
    # name is the terrain catalog's — shared/terrain/types.json has
    # `deep_water` as "Deep water" — and the avatar's language is "en", so the
    # English source string comes back with the name interpolated.
    check("the message names the terrain", _msg,
          "You cannot walk there — that is Deep water.")
    check("the last valid point comes back", pos, {"x": 0.0, "z": 3.0})
    check("with the location it belongs to", loc_id, "")
    check("the avatar did not move", get_character_pos(AVATAR),
          {"x": 0.0, "z": 3.0})

    print("\n[3] the anti-teleport bound (allowance floor 5 m)")
    status, payload = report(3.0, 5.0)          # 3.606 m — inside the floor
    check("a 3.606 m step is accepted", (payload or {}).get("ok")
          if status == "ok" else status, True)
    res = report(500.0, 0.0)                    # ≈ 497 m — far outside it
    status, reason, pos, _loc, _msg = refusal_of(res)
    check("the jump is refused", res[0], "refused")
    check("the status", status, 409)
    check("the reason", reason, "too_far")
    check("the last valid point comes back", pos, {"x": 3.0, "z": 5.0})
    check("the avatar did not move", get_character_pos(AVATAR),
          {"x": 3.0, "z": 5.0})

    print("\n[4] ENTRY across the authored gate (1.4 m from (50, 45))")
    park(50.0, 43.5)
    status, payload = report(50.0, 46.4, reason="location")
    check("the call succeeded", status, "ok")
    check("accepted", (payload or {}).get("ok"), True)
    check("the derived location", (payload or {}).get("location_id"), HALL)
    check("the room is the room at the point (ground, no room layouts)",
          (payload or {}).get("room_id"), GROUND_ROOM_ID)
    check("the profile agrees on the location",
          get_character_current_location(AVATAR), HALL)
    check("the profile agrees on the room",
          get_character_current_room(AVATAR), GROUND_ROOM_ID)
    check("arriving discovered the place",
          HALL in get_known_locations(AVATAR), True)

    print("\n[5] 20 cm further in there is no opening any more (1.6 m)")
    park(50.0, 43.5)
    res = report(50.0, 46.6, reason="location")
    status, reason, pos, loc_id, _msg = refusal_of(res)
    check("refused", res[0], "refused")
    check("the status", status, 403)
    check("the reason", reason, "no_opening")
    check("the last valid point comes back", pos, {"x": 50.0, "z": 43.5})
    check("the avatar stayed outside",
          get_character_current_location(AVATAR), "")

    print("\n[6] accessible_when is a wall, not a hint")
    park(150.0, 43.5)
    res = report(150.0, 46.4, reason="location")
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("refused without the key", res[0], "refused")
    check("the status", status, 403)
    check("the reason", reason, "not_accessible")
    check("the avatar stayed outside",
          get_character_current_location(AVATAR), "")
    add_to_inventory(AVATAR, "silver_key")
    park(150.0, 43.5)
    status, payload = report(150.0, 46.4, reason="location")
    check("with the key the very same step is accepted", status, "ok")
    check("the derived location", (payload or {}).get("location_id"), LOCKED)

    print("\n[7] a block rule refuses the entry with its own sentence")
    rule = add_rule({"type": "block", "action": "enter", "name": "Sealed",
                     "condition": "always",
                     "message": "The gate is sealed.",
                     "target": {"scope": "location", "location_id": GATE}})
    park(250.0, 43.5)
    res = report(250.0, 46.4, reason="location")
    status, reason, _pos, _loc, message = refusal_of(res)
    check("refused", res[0], "refused")
    check("the status", status, 403)
    check("the reason", reason, "block_enter")
    check("the rule's own message", message, "The gate is sealed.")
    check("the avatar stayed outside",
          get_character_current_location(AVATAR), "")
    delete_rule(rule.get("id") if isinstance(rule, dict) else rule)

    print("\n[8] leaving over a plain edge from the wrong room is barred")
    park(50.0, 52.0, room="foyer")
    check("the setup put the avatar in HALL",
          get_character_current_location(AVATAR), HALL)
    res = report(50.0, 56.0, reason="location")
    status, reason, pos, loc_id, _msg = refusal_of(res)
    check("refused", res[0], "refused")
    check("the status", status, 403)
    check("the reason", reason, "leave_blocked")
    check("the last valid point comes back", pos, {"x": 50.0, "z": 52.0})
    check("with the location it belongs to", loc_id, HALL)
    check("the avatar is still inside",
          get_character_current_location(AVATAR), HALL)

    print("\n[9] …but across the gate, from the ground, it works")
    park(50.0, 46.0, room=GROUND_ROOM_ID)
    status, payload = report(50.0, 44.0, reason="location")
    check("the call succeeded", status, "ok")
    check("accepted", (payload or {}).get("ok"), True)
    check("out in the wilderness", (payload or {}).get("location_id"), "")
    check("and roomless with it", (payload or {}).get("room_id"), "")
    check("the profile agrees", get_character_current_location(AVATAR), "")

    print("\n[10] fenced HALL: entry_room is no longer an exit rule (refused)")
    park(50.0, 52.0, room="hall")
    res = report(50.0, 56.0, reason="location")
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("refused", res[0], "refused")
    check("the status", status, 403)
    check("the reason", reason, "leave_blocked")

    print("\n[11] fenced OPEN: leaving away from its gate is refused")
    park(350.0, 52.0, room=GROUND_ROOM_ID)
    check("the setup put the avatar in OPEN",
          get_character_current_location(AVATAR), OPEN)
    res = report(350.0, 56.0, reason="location")
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("refused", res[0], "refused")
    check("the status", status, 403)
    check("the reason", reason, "leave_blocked")

    print("\n[12] the first accepted report cancels a running journey")
    park(50.0, 43.5)
    set_known_locations(AVATAR, [HALL, LOCKED, GATE, OPEN])
    asyncio.run(play_travel(_FakeRequest({"target_id": OPEN}), user=USER))
    check_true("a journey is running",
               travel_engine.get_journey(AVATAR) is not None)
    check("with a movement target", get_movement_target(AVATAR), OPEN)
    park(50.0, 43.5)
    status, _payload = report(50.0, 42.0)
    check("the report was accepted", status, "ok")
    check("the journey is gone", travel_engine.get_journey(AVATAR), None)
    check("and its target with it", get_movement_target(AVATAR), "")

    print("\n[13] the throttle by reason, on a fake clock")
    check("the tick interval is 1.5 s", REAL_TICK_INTERVAL, 1.5)
    check("the event interval is 0.2 s", REAL_EVENT_INTERVAL, 0.2)
    clock = FakeClock()
    real_monotonic = time.monotonic
    avatar_position._POS_REPORT_INTERVAL_S = REAL_TICK_INTERVAL
    avatar_position._POS_EVENT_INTERVAL_S = REAL_EVENT_INTERVAL
    time.monotonic = clock
    try:
        park(0.0, 0.0)      # forgets the report clock: no baseline, first is free
        clock.at(0.0)
        status, first = report_sync({"x": 0.0, "z": 0.5, "reason": "tick"})
        check("t 0.00 tick: accepted", (first or {}).get("ok")
              if status == "ok" else (status, first), True)
        clock.at(1.0)
        status, second = report_sync({"x": 0.0, "z": 1.0, "reason": "tick"})
        check("t 1.00 tick (1.00 < 1.5): throttled", second
              if status == "ok" else (status, second),
              {"ok": False, "throttled": True})
        check("...and nothing was written", get_character_pos(AVATAR),
              {"x": 0.0, "z": 0.5})
        clock.at(1.6)
        status, third = report_sync({"x": 0.0, "z": 1.0, "reason": "tick"})
        check("t 1.60 tick (1.60 >= 1.5): accepted", (third or {}).get("ok")
              if status == "ok" else (status, third), True)
        clock.at(1.75)
        status, fourth = report_sync({"x": 0.0, "z": 1.5, "reason": "stop"})
        check("t 1.75 stop (0.15 < 0.2): throttled", fourth
              if status == "ok" else (status, fourth),
              {"ok": False, "throttled": True})
        clock.at(1.85)
        status, fifth = report_sync({"x": 0.0, "z": 1.5, "reason": "stop"})
        check("t 1.85 stop (0.25 >= 0.2, the client spacing): accepted",
              (fifth or {}).get("ok") if status == "ok" else (status, fifth),
              True)
        check("the avatar followed it", get_character_pos(AVATAR),
              {"x": 0.0, "z": 1.5})
    finally:
        time.monotonic = real_monotonic
        avatar_position._POS_REPORT_INTERVAL_S = 0.0
        avatar_position._POS_EVENT_INTERVAL_S = 0.0

    print("\n[14] the two refusals that come before everything else")
    park(0.0, 0.0)
    res = report(float("nan"), 0.0)
    check("a non-finite coordinate is a 400", res[1][0]
          if res[0] == "refused" else res[0], 400)
    # A party needs both of them in the SAME location (``same_location`` is
    # the central brake), so the two stand in HALL for this one.
    save_character_profile("demo_leader", {"current_location": "",
                                           "language": "en"}, create_new=True)
    set_character_pos("demo_leader", 50.0, 50.0)
    park(50.0, 50.0)
    check_true("the party was formed",
               add_to_party("demo_leader", AVATAR) is not None)
    res = report(50.0, 51.0)
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("a party follower is refused", res[0], "refused")
    check("the status", status, 403)
    check("the reason", reason, "party_follower")
    leave_party(AVATAR)

    print("\n[15] a location WITHOUT authored openings has a free boundary")
    # SQUARE spans x, z in [-20, 20] around (0, 200) and draws no opening at
    # all. It never said where its way in is — the mirror of may_leave's "no
    # entry room = leave anywhere" — so walking in is free. (0, 178) is
    # outside it, (0, 185) is inside and 15 m from every corner.
    park(0.0, 178.0)
    check("the setup left the avatar outside",
          get_character_current_location(AVATAR), "")
    status, payload = report(0.0, 185.0, reason="location")
    check("the call succeeded", status, "ok")
    check("the derived location", (payload or {}).get("location_id"), SQUARE)
    # No opening means no room link either, so the ordinary arrival rule
    # decides: SQUARE declares no entry room, which is the ground.
    check("the room is the arrival rule's answer, the ground",
          (payload or {}).get("room_id"), GROUND_ROOM_ID)
    check("but the rule gates still ran: it was discovered",
          SQUARE in get_known_locations(AVATAR), True)

    print("\n[16] the nested case: out of the hut IS into the square")
    # HUT (8 m) sits inside SQUARE (40 m) on the same centre, so its z runs
    # [196, 204] and its S opening is at (0, 204). location_at_point gives the
    # SMALLEST footprint, so (0, 200) is the hut and (0, 205.2) is the square.
    # Leaving the hut is therefore an EXIT plus an ENTRY in one report:
    #   exit  — |205.2 - 204| = 1.2 m <= 1.5 from the S opening, whose link
    #           "foyer" is the room the avatar stands in -> may_leave
    #   enter — SQUARE has no openings -> free boundary
    park(0.0, 200.0, room=GROUND_ROOM_ID)
    check("the setup put the avatar in the hut",
          get_character_current_location(AVATAR), HUT)
    status, payload = report(0.0, 205.2, reason="location")
    check("the call succeeded", status, "ok")
    check("one report, two gates: it lands in the square",
          (payload or {}).get("location_id"), SQUARE)
    check("...on its ground", (payload or {}).get("room_id"), GROUND_ROOM_ID)
    # And the way back in: the hut HAS a gate, so only that one lets in.
    status, payload = report(0.0, 203.0, reason="location")     # 1 m inside, 1 m from (0, 204)
    check("back in through the hut's own gate", status, "ok")
    check("the derived location", (payload or {}).get("location_id"), HUT)
    check("the room is ground", (payload or {}).get("room_id"), GROUND_ROOM_ID)
    park(0.0, 200.0, room=GROUND_ROOM_ID)
    status, _payload = report(3.0, 197.0)    # still inside the hut
    check("moving WITHIN the hut needs no gate at all", status, "ok")
    park(0.0, 210.0)                         # in the square, north of the hut
    res = report(0.0, 197.0, reason="location")                 # into the hut, 7 m from (0, 204)
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("into the hut anywhere else: refused", res[0], "refused")
    check("the reason", reason, "no_opening")

    print("\n[17] a leave RULE bars the way out, not just the geometry")
    # The geometry of case [9] verbatim — out of HALL across its own gate,
    # from the ground — but with a block rule on leaving.
    rule = add_rule({"type": "block", "action": "leave", "name": "Pinned",
                     "condition": "always",
                     "message": "You promised to wait here.",
                     "target": {"scope": "location", "location_id": HALL}})
    park(50.0, 46.0, room=GROUND_ROOM_ID)
    res = report(50.0, 44.0, reason="location")
    status, reason, pos, loc_id, message = refusal_of(res)
    check("refused", res[0], "refused")
    check("the status", status, 403)
    check("the reason", reason, "block_leave")
    check("the rule's own message", message, "You promised to wait here.")
    check("the avatar is still inside",
          get_character_current_location(AVATAR), HALL)
    delete_rule(rule.get("id") if isinstance(rule, dict) else rule)
    park(50.0, 46.0, room=GROUND_ROOM_ID)
    status, _payload = report(50.0, 44.0, reason="location")
    check("without the rule the very same step works again", status, "ok")

    print("\n[18] walking wakes a sleeping avatar — a refused report does not")
    park(0.0, 0.0)
    set_is_sleeping(AVATAR, True)
    res = report(0.0, 7.0)                   # into the water: refused
    check("the report was refused", res[0], "refused")
    check("...so nobody woke up", is_character_sleeping(AVATAR), True)
    status, _payload = report(0.0, 2.0)
    check("an accepted report", status, "ok")
    check("...wakes the avatar", is_character_sleeping(AVATAR), False)

    print("\n[19] the allowance follows REAL time, not the game clock")
    # The game clock stands (factor 0) for this whole run; no term reads it:
    #   floor             = 5 m
    #   travel-speed term = 3 x 1.4 m/s x elapsed
    #   free-walk term    = 3 x 1.5 m/s x elapsed
    # After 1.3 s of real time that is max(5, 5.46, 5.85) = 5.85 m, so a 5.05 m
    # step — refused by the bare floor — is allowed. The very next report has
    # elapsed ~= 0, the allowance falls back to the 5 m floor, and 20 m is
    # far outside it.
    park(200.0, 200.0)
    status, _payload = report(200.0, 201.0)  # sets the baseline clock
    check("the baseline report", status, "ok")
    time.sleep(1.3)
    status, _payload = report(205.05, 201.0)
    check("5.05 m after 1.3 s of walking is allowed", status, "ok")
    res = report(225.05, 201.0)
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("20 m in the same instant is not", res[0], "refused")
    check("the reason", reason, "too_far")

    print("\n[20] FOOTPRINT WINS: painted ground judges the wilderness only")
    # (a) the counter-probe FIRST: the rock really is under the footprint, so
    # the acceptance below is the new gate order and not an unpainted world.
    check("the point inside the bluff is impassable ground",
          terrain_query.passability_at(600.0, 46.4)[0], False)
    check("...and it is rock", terrain_query.kind_at(600.0, 46.4), "rock")
    # (b) entering ON that rock, 1.4 m from the opening (600, 45).
    park(600.0, 43.5)
    check("the setup left the avatar outside",
          get_character_current_location(AVATAR), "")
    status, payload = report(600.0, 46.4, reason="location")
    check("the call succeeded", status, "ok")
    check("the derived location", (payload or {}).get("location_id"), BLUFF)
    check("the room is ground", (payload or {}).get("room_id"), GROUND_ROOM_ID)
    status, payload = report(600.0, 48.0)      # 1.6 m deeper into the rock
    check("walking on inside the place is free too", status, "ok")
    check("...and it stays the same location",
          (payload or {}).get("location_id"), BLUFF)
    # (c) the same point WITHOUT the location: now it is wilderness rock.
    park(600.0, 43.5)
    check_true("the location is gone", delete_location(BLUFF))
    res = report(600.0, 46.4, reason="location")
    status, reason, pos, _loc, message = refusal_of(res)
    check("refused", res[0], "refused")
    check("the status", status, 409)
    check("the reason", reason, "impassable")
    check("the message names the ground", message,
          "You cannot walk there — that is Rock.")
    check("the last valid point comes back", pos, {"x": 600.0, "z": 43.5})
    # And the wilderness rule itself is untouched.
    park(645.0, 38.0)
    res = report(645.0, 42.0)
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("wilderness rock is still a wall", res[0], "refused")
    check("the reason", reason, "impassable")

    print("\n[21] the ordering pair: a leftover cannot pull the walk back")
    # (a) the baseline — two STAMPED reports out in empty wilderness
    # (x ≈ 800, z ≈ 800: no location, no painted area, flat ground).
    park(800.0, 800.0)
    status, _payload = report(800.0, 801.0, seq=1, t_ms=1000.0)
    check("the first stamped report is accepted", status, "ok")
    status, _payload = report(800.0, 803.0, seq=5, t_ms=2000.0)
    check("the second stamped report is accepted", status, "ok")
    check("the avatar stands where it put it", get_character_pos(AVATAR),
          {"x": 800.0, "z": 803.0})
    # (b) THE LEFTOVER. A point that would pass every gate — 1 m away, grass,
    # wilderness — refused by its ORDER alone (seq 2 <= 5). This is the report
    # that used to become the server's "last valid point" and snap the figure
    # back onto a spot seconds behind it.
    status, late = report(800.0, 802.0, seq=2, t_ms=1200.0)
    check("the call succeeded — 200, not an error", status, "ok")
    check("...but nothing was taken", (late or {}).get("ok"), False)
    check("...and it says why", (late or {}).get("stale"), True)
    check("no correction was sent with it", (late or {}).get("pos"), None)
    check("the baseline point did not move backwards",
          get_character_pos(AVATAR), {"x": 800.0, "z": 803.0})
    # (c) THE STALLED SERVER. The loop was blocked for 5 s: the client walked
    # 20 m and its clock says so (t_ms 2000 → 7000), while the gap between the
    # two handler runs is ≈ 0 — pinned here by setting the server baseline to
    # NOW, so the case measures the rule and not the machine.
    # allowance = max(5, 3 × 1.4 × 5.0, 3 × 1.5 × 5.0) = 22.5 m > 20 m.
    avatar_position._pos_report_at[AVATAR] = time.monotonic()
    status, _payload = report(820.0, 803.0, seq=6, t_ms=7000.0)
    check("20 m over 5 s of CLIENT time is allowed", status, "ok")
    check("the avatar followed it", get_character_pos(AVATAR),
          {"x": 820.0, "z": 803.0})
    # (d) THE COUNTER-PROBE: identical geometry, identical server clock, but
    # UNSTAMPED. Now elapsed is the server's ≈ 0 and the allowance is the bare
    # 5 m floor — refused. Both halves in one probe: (c) really was the
    # client's clock, and a client without the pair is judged as before.
    park(800.0, 803.0)
    avatar_position._pos_report_at[AVATAR] = time.monotonic()
    res = report(820.0, 803.0)
    status, reason, pos, _loc, _msg = refusal_of(res)
    check("the same step on the SERVER's clock is refused", res[0], "refused")
    check("the status", status, 409)
    check("the reason", reason, "too_far")
    check("the last valid point comes back", pos, {"x": 800.0, "z": 803.0})
    status, _payload = report(802.0, 803.0)   # 2 m — inside the bare floor
    check("...and an unstamped step inside the floor still passes", status,
          "ok")
    # (e) A new random session token takes over immediately, resets both
    # baselines and retires the previous token for the process lifetime.
    park(800.0, 803.0)
    status, _payload = report(800.0, 804.0, seq=40, t_ms=90000.0)
    check("the old session's last report is accepted", status, "ok")
    status, fresh = report(800.0, 805.0, seq=1, t_ms=30.0, session="sessBBBB02")
    check("the reloaded session's first report is not stale", status, "ok")
    check("...it is a real acceptance", (fresh or {}).get("ok"), True)
    check("the avatar followed it", get_character_pos(AVATAR),
          {"x": 800.0, "z": 805.0})

    print("\n[22] one report at a time per avatar — the second is SUPERSEDED")
    import threading
    check("the same avatar always gets the SAME lock",
          avatar_position.pos_lock(AVATAR) is avatar_position.pos_lock(AVATAR), True)
    check("another avatar gets its own",
          avatar_position.pos_lock(AVATAR) is avatar_position.pos_lock("someone-else"),
          False)
    park(800.0, 805.0)
    held: list = []

    def _report_in_thread():
        held.append(report(800.0, 806.0))

    lock = avatar_position.pos_lock(AVATAR)
    lock.acquire()
    worker = threading.Thread(target=_report_in_thread, daemon=True)
    worker.start()
    # It must NOT wait: the report finds the lock taken and answers at once.
    worker.join(5.0)
    check("a second report does not wait for the lock", worker.is_alive(), False)
    check("...it answers 200, not an error", held[0][0] if held else None, "ok")
    check("...as a non-acceptance", (held[0][1] if held else {}).get("ok"), False)
    check("...flagged superseded",
          (held[0][1] if held else {}).get("superseded"), True)
    check("nothing was written while the lock was held",
          get_character_pos(AVATAR), {"x": 800.0, "z": 805.0})
    lock.release()
    # The lock is free again: the very next report is an ordinary acceptance,
    # which is what makes the drop harmless — the client simply reports again.
    status, again = report(800.0, 806.0)
    check("the next report goes through once the lock is free", status, "ok")
    check("...and is a real acceptance", (again or {}).get("ok"), True)
    check("the avatar followed it", get_character_pos(AVATAR),
          {"x": 800.0, "z": 806.0})

    print("\n[23] the slope probe at the point, wilderness only")
    from app.core import config, relief
    EAST = math.pi / 2                 # (sin, cos) = (1, 0): +x
    ZIGZAG_LEFT = 5 * math.pi / 6      # (sin, cos) = (0.5, −0.866)
    real_ground = relief.ground_at
    probes = [0]

    def ramp(x, z):
        """g = 0 up to x = 1000, then 2 m per metre."""
        probes[0] += 1
        return 0.0 if x <= 1000.0 else 2.0 * (float(x) - 1000.0)

    tan39 = math.tan(math.radians(39.0))

    def ramp39(x, z):
        """g = tan(39°)·(x − 1000), a 39° flank east of x = 1000."""
        probes[0] += 1
        return tan39 * (float(x) - 1000.0)

    relief.ground_at = ramp
    try:
        # (a) up the 63.4° flank: probe (1000, -500) -> (1001, -500).
        park(999.0, -500.0)
        res = report(1001.0, -500.0, dir=EAST)
        status, reason, pos, _loc, message = refusal_of(res) \
            if res[0] == "refused" else (res[0], res[1], None, None, None)
        check("a: 2.0 m over the probe metre (63.43°) is refused", status, 409)
        check("a: the reason", reason, "too_steep")
        check("a: named as a SLOPE (no step rule at 1.0 m)", message,
              "That slope is too steep to climb.")
        check("a: the last valid point comes back", pos,
              {"x": 999.0, "z": -500.0})
        # (b) the same flank DOWN: probe (1002, -500), dh = 2 - 4 = -2.
        park(1002.0, -500.0)
        status, payload = report(1001.0, -500.0, dir=-EAST)
        check("b: walking down the flank is a descent, accepted",
              (payload or {}).get("ok") if status == "ok" else (status, payload),
              True)
        # (c) 39° over the probe metre: dh = tan(39°) = 0.80978.
        relief.ground_at = ramp39
        check("c: the probe metre rises tan(39°)", round(tan39, 5), 0.80978)
        park(1000.0, -500.0)
        status, payload = report(1001.0, -500.0)
        check("c: 39° <= 40 is accepted",
              (payload or {}).get("ok") if status == "ok" else (status, payload),
              True)
        # (d) a low step cap changes nothing: no step rule over 1.0 m.
        config._CONFIG.setdefault("game", {})["max_step_height_m"] = 0.2
        try:
            park(1000.0, -500.0)
            status, payload = report(1001.0, -500.0)
            check("d: max_step_height_m 0.2, the same 39° is still accepted",
                  (payload or {}).get("ok") if status == "ok"
                  else (status, payload), True)
        finally:
            config._CONFIG.setdefault("game", {}).pop("max_step_height_m", None)
        # (e) the same point again, only turned: no direction, no probe.
        probes[0] = 0
        status, payload = report(1001.0, -500.0, yaw=1.0)
        check("e: a pure turn on the spot is accepted",
              (payload or {}).get("ok") if status == "ok" else (status, payload),
              True)
        check("e: ...and the ground was not asked at all", probes[0], 0)
        # (f)-(h) THE PROBE FOLLOWS THE WALKING DIRECTION, not the chord
        # (closing review E4, Important 1): a 50° flank rising along +x.
        tan50 = math.tan(math.radians(50.0))
        relief.ground_at = lambda x, z: tan50 * (float(x) - 1000.0)
        check("f: tan(50°)", round(tan50, 5), 1.19175)
        check("f: the zigzag leg rises tan(50°)·cos(60°) = 30.79°",
              round(math.degrees(math.atan(tan50 * 0.5)), 2), 30.79)
        park(1000.0, -500.0)
        status, payload = report(1002.0, -500.0, dir=ZIGZAG_LEFT)
        check("f: the zigzag up a 50° flank is accepted (chord = fall line)",
              (payload or {}).get("ok") if status == "ok" else (status, payload),
              True)
        park(1000.0, -500.0)
        res = report(1002.0, -500.0, dir=EAST)
        check("f: RED — the same point walked straight up the fall line",
              res[0], "refused")
        check("f: ...as too_steep",
              refusal_of(res)[1] if res[0] == "refused" else res, "too_steep")
        # (g) no dir, chord 2.0 m > 1.5 m: the chord says nothing about the
        # step — no probe, the ground is not asked.
        park(1000.0, -500.0)
        probes[0] = 0
        relief.ground_at = lambda x, z: (probes.__setitem__(0, probes[0] + 1)
                                         or tan50 * (float(x) - 1000.0))
        status, payload = report(1002.0, -500.0)
        check("g: no dir over a 2.0 m chord: accepted",
              (payload or {}).get("ok") if status == "ok" else (status, payload),
              True)
        check("g: ...and the ground was not asked at all", probes[0], 0)
        # (h) no dir, chord 1.0 m <= 1.5 m: the chord IS the step.
        park(1000.0, -500.0)
        res = report(1001.0, -500.0)
        check("h: no dir over a 1.0 m chord up 50°: refused", res[0],
              "refused")
        check("h: ...as too_steep",
              refusal_of(res)[1] if res[0] == "refused" else res, "too_steep")
        # (i) a malformed dir is a 400 like a malformed yaw.
        for bad, detail in (("x", "dir must be a number"),
                            (True, "dir must be a number"),
                            (float("nan"), "dir must be finite")):
            park(1000.0, -500.0)
            res = report(1000.5, -500.0, dir=bad)
            check(f"i: dir {bad!r} -> 400",
                  (res[0], res[1][0] if res[0] == "refused" else None,
                   res[1][1] if res[0] == "refused" else None),
                  ("refused", 400, detail))
    finally:
        relief.ground_at = real_ground

    print("\n[23b] inside a footprint no height refusal (navmesh decides)")
    real_specs = _model_surface._scene_specs
    block = {"role": "prop", "id": "block", "room_id": "", "level": 0,
             "anchor": [10.0, 0.0], "yaw_deg": 0.0, "bottom_y": 0.0,
             "max_m": 1.0, "measure": "xyz", "walkable": True,
             "surface": {"step": 0.25, "origin": [-0.5, -0.5], "cols": 5,
                         "rows": 5, "values": [80] * 25,
                         "box_min": [-0.5, 0.0, -0.5],
                         "box_max": [0.5, 0.8, 0.5],
                         "extent_snapped": [1.0, 0.8, 1.0]}}
    _model_surface._scene_specs = lambda loc: (
        ([block], []) if str((loc or {}).get("id") or "") == YARD
        else ([], []))
    try:
        park(1009.3, 1000.0)
        check("the setup put the avatar in YARD",
              get_character_current_location(AVATAR), YARD)
        status, payload = report(1010.0, 1000.0)
        check("onto the 0.8 m block inside YARD: accepted (5cc2caebb: 409)",
              (payload or {}).get("ok") if status == "ok" else (status, payload),
              True)
        check("the avatar stands there", get_character_pos(AVATAR),
              {"x": 1010.0, "z": 1000.0})
    finally:
        _model_surface._scene_specs = real_specs
        _model_surface.forget_surfaces()

    print("\n[24] the reason is required")
    expected_detail = "reason must be one of stop, room, action, tick, location"
    park(0.0, -200.0)
    res = report(0.0, -199.0, reason=None)
    check("no reason: 400", res[1][0] if res[0] == "refused" else res, 400)
    check("...with the list of reasons",
          res[1][1] if res[0] == "refused" else res, expected_detail)
    res = report(0.0, -199.0, reason="walk")
    check("an unknown reason: 400", res[1][0] if res[0] == "refused" else res,
          400)
    check("...the same detail", res[1][1] if res[0] == "refused" else res,
          expected_detail)
    check("nothing was written", get_character_pos(AVATAR),
          {"x": 0.0, "z": -200.0})
    for i, why in enumerate(("stop", "room", "action", "tick", "location")):
        status, payload = report(0.0, -199.0 + 0.5 * i, seq=1, t_ms=0.0,
                                 session=f"sess24{why}", reason=why)
        check(f"reason {why!r} in its own session: accepted",
              (payload or {}).get("ok") if status == "ok" else (status, payload),
              True)

    print("\n[25] the elapsed floor is 0.25 s")
    clock = FakeClock()
    real_monotonic = time.monotonic
    avatar_position._POS_REPORT_INTERVAL_S = REAL_TICK_INTERVAL
    avatar_position._POS_EVENT_INTERVAL_S = REAL_EVENT_INTERVAL
    time.monotonic = clock
    try:
        park(0.0, -100.0)
        clock.at(0.0)
        status, payload = report_sync({"x": 0.0, "z": -100.0, "reason": "tick",
                                       "seq": 1, "t_ms": 1000.0,
                                       "session": "sess25AAAA"})
        check("the new session's first report", (payload or {}).get("ok")
              if status == "ok" else (status, payload), True)
        clock.at(0.3)
        res = report_sync({"x": 6.0, "z": -100.0, "reason": "stop", "seq": 2,
                           "t_ms": 1100.0, "session": "sess25AAAA"})
        status, reason, pos, _loc, _msg = refusal_of(res) \
            if res[0] == "refused" else (res[0], res[1], None, None, None)
        check("6 m with elapsed max(0.25, 0.1): allowance 5 m, refused", status,
              409)
        check("...too_far", reason, "too_far")
        check("...back onto (0, -100)", pos, {"x": 0.0, "z": -100.0})
        status, payload = report_sync({"x": 4.9, "z": -100.0, "reason": "stop",
                                       "seq": 3, "t_ms": 1100.0,
                                       "session": "sess25AAAA"})
        check("4.9 m inside the 5 m floor: accepted", (payload or {}).get("ok")
              if status == "ok" else (status, payload), True)
    finally:
        time.monotonic = real_monotonic
        avatar_position._POS_REPORT_INTERVAL_S = 0.0
        avatar_position._POS_EVENT_INTERVAL_S = 0.0

    print("\n[27] every valid report is counted by its reason")
    from app.core import hot_path_stats
    counted: list = []
    real_count = hot_path_stats.count
    hot_path_stats.count = lambda name, key, **kw: counted.append(
        (name, key, kw))
    try:
        park(0.0, -300.0)
        report(0.0, -299.5, reason="tick")
        report(0.0, -299.0, reason="stop")
        report(0.0, -298.5, reason="tick")
        res = report(0.0, -298.0, reason=None)
        check("the report without a reason is a 400",
              res[1][0] if res[0] == "refused" else res, 400)
    finally:
        hot_path_stats.count = real_count
    mine = [(key, kw) for name, key, kw in counted
            if name == "client_exec_pos_reasons"]
    tally: dict = {}
    for key, _kw in mine:
        tally[key] = tally.get(key, 0) + 1
    check("tick: 2, stop: 1 — the 400 counts nothing", tally,
          {"tick": 2, "stop": 1})
    check("...each with flush=False", [kw for _key, kw in mine],
          [{"flush": False}] * 3)

    print("\n[28] a room change writes no server stand point for the avatar")
    from app.models.character import get_avatar_sync_snapshot
    park(106.2, 100.0)
    status, payload = report(104.6, 100.0, seq=1, t_ms=1000.0,
                             session="sess28AAAA", reason="location")
    check("the location report enters kitchen", (payload or {}).get("room_id")
          if status == "ok" else (status, payload), "kitchen")
    snap = get_avatar_sync_snapshot(AVATAR)
    check("the stored point is the reported one (cef52b225: moved)",
          snap["pos"], {"x": 104.6, "z": 100.0})
    check("...with the report's own origin (cef52b225: null)", snap["origin"],
          {"session": "sess28AAAA", "seq": 1})
    FOLLOWER = "demo_follower"
    save_character_profile(FOLLOWER, {"current_location": "", "language": "en"},
                           create_new=True)
    set_character_pos(FOLLOWER, 103.0, 100.0)
    save_character_current_room(FOLLOWER, "kitchen")
    check("the follower stands in Fixture B's kitchen",
          (get_character_current_location(FOLLOWER),
           get_character_current_room(FOLLOWER)), (BLDG_B, "kitchen"))
    check_true("the avatar leads a party with it",
               add_to_party(AVATAR, FOLLOWER) is not None)
    try:
        answer = asyncio.run(play_enter_room(
            _FakeRequest({"room_id": "hall", "walked": True}), user=USER))
    except HTTPException as exc:
        answer = (exc.status_code, exc.detail)
    check("POST /play/enter-room into hall (walked)", answer,
          {"ok": True, "room_id": "hall"})
    check("the avatar is in hall", get_character_current_room(AVATAR), "hall")
    snap = get_avatar_sync_snapshot(AVATAR)
    check("...its point is still the report's", snap["pos"],
          {"x": 104.6, "z": 100.0})
    check("...and so is its origin", snap["origin"],
          {"session": "sess28AAAA", "seq": 1})
    fsnap = get_avatar_sync_snapshot(FOLLOWER)
    check("COUNTER-PROBE: the follower was dragged into hall",
          get_character_current_room(FOLLOWER), "hall")
    check_true("...and stood up inside it (x <= 101)",
               (fsnap["pos"] or {}).get("x", 999.0) <= 101.0, str(fsnap["pos"]))
    check("...a server point, without origin", fsnap["origin"], None)
    leave_party(AVATAR)
    answer = asyncio.run(play_enter_room(
        _FakeRequest({"room_id": "kitchen", "walked": True}), user=USER))
    check("walked enter-room back into kitchen", answer,
          {"ok": True, "room_id": "kitchen"})
    snap = get_avatar_sync_snapshot(AVATAR)
    check("...the point is still the report's", (snap["pos"], snap["origin"]),
          ({"x": 104.6, "z": 100.0}, {"session": "sess28AAAA", "seq": 1}))
    answer = asyncio.run(play_enter_room(_FakeRequest({"room_id": "hall"}),
                                         user=USER))
    check("enter-room into hall WITHOUT walked (HUD Follow)", answer,
          {"ok": True, "room_id": "hall"})
    snap = get_avatar_sync_snapshot(AVATAR)
    check_true("...the avatar stood up inside hall (x <= 101)",
               (snap["pos"] or {}).get("x", 999.0) <= 101.0, str(snap["pos"]))
    check("...a server point, without origin", snap["origin"], None)

    print("\n[29] a party leader's report walks its follower")
    park(1000.0, 1000.0)
    LED = "demo_led"
    save_character_profile(LED, {"current_location": "", "language": "en"},
                           create_new=True)
    set_character_pos(LED, 1003.0, 1000.0)
    check_true("the avatar leads a party in YARD",
               add_to_party(AVATAR, LED) is not None)
    status, payload = report(1000.0, 1002.0, reason="tick", dir=0.0)
    check("the leader's report is accepted", (payload or {}).get("ok")
          if status == "ok" else (status, payload), True)
    check("the follower stands on slot 0 behind it", get_character_pos(LED),
          {"x": 999.4, "z": 1000.8})
    leave_party(AVATAR)

    print("\n[B] building outside doors — Fixture B (100, 100), hall + kitchen")
    from app.core.worldmap_payload import location_entry_geometry
    b_doors = {d["room"]: d for d in location_entry_geometry(BLDG_B)["doors"]}
    check("Fixture B hall door world pos", b_doors["hall"]["at_world"], [98.0, 103.0])
    check("Fixture B hall door outward", b_doors["hall"]["outward"], [0.0, 1.0])
    check("Fixture B kitchen door world pos", b_doors["kitchen"]["at_world"], [105.0, 100.0])
    check("Fixture B kitchen door outward", b_doors["kitchen"]["outward"], [1.0, 0.0])

    # [B1] from (98, 104.2) to (98, 102.6): across 0.4, along 0 -> accepted, room "hall"
    park(98.0, 104.2)
    status, payload = report(98.0, 102.6, reason="location")
    check("[B1] enter hall at door accepted", status, "ok")
    check("[B1] room is hall", (payload or {}).get("room_id"), "hall")
    check("[B1] profile room is hall", get_character_current_room(AVATAR), "hall")

    # [B2] to (99.2, 102.6): along 1.2 > 0.6 + 0.3 -> 403 no_door
    park(99.2, 104.2)
    res = report(99.2, 102.6, reason="location")
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("[B2] enter hall beside door refused", res[0], "refused")
    check("[B2] status 403", status, 403)
    check("[B2] reason no_door", reason, "no_door")

    # [B3] from (106.2, 100) to (104.6, 100) -> accepted, room "kitchen"
    park(106.2, 100.0)
    status, payload = report(104.6, 100.0, reason="location")
    check("[B3] enter kitchen at door accepted", status, "ok")
    check("[B3] room is kitchen", (payload or {}).get("room_id"), "kitchen")

    # [B4] in kitchen at (104.6, 100) to (105.8, 100): across 0.8 -> accepted
    park(104.6, 100.0, room="kitchen")
    status, payload = report(105.8, 100.0, reason="location")
    check("[B4] leave kitchen at door accepted", status, "ok")
    check("[B4] out in wilderness", (payload or {}).get("location_id"), "")

    # [B5] in kitchen at (104.6, 102) to (105.6, 102.4): along 2.4 > 0.75 -> 403 leave_blocked
    park(104.6, 102.0, room="kitchen")
    res = report(105.6, 102.4, reason="location")
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("[B5] leave kitchen beside door refused", res[0], "refused")
    check("[B5] status 403", status, 403)
    check("[B5] reason leave_blocked", reason, "leave_blocked")

    # [B6] in "hall" to (101.0, 104.0): along 3.0 > 0.9 to hall door -> 403 leave_blocked
    park(101.0, 102.0, room="hall")
    res = report(101.0, 104.0, reason="location")
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("[B6] leave hall beside door refused", res[0], "refused")
    check("[B6] status 403", status, 403)
    check("[B6] reason leave_blocked", reason, "leave_blocked")

    # [B7] stale level-0 room ("hall") walking out adjacent level-0 room's door ("kitchen")
    park(104.6, 100.0, room="hall")
    status, payload = report(105.8, 100.0, reason="location")
    check("[B7] leave via adjacent level-0 room door accepted", status, "ok")
    check("[B7] out in wilderness", (payload or {}).get("location_id"), "")

    # [Y] unfenced building on a larger yard (600, 100): boundary +-8, shop +-4 with
    # south door at (600, 104) outward (0, 1), attic on level 1.
    bldg_y = add_location(name="Fixture Y", description="building on yard")["id"]
    update_location_position(bldg_y, 600.0, 100.0, 0.0)
    set_map3d(bldg_y,
              boundary=[[-8.0, -8.0], [8.0, -8.0], [8.0, 8.0], [-8.0, 8.0]],
              plan_width_m=16.0)
    patch_location(
        bldg_y,
        entry_room="shop",
        rooms=[
            {"id": GROUND_ROOM_ID, "name": "Ground"},
            {"id": "shop", "name": "Shop", "layout": {
                "x": -4.0, "y": -4.0, "w": 8.0, "d": 8.0, "level": 0,
                "openings": [{"edge": "S", "at": 0.5, "width_m": 1.2,
                              "type": "door", "to": "outside"}],
            }},
            {"id": "attic", "name": "Attic", "layout": {
                "x": -4.0, "y": -4.0, "w": 8.0, "d": 8.0, "level": 1,
            }},
        ],
    )
    # [Y1] already on yard (600, 107) with stale level-0 room "shop" -> leave plot ok
    park(600.0, 107.0, room="shop")
    status, payload = report(600.0, 109.0, reason="location")
    check("[Y1] leave from yard with stale level-0 room accepted", status, "ok")
    check("[Y1] out in wilderness", (payload or {}).get("location_id"), "")

    # [Y2] straight out shop door (600, 104) across 4 m yard to (600, 108.4) in one step
    park(600.0, 103.5, room="shop")
    status, payload = report(600.0, 108.4, reason="location")
    check("[Y2] straight out door across yard accepted", status, "ok")
    check("[Y2] out in wilderness", (payload or {}).get("location_id"), "")

    # [Y3] counter-probe: sideways through wall (no door on east side) -> 403 leave_blocked
    park(603.5, 100.0, room="shop")
    res = report(608.4, 100.0, reason="location")
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("[Y3] sideways through wall refused", res[0], "refused")
    check("[Y3] status 403", status, 403)
    check("[Y3] reason leave_blocked", reason, "leave_blocked")

    # [Y4] counter-probe: upper storey ("attic", level 1) cannot use level-0 door fallback
    park(600.0, 103.5, room="attic")
    res = report(600.0, 108.4, reason="location")
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("[Y4] upper storey exit refused", res[0], "refused")
    check("[Y4] status 403", status, 403)
    check("[Y4] reason leave_blocked", reason, "leave_blocked")

    print("\n[F] fenced plot — Fixture F (300, 100), gate at (300, 80)")
    park(300.0, 78.5)
    status, payload = report(300.0, 81.4, reason="location")
    check("[F] enter at gate accepted", status, "ok")
    check("[F] room is __ground__", (payload or {}).get("room_id"), GROUND_ROOM_ID)
    park(310.0, 78.5)
    res = report(310.0, 81.0, reason="location")
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("[F] enter beside gate refused", res[0], "refused")
    check("[F] status 403", status, 403)
    check("[F] reason no_opening", reason, "no_opening")
    park(310.0, 81.0, room=GROUND_ROOM_ID)
    res = report(310.0, 79.0, reason="location")
    status, reason, _pos, _loc, _msg = refusal_of(res)
    check("[F] leave beside gate refused", res[0], "refused")
    check("[F] status 403", status, 403)
    check("[F] reason leave_blocked", reason, "leave_blocked")
    park(300.0, 81.0, room=GROUND_ROOM_ID)
    status, payload = report(300.0, 79.0, reason="location")
    check("[F] leave at gate accepted", status, "ok")
    check("[F] out in wilderness", (payload or {}).get("location_id"), "")

    print("\n[Q] unfenced plot with walled room — Fixture Q (500, 100)")
    park(500.0, 78.5)
    status, payload = report(500.0, 81.0, reason="location")
    check("[Q] enter yard accepted", status, "ok")
    check("[Q] room is __ground__, NOT shop", (payload or {}).get("room_id"),
          GROUND_ROOM_ID)
    status, payload = report(500.0, 79.0, reason="location")
    check("[Q] leave from ground accepted", status, "ok")
    check("[Q] out in wilderness", (payload or {}).get("location_id"), "")

    print("\n[ER] POST /play/enter-room outside current location -> 409 not_in_location")
    park(0.0, 0.0)
    try:
        asyncio.run(play_enter_room(_FakeRequest({"room_id": "hall"}), user=USER))
        er_res = ("ok", None)
    except HTTPException as exc:
        er_res = ("refused", (exc.status_code, exc.detail))
    check("[ER] refused in wilderness", er_res[0], "refused")
    check("[ER] status 409", er_res[1][0], 409)
    check("[ER] detail not_in_location", er_res[1][1],
          {"reason": "not_in_location", "location_id": ""})

    print("\n[26] /play/pos never read a stand height")
    check("stand_height_at was not called once", STAND_HEIGHT_CALLS, [])

    print(f"\n{CHECKED} checks, {len(FAILURES)} failed")
    for f in FAILURES:
        print(f"  ✗ {f}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        import shutil
        shutil.rmtree(STORAGE, ignore_errors=True)
