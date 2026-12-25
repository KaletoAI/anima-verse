# Fixtures of the `--check` mode

Offline stand-ins for the server answers the native client reads. Every number
the check compares with is derived **by hand** below, from these files and the
contract (docs/schnittstellen-3d.md) — not recorded from a run.
`Check/CheckRunner.cs` holds the same numbers as constants.

| File | Stands in for |
|---|---|
| `heightfield.json` | `GET /play/heightfield` (§ A16.5) |
| `tiles.json` | `GET /play/heightfield/tiles?keys=…` — the source answers only the requested keys |
| `worldmap.json` | `GET /play/worldmap` (§ A1.3) — location rows with `pos_x/pos_z/yaw_deg` |
| `locations.json` | `GET /world/locations?view=3d` — ids/names, **no position** (like the server) |
| `scene_<id>.json` | `GET /play/locations/<id>/scene` (§ B1); no file = 404 |
| `urls.json` | payload URL → file in this directory, or `repo:<path>` = a tracked repository file read in place |
| `building_original.glb` | a real stored location model (demo world, see provenance) |
| `building_meshopt.glb` | the server's Meshopt delivery copy of exactly that file |
| `model3d.json` | `GET /characters/<name>/model3d` (§ A7) per character name; `null` = 404 |
| `animation_clips.json` | `GET /assets/animation-clips` (§ A7/§ A8) |
| `worldmap_poll2.json` | the second world-map poll of the figure check (characters only) |
| `rest_reference.json` | the browser's rest-corrected rotations for three rigs — WRITTEN by `rest_reference.mjs` |
| `rest_reference.mjs` | node script that runs the browser's own `restCorrections` on three's loaders (see below) |
| `terrain.json` | `GET /play/terrain` (§ A9/§ A9b): one painted wood with two scatter rows, a path painted over it, one prop box |
| `scatter_reference.json` | the browser's sampler/LOD/undergrowth output for hand-chosen cases and for this fixture world — written by `scatter_reference.mjs`, FROZEN since plan E3 (see "Scatter") |
| `terrain_layers.json` | `GET /play/terrain-layers` (§ A16.7) — the index: format, layer table, coarse id mask, tile keys — WRITTEN by `ground_fixture.mjs` |
| `terrain_layers_tiles.json` | `GET /play/terrain-layers?keys=…` — every tile; the source answers only the requested AND indexed keys — WRITTEN by `ground_fixture.mjs` |
| `surface_textures.json` | `GET /assets/surface-textures` — the library, a bare array like the server's — WRITTEN by `ground_fixture.mjs` |
| `explored.json` | `GET /play/explored` (§ A12) — the avatar's exploration memory: two cells and their signature (see "Veil"); no file = 404 |
| `ground_grass.png` | a 4 × 2 PNG of ONE colour (60, 140, 50, 255) — the `grass` surface image — WRITTEN by `ground_fixture.mjs` |
| `ground_fixture.mjs` | plain node script that bakes the cut-down masks in the server's encoding (see "Ground surfaces") |
| `ground_reference.json` | the browser's layer-cut / want-set / natural-ground / colour-slice values on these fixtures — written by `ground_reference.mjs`, FROZEN since plan E3 (see "Ground surfaces") |
| `s3c/` | Task S3c: a second, hand-written world (avatar, open/closed/far/gone locations, world props, a wet tile) — files missing there (`heightfield.json`, the ground files) are read from this directory; see "S3c world" |
| `storeys/` | Task 16: a third, hand-written world (a tower with a cellar, two storeys above and an always-visible terrace; a pit with a ground model over a basement) for the storey switch at runtime — the ground files come from this directory; see "Storeys world" |
| `fidelity/` | Task 17: a fourth, hand-written world (a plan hull with cutouts and padding, a room clip, two depth cuts on a turned location, a shell area, a changed scene for the sweep) — the ground files come from this directory; see "Fidelity world" |
| `placement/` | Task 29: a hand-written world for the room placement (an inn with a hall, a bedroom and a loft over it, a storey corridor, a bench marker, a bed marker, a stool, a table and a cot; a closed shed) and the fallback pool (served from the repository's `static/fallback-models/`) — the ground files come from this directory; see "Placement world" |
| `walk/` | Task 30: a hand-written FLAT world for the NPC walk (a hall with two storey-0 rooms joined by a party-wall door, a loft over them reached by one flight, a lake with a constant 1.5 m mirror) and the fallback pool; its own `heightfield.json` (all 0, no tiles), `terrain.json` and `model3d.json`, the layer files from this directory; see "Walk world" |
| `bridges/` | Task 31: the walk world's flat ground (copies of its `heightfield.json`, `locations.json`, `terrain.json`, `scene_loc-hall.json`) with three figures on open grass — real rigs (`Test3_mia.glb`, `Soldier.glb`), the real clips idle / walk / run / sitting-at-the-table / laying / get-up-chair / get-up-bed and `commanding.fbx` served as a ramping `start-walk`, the reference rig; its own `worldmap.json`, `worldmap_poll2.json`, `model3d.json`, `animation_clips.json`, `urls.json`; see "Bridges world" |
| `pairs/` | Task 32: the placement world's inn (copies of its `scene_loc-inn.json`, the inn row of `locations.json`) on the ground of this directory, nine figures — real rigs (`Test3_mia.glb` for role a, `Soldier.glb` for role b), the real pair clips greeting-handshake / greeting-hug (both halves) and `comforting__b` alone, idle / walk / sitting-at-the-table / get-up-chair, the reference rig, and `low_box.glb` (a hand-made box whose mesh bottom lies at −0.3 m); `worldmap.json` + `worldmap_poll2.json` + `worldmap_poll3.json`; see "Pairs world" |
| `props/` | Task 18: a fifth, hand-written world (8 lamps + a world-prop lantern, a picture frame with a picture and a glass slot, three mirror panes, a door prop with a leaf, rooms with ambience, a corridor, a cellar storey) — the ground files come from this directory; see "Props world" |

Read in place, never copied (`repo:` entries of `urls.json`; the fixture source looks
for the repository root above this directory, then above the working directory):
`shared/models/clips/idle.fbx`, `shared/models/clips/walk.fbx` (tracked clip library),
`native/fixtures/assets/props/broadleaf_full.glb` (full) and `…/broadleaf_low.glb`
(low) — a Broadleaf tree, the scatter prop of `terrain.json`,
`native/fixtures/assets/figures/ada_wren.glb` (+ `ada_wren_low.glb`, a character model),
`shared/models/rig/reference.fbx` (served as `/assets/animation-rig`) and, for the
rest-correction comparison only, `figures/johanna_falk.glb` and `figures/bram_holt.glb`.
The `assets/` files were baked in the former demo world (removed 2026-11-09) and moved here
unchanged, so the reference numbers below still hold.

The directory carries a `.gdignore`, so the Godot editor never imports the GLBs
(the compressed one would fail: `EXT_meshopt_compression` is required).

## GLB provenance

- `building_original.glb` = a building model of the former demo world
  (`locations/60820fd3/model3d/building_1792077236.glb`), 184 176 bytes, sha256 `380f6ce1…a847a30f`.
- `building_meshopt.glb` = that world's `.cache/meshopt/380f6ce15ecfc5770183e4ee5d3ee00db8c031477b83453c470aa4d1e847a30f.glb`,
  147 740 bytes — the delivery cache names its entries by the SHA-256 of the source
  (`app/core/glb_delivery.py`), so this IS the copy the server sends for the file
  above, written by `app/blender/scripts/meshopt.py`. Copied read-only.

It uses all three codec modes: 24 `ATTRIBUTES`, 4 `TRIANGLES`, 3 `INDICES`
views; 8 image views stay uncompressed; one fallback buffer
(`{"byteLength": 162768, "extensions": {"EXT_meshopt_compression": {"fallback": true}}}`).

### Hand count of the building (from the original's glTF JSON)

One mesh, 8 primitives. `POSITION` accessor count / `indices` accessor count:

| prim | POSITION | indices |
|---|---|---|
| 0 | acc 0 → 360 | acc 3 → 540 |
| 1 | acc 4 → 48 | acc 7 → 72 |
| 2 | acc 8 → 18 | acc 11 → 24 |
| 3 | acc 12 → 600 | acc 15 → 972 |
| 4 | acc 16 → 283 | acc 19 → 525 |
| 5 | acc 20 → 314 | acc 23 → 480 |
| 6 | acc 24 → 549 | acc 27 → 645 |
| 7 | acc 28 → 48 | acc 7 → 72 |

**vertices = 360+48+18+600+283+314+549+48 = 2220**,
**indices = 540+72+24+972+525+480+645+72 = 3330**. The check demands these
totals from Godot's import of the original AND of the decoded delivery copy, and
byte equality of all 39 bufferViews between original and decoded (the server's
codec is lossless and keeps every view index).

## Terrain

**Overview** (`heightfield.json`): origin (−256, −256), step 256 m, 3 × 3 points, heights `[[0,0,0],[0,4,8],[0,8,16]]`
(`heights[j][i]`, i.e. h = 4·i·j at the lattice). `tile_step_m` 2, `mip_levels_m` [4, 8, 16, 32, 64], `tile_stats` {}.

**Tile index** `["0,0", "5,5"]`. Tiles within 384 m of the anchor (64, 128):
(0, 0) contains the point (distance 0); (5, 5) covers 1280…1536 — its nearest
corner (1280, 1280) is ≈ 1675 m away → not requested. So exactly ONE request
key `0,0` → **tiles = 1**. Tile (0, 0) in `tiles.json` is 5 × 5 at the batch
`step_m` 64 (the code reads dims and step from the payload; the real server
sends 129 × 129 at 2 m), heights `h[j][i] = 2·i + j` (= x/32 + z/64), stats min 0, max 12, err all 0.

The terrain drawn over it is the CDLOD of Task 23 — derivations in "CDLOD terrain" below: the build's first frame
(the bench start camera) is **41 pieces, 1 draw, 64 000 triangles**.

## Anchor (`--goto=harbour`)

The browser bench rule (`pickBenchAnchor`, `Core/World/WorldHeight.cs` `Anchor`):
rows = the `worldmap.json` locations; no id equals `harbour`, so the first row
whose name contains it wins → `loc-house` "Harbour House" (the fogged "Harbour
Cellar" exists only in `locations.json`, which lends names, not rows).
Position from that worldmap row: (64, 128).
y = overview, bilinear: fx = (64+256)/256 = 1.25 → i = 1, tx = 0.25;
fz = (128+256)/256 = 1.5 → j = 1, tz = 0.5.
north = 4·0.75 + 8·0.25 = 5; south = 8·0.75 + 16·0.25 = 10;
y = 5·0.5 + 10·0.5 = **7.5** → anchor **(64, 7.5, 128)**.

Extra rule checks: `LOC-YARD` (id, case-insensitive) → (−100, 2.91357421875, 50)
(overview value, derivation below); no goto → origin (the fixture has no
avatar); `cellar` (in view=3d, not in the world map = fogged), `template`
(pos null), `nowhere` → error.

The bench maths (`Check/BenchMathCheck.cs`) use no fixture file: the path is
the embedded `shared/bench/camera_path_v1.json` (checked byte-identical to the
repository file), the numbers are the hand values of
the browser scene's `smoke_bench_path.mjs` / `smoke_bench_math.mjs` /
`smoke_bench_anchor.mjs` (deleted in plan E3; the maths derivation lives on in
`native/tests/Derivations/bench_math.md`), plus one quarter
point t = 0.3125 → [3.725, 23.84025, 38.99275] (u = 0.25 between keyframes 0
and 1), which — unlike the midpoints — rejects cosine easing.

`--check-bench` drives this fixture world: anchor (64, 7.5, 128) with the
bench label, 0.5 s warm-up + 2 s drive, last camera pose = end keyframe
(0, 24, 40) + anchor = (64, 31.5, 168), target (64, 9, 128).

## Locations

World map rows: house (64, 128), yard (−100, 50, yaw 30°), template (no
position), meadow (300, −200) → **3 placed locations**. Scene files exist for
house and yard; meadow has none (404) → **2 scenes**.

**Datum of each location group** = ground at the pin, fine tile where loaded:

- house (64, 128) lies in tile (0, 0): fx = 64/64 = 1, fz = 128/64 = 2 →
  h = 2·1 + 2 = **4** (the overview there would say 7.5 — the anchor reads the
  overview on purpose, the group the finest ground).
- yard (−100, 50) lies in tile (−1, 0), not loaded → overview:
  fx = 156/256 = 0.609375 (i = 0), fz = 306/256 = 1.1953125 (j = 1, tz = 0.1953125);
  north = 4·0.609375 = 2.4375, south = 8·0.609375 = 4.875,
  h = 2.4375·0.8046875 + 4.875·0.1953125 = **2.91357421875**.
- yard yaw = 30° → rotation.y = 0.5236 rad.

### House scene

`models[0]`: building, `fix_euler` y = 90 (a multiple of 90°, so the snapped and
the exact fix agree), `yaw_deg` 0, `measure` `yawed_xz`, `max_m` 12, anchor
(1.5, −2), `bottom_y` −0.25. By § B2: the turned box's larger XZ side is scaled
to 12, the box centre lands on the anchor, the underside on `bottom_y` →
measured in the location frame: **max(size.x, size.z) = 12, min.y = −0.25,
centre xz = (1.5, −2)**. The variant URL maps to `building_meshopt.glb` →
**buildings = 1, buildings_meshopt = 1, 2220 / 3330**.

`models[1]` (the crate) is an OUTDOOR spec (no room) → placed like the browser's `mountShell` does; its URL
has no fixture → not loadable, no `placeholder_dims` → **models missing = 1**. The house has a (non-roof)
building model, so its recipe plate/wall stay in the (closed, invisible) interior group → **interior +2**.
Mounted there since Task 15, every storey since Task 16: the level-0 wall and the level-1 storey plate (a slab,
shown only on storey 1) → **interior mounted 2**.

### Yard scene (no model → its far-view shell, Task S3c)

No avatar in this world → nothing is open. The yard has no building model, its name carries no nature word
(`detectStyle` → generic, not an area location) → `farShellSource` = **recipe**: the browser stands copies of
the LEVEL plates (no room, level ≥ 0) and of every non-GLASS wall (level ≥ 0, door leaves included, even the
one a door prop fills) outside; everything else stays in the invisible interior group.

- plates: the 8 × 6 plate with a 2 × 1 hole → shell copy (**1**); the 2-point plate → **degenerate +1**.
  Top area = 48 − 2 = **46 m²** (check sums the triangles).
- walls: 4 plain + 1 leaf + the `door_prop` leaf → shell copies (**6**); the glass pane is not part of a shell
  → **interior +1**; the zero-length wall → **degenerate +1**.
- extras: tread + rotated stringer hang in the interior group → **interior +2**; the box with size x = 0 →
  **degenerate +1**.

primitives = 1 + 6 = **7** (all **7 shell copies**); skipped = degenerate 3 + interior (2 house + 1 + 2) 5 = **8**;
panes 0.

Interior mounted (Task 15, hidden at fade 0; every storey since Task 16): the 4 contour walls + the glass pane +
the plain leaf (the `door_prop` leaf is a pane a model would fill — not drawn inside, only in the shell) + the
tread and the stringer + the level-1 plate (its storey's slab) = 9. With the house: **interior mounted = 2 + 9 = 11**.

## Figures (Task S1b)

### Travel additions (Task 41, E6-T1; plan E6 Task 4; plan E7 Tasks 4, 5 and 8)

Plan E7 added the late-start blend (T1/T6c read late, below), the window refresh **T9** and the formation behind a
freely walking avatar leader (**free F4–F7**, after the party formation F1–F6).

The two root worldmaps carry `sync: {clock_age_ms: 300, build_ms: 200}` and Cleo's travel block (id
`fixture-cleo-route`). Since plan E6 Task 4 a row's `travel` block is **display state** (ETA strings, target, journey
id, the name tag's `starts_in_s`): a journey moves through its `travel` **order** (§ A11b), never through row fields.
A travelling row out on the map without a visible order stands on its own `pos` ("journey-pos"); one that names a
location is placed like any row of it. So Cleo (no order, `location_id ""`) stands on her row pos **(260, 4.875, −100)**
(the overview ground is 4.875 past x 256), and poll 2's pos (250, −100) is walked to like any row: a portrait has no
run take, so she walks 1.5 · 0.5 = 0.75 m per 0.5 s frame — x **259.25** after one frame, **250** after fourteen (10 / 0.75 =
13.3: thirteen frames of 0.75 m to 250.25, then the last 0.25 m).

The **hand-written** `travel/` world (borrowing the root heightfield, tile, terrain and layer files; its own
`model3d.json` is `{}`) hosts `--check travel`. The travel orders come from `orders/travel_route.json` (the order wire:
kind `travel`, one actor, sequence walk → loop stand, `travel.waypoints` `[[x, z, t]…]` from `started_at_s`), edited
per case in `Check/TravelCheck.cs`. The route (0, 0, 0) → (100, 0, 100) from motion 100 walks **1 m/s along +x**:

- **T1 / T1b / T2** — the order (issued at motion 100) is first read at `motion_now` 150, a late start (lag 50 s >
  `LagFreshS` 2 s): the figure does not jump but blends from its shown row pos **(−10, −80)** (the first frame) onto
  the track over `PairBlend.BlendS` 0.4 s (plan E7 Task 4), so after 24 frames of 1/60 s it stands on
  Q(150.4) = **(50.4, 0)** although no slot is mounted (the target `loc-goal` is nowhere — a travel is never parked);
  60 frames after the read **(51, 0)** (± 0.01). The window figure below blends the same way from (−30, −80) onto
  **(50.4, 10)**.
- **T6c** — a stranger's window `[[45,10,45],[80,10,80]]` covers to 100 + 80 = **180**; the same id and revision read
  again at motion 151 with the window moved by those 1 s covers to **181**, the drawn step across the poll ≤ 0.02 m.
- **T6b** — a row without the order at `order_seq` 1 (below the window's seq 2) changes nothing; at `order_seq` 5 the
  travel ends (`RowWithoutOrder`) and the figure blends in 0.3 s onto its row pos **(−30, −80)**.
- **T8** — `game_rate` 0: the drawn point stands over 2 s (deviation 0); the thaw poll at the motion the server stood on
  walks on from the same point (the next frame moves 1/60 m ± 0.002).
- **T6** — revision 2 `ended` with row pos (52, 0): **one** arrival (`Stats.Arrive`, also in the perf probe's
  `sync.arrive`), a 0.3 s blend onto **(52, 0)**; reading the ended revision again counts nothing.
- **Line** (T7) — the avatar's own route (0, −80) → (12, −80) → (12, −64) at 1 m/s: the line is the densified remaining
  route — eight points at 4 m, the first 0.3 above the foot on bed x/4, UV √(4² + 1²) = √17 per step, 3√17 + 16 in all;
  4.9 s on, the same build; at 5 s one rebuild with seven points from **(5, −80)** at 5/4 + .3 = **1.55**; a height
  revision rebuilds (**3.55**); past the end no line; the ended order clears the key.
- **T4** (fix round 1, real physics frames, `LocationNav.CreateOutdoor` as the open-air map) — Timeless Traveller on the
  same route accepted at motion 150 on (50, 0); Arrival Traveller without travel block and order stands on **(60, 0)**,
  exactly on the route, out in the open: a **static** agent (decision 7), the traveller a moving one. Both human, radius
  0.25 each: the drawn point passes x = 60 with **|z| ≥ 0.5 − 0.05 = 0.45** and ≤ 3; along it stays on Q (x = 50 + t
  at every frame, the answer's longitudinal share never moves it). RVO's head-on answer only brakes (measured safe
  (0.93 … −1, 0) against desired (1, 0)), so `TravelRefine` turns a braking answer without a share across into a step
  aside to the left (l = 0 counts as left) at the desired speed; once off the line RVO's own answer has a share across.
  Measured: |z| at x = 60 0.499–0.501 m; along it cannot slow down, so the centres may come a little within 0.5 on the
  way in (measured 0.446–0.462 m over six runs; with the braked speed as aside speed it was 0.339 m and |z| 0.447 — too late); the
  check bounds them by one radius (0.25). From the last frame past the figure in which l did not fall
  (≈ 0.5; RVO keeps a little push while the bodies clear) it returns at 0.5 m/s: 1 s later
  max(0, peak − 0.5) ± 0.05, 2 s later max(0, peak − 1.0) ± 0.05 — with the radius sum 0.5 the peak stays below 1 m, so
  the plan's "1.0 after 2 s" reads as "back on the route".
- **T4d** (fix round 2, real physics frames, open-air map, the traveller the only row) — a segment faster than the
  order's nominal speed, as the terrain type `path` (speed_factor 1.2) makes it: route (0, 0) → (120, 0) in 100 s from
  motion 100, `speed_m_s` 1, accepted at motion 150 on Q = (60, 0). The desired velocity is the segment's (1.2, 0). With
  `max_speed` = the nominal 1 m/s RVO caps its answer at (1, 0): along −0.2 < −0.05, across 0, which `TravelRefine`
  reads as braking and turns into a step aside at 1.2 m/s — l = 3 after 2.5 s with no one near (measured |l| 3 on
  8487ed541). `SyncAvoidance` gives a travel `max_speed` = max(nominal, |desired|) = 1.2, so the answer is the desired
  velocity (deviation 0 ≤ 0.05) and the offset stays 0: over 5 s |l| = 0, |z| ≤ 1e-4 and |x − (60 + 1.2 t)| ≤ 1e-4
  (float positions).
- **T9** (plan E7 Task 5, decision 4) — the window refresh. "Frozen Traveller" plays the same route ((0, 0) →
  (100, 0), 1 m/s from motion 100) under a stranger's window, read at motion 100 (τ = 0): the server cuts
  [τ − 5, τ + 30] = [max(0, −5), 30] → `[[0,0,0],[30,0,30]]`, eta = 100 + 30 = 130; 130 − 100 = 30 s ≥ 29 s, so it is
  not marked as reaching the route end and counts. No worldmap poll follows. The refresh is asked every frame
  (`TravelWindowRefresh.Due`): the coverage 130 − MotionNow falls to `LeadS` 10 s at motion 120 (route time 20), so
  exactly one `/play/orders?since=1&windows=1` goes out there (± 2 frames; since = the `order_seq` 1 of the read).
  `travel/orders.json` answers what the server cuts at motion 120: τ = 20 → `[[15,0,15],[50,0,50]]`, eta 150,
  `motion_now` 120, the same id and revision — merged into the track, which now covers to 100 + 50 = **150**; no second
  request (150 − 120 = 30 s > 10 s). At route time 31 the figure stands on **(31, 0)** ± 0.05 (1 m/s along +x). The
  same run without the refresh makes no request and holds at the end of its only section, **(30, 0)** ± 0.05.

The order player's own cases (`tests/TravelOrderPlayerTests.cs`, 60 Hz): T4b/T4c — with the lateral offset at its cap
l = 3, Q moves 1.4/60 = 0.0233 m per frame and the shown normal turns ≤ (π/2)·0.0233 = 0.0366 rad, so the offset point
moves ≤ 3·0.0366 = 0.110 m: every drawn step ≤ **0.133** ≤ 0.135 (a flip at a 90° corner would be √2·3 = 4.2 m); T5 — a
wall at x = 20: Q passes 23 (|P − Q| > 3) at the frame after τ = 23, `healed` 5 s later, 0.4 s after it on Q; T6d — no
`healed` in 60 s, the figure holds at the route or coverage end; T8 late polls — freeze heard 4 s late, thaw 1 s late
⇒ e = −3 s > `SnapS` 2 ⇒ the clock jumps, a 0.4 s blend, then 0 ± 0.01 to Q; freeze 1.5 s late, thaw 0.5 s late ⇒
e = −1 s ⇒ caught up at 20 % in 5 s, never a step backwards.

**The avatar's own journey** (`--check embody`, P6/P6b, decision 9): while the own travel plays the server owns the
motion (`ServerDriven`, no `/play/pos` report); a walk key gives it up where the figure is drawn (one
`POST /play/travel/cancel`, then the first report is an `action`), the server's following `cancel` is skipped; the
HUD's travel request owns the motion from the sending on (`travelRequest` "begin"), a refusal frees it at once.
**Run case** (review R3 K6): gait run 2.1 m/s, l = 3, the travel clock 2 s behind `MotionNow` ⇒ the drawn point is
√(3² + (2.1·2)²) = √(9 + 17.64) = **5.16 m** from the server's point — more than `_POS_STEP_FLOOR_M` 5.0 — but the last
accepted report's age Δt (client stamp) decides: `pos_step_allowance` = max(5.0, 3 · 1.4 · 1 · Δt, 3 · 1.5 · 1 · Δt) m
(the `elapsed` terms of app/core/avatar_position.py, pace factor 1: the travel speed 1.4 and `_POS_WALK_SPEED_M_S` 1.5 since
2026-12-17, 1.4 from 2026-12-10). It reaches 5.16 from Δt = 5.16 / 4.5 = **1.147 s** on ⇒ accepted, no 409 (5.16 / 4.2 =
1.229 s at the 1.4 walk); the review's Δt 0.6 s gives max(5.0, 2.52, 2.7) = 5.0 < 5.16 ⇒ **409** (at 3.4 m/s it gave
3 · 3.4 · 0.6 = 6.12 ⇒ accepted).

**Party formation** (plan E6 Task 5, decision 10; `--check travel` F1–F6). `travel/party.json` holds three rows out in
the open, swapped into the travel world: "Party Leader" on (50, 0) and its followers "Party Follower A"
(`follow {leader, slot 0}`) and "Party Follower B" (`slot 1`) on the server's formation points. The formation
(`motion_orders.formation_slot`, `FollowFormation.Slot`): slot i stands `back = 1.2 · (i // 2 + 1)` m back along the
leader's walked line and `side` = +0.6 (even i) / −0.6 (odd i) along the left normal (−dz, dx)/|d| of the segment there.
On a +x line the normal is (0, 1): A = (x − 1.2, +0.6), B = (x − 1.2, −0.6), √(1.2² + 0.6²) = 1.34 m off the leader. No
open-air map is wired, so no avoidance: the formation alone.
- **F1** — the leader plays `orders/travel_route.json` ((0, 0) → (100, 0), 1 m/s from motion 100), accepted at 150 on
  (50, 0); 1200 frames of 1/60 s (20 m). The follower carries its slot's own motion and closes the rest at
  `min(d / 0.5 s, v_leader + 1)`, so from 3 s on A is 1.2 ± 0.1 behind and +0.6 ± 0.1 aside, B 1.2 ± 0.1 and −0.6 ± 0.1;
  neither comes closer than 0.8 m to the leader (it stays on 1.34). Without carrying the slot's motion the follower would
  trail `v · 0.5 s` = 0.5 m further back.
- **F2** — route (0, 0) → (50, 0) → (50, 30) at 1 m/s from motion 100, accepted at 140 on (40, 0) with the followers on
  (38.8, ±0.6); 1500 frames (25 s): the leader turns left at (50, 0) and stands on (50, 15). A follower keeps to the
  trail: its distance to the route never exceeds |side| + 0.3 = 0.9 m (a short cut, e.g. the chord (40, ±0.6) →
  (50.6, 10), passes 4.7 m off the corner's legs). After the turn the heading is +z, the left normal (−1, 0): A on
  (50 − 0.6, 15 − 1.2) = (49.4, 13.8), B on (50.6, 13.8) ± 0.1.
- **F3** — B's row on (30, −0.6), its slot (48.8, −0.6): 18.8 m > `FollowTrail.SnapM` 10 ⇒ a blend of `PairBlend.BlendS`
  0.4 s onto the moving slot. After 12 frames (0.2 s, half the blend) more than 5 m from (30, −0.6) — a walk at the
  catch-up cap 2 m/s would have covered 0.4 m; after 24 frames on the slot (leader x − 1.2, −0.6) ± 0.05.
- **F4** — after F1 (motion 170, leader on (70, 0)): revision 2 `ended` and the followers' rows on (65, ±2), still with
  `follow` ⇒ no formation, a 0.3 s (`OrderEndBlendS`) blend onto the row points, 20 frames later on them ± 0.01. Then the
  leader's row without order on (80, 0) (order_seq 5 covers the order): it walks there freely, the followers stand on their
  rows for 120 frames (largest deviation ≤ 1e-4, review R2 N6). Then a new journey (80, 0) → (180, 0) from motion 200:
  the followers, 13.9 m off their slots, blend onto them and walk in formation again; 180 frames later A on
  (x − 1.2, +0.6), B on (x − 1.2, −0.6) ± 0.1.

**Free leader formation** (plan E7 Task 8, decision 7, reviews I5/I7/R2 N3; `--check travel` "free F4–F7",
`TravelCheck.CheckFreeLeader`). `travel/free_party.json` holds "Free Leader" L on (0, 0) with `pos_report`
{n 1, at_s 100, tick} — a foreign avatar without order — and "Free Follower A" F0 (slot 0) on (−0.6, −1.2) and "Free
Follower B" F1 (slot 1) on (0.6, −1.2): the slots of L on (0, 0) facing +z (back 1.2 along −z, side ±0.6 along the left
normal (−dz, dx) = (−1, 0) of +z: slot 0 = (0 − 0.6, −1.2), slot 1 = (0 + 0.6, −1.2)). The world map is polled by the
client's `PollScheduler` (`PollSpec.Worldmap3d`, push stream connected ⇒ 6 s interval, 3 s minimum spacing) on the
manager's clock, 1/60 s frames; fetch 1 at 0 s is answered at once, fetch 2 starts at 6.0 s.
- **free F4** — fetch 2 is answered at 8.25 s with L's report n 2 on (0, 6), reason `stop` (velocity 0 ⇒ the glide at
  `RemoteWalk.GlideMinMS` 1.5 m/s). The glide lasts until the rest is within `ArriveM` 0.05 m: (6 − 0.05) / 1.5 = 3.967 s
  ⇒ t_h = 8.25 + 3.967 = 12.217 s (at the 1.4 m/s before 2026-12-17: answered at 7.95, 4.25 s, t_h 12.20). A drawn speed
  of 1.5 > `MovingMS` 0.1 m/s is a moving frame, so the formation holds;
  the trail runs along +z, so from 1 s into the glide F0 = (−0.6, z − 1.2), F1 = (0.6, z − 1.2) ± 0.05 (the follower
  carries its slot's motion, a gap below `StandM` stays). Fetch 3 starts at 12.0 s = t_h − 0.217, still in flight at the halt.
- **free F5a / F5c** (fetch 3 never answered) — after the halt the slots stay on (∓0.6, 6 − 1.2 = 4.8). From t_h + 2.0
  (`FreeHoldS`) the moving rule is over, but no S was seen and t_h + 8.0 (`SettleWaitMaxS`) is not reached ⇒ the
  formation holds: F0/F1 on (−0.6, 4.8) / (0.6, 4.8) ± 0.05 up to t_h + 8 − 2 frames (no glide back to the rows of the
  last poll, (∓0.6, −1.2)). At t_h + 8.0 the cap ends the hold: `OrderEndBlendS` 0.3 s onto the rows known then —
  fetch 1's (−0.6, −1.2) / (0.6, −1.2) — ± 1e-3 at t_h + 8.3 (+ 2 frames); still 3 fetches (single flight).
- **free F5d / F5b** — fetch 3 (begun 12.0 s = t_h − 0.217) is answered at t_h + 0.5 with L's stop row on (0, 6), where L
  is drawn ⇒ S = t_h + 0.5. Its fetch began before S (12.0 < 12.717) ⇒ the hold goes on: on (∓0.6, 4.8) ± 0.05 up to
  t_h + 3.0. S signals the poll once: the minimum spacing puts the next start at 12.0 + 3.0 = 15.0 s = t_h + 2.783 (± 0.1),
  not at the 6-s tick 18.0 = t_h + 5.783. Fetch 4 is answered at t_h + 3.0 with F0 (−0.6, 4.8), F1 (1.2, 4.8)
  (`stand_up` set it 0.6 m aside): fetched at 15.0 > S 12.717 ⇒ `SettleDone` ⇒ a 0.3 s blend, on the rows ± 1e-3 at
  t_h + 3.3 (+ 2 frames).
- **free F7** — F4 with F1's row carrying `place {id bench-1, slot 0}` in every answer: `StandsFree` is false ⇒ F1 is
  never in the formation and stands on its row (0.6, −1.2) ± 1e-3 through the glide; F0 as in F4.
- **free F6** — fetch 2 answered at 10.0 s with n 2 on (0, 6), reason `tick`, at_s 100 + 6/1.5 ⇒ velocity (0, 1.5), the
  glide at 1.5 m/s. Fetch 3 starts at 12.0 s (L on (0, 3.0)) and is answered at once with n 3 on (40, 2.8), at_s + 0.5:
  40 m > max(5, 4.5 · 0.5 = 2.25) = 5 ⇒ `RemoteWalk` sets L there (4.2 · 0.5 = 2.1 from 2026-12-10, 10.2 · 0.5 = 5.1 before). The frame's 40 m > `SnapM` 10 starts a new `free:`
  trail with the one point (40, 2.8) and no velocity, so the slots lie behind it along L's facing +z: (40 − 0.6,
  2.8 − 1.2) = (39.4, 1.6) and (40.6, 1.6). The followers are ≈ 40 m off ⇒ a `PairBlend.BlendS` 0.4 s blend: after
  0.2 s more than 5 m on (a walk at the catch-up cap 0 + 1 m/s would have made 0.2 m), after 0.4 s (+ 2 frames) on the
  slots ± 0.05. The old trail would have kept the segment (0, 2.8) → (40, 2.8) and put them on (38.8, 3.4) / (38.8, 2.2).

`scatter_reference.json` was regenerated with its own `scatter_reference.mjs` after
the root map additions; its output is unchanged (it consumes locations/world props,
not character routes or sync). No generated fixture was edited by hand.

### The three characters of `worldmap.json`

| name | row | model3d answer | rule |
|---|---|---|---|
| Ada Wren | `location_id ""`, `pos` (−50, 30), `height_cm` 160, `model_sig` `ada-1` | GLB, rig `mixamo`, not `normalized` | **free** (wilderness) |
| Bram Holt | `location_id` `loc-house`, `room_id` set, `pos` (63, 127), `height_cm` 180 | `format` `fbx`, rig `generic`, `texture_url`, `clips` {walk loop, sit once} → `animals/animal_takes.fbx` + `animals/animal_basecolor.png` | **tile** (far-view huddle) |
| Cleo Marsh | `location_id ""`, a `travel` block (display fields only), no `height_cm`, no `model_sig`, `avatar_url` `/characters/Cleo%20Marsh/images/cleo.png` | `null` = 404 | **journey-pos** (row pos, plan E6 Task 4) |

→ **figures = 3, glb_figures = 2, placeholders = 1** (Bram's FBX is a model — Task 34, "Animals world"; 404 → the
fallback pool, whose manifest `/static/fallback-models/manifest.json` this fixture does not serve (404) → **pool failed
→ the portrait**, Task 29). Bram's FBX and its texture are downloaded once each (2 byte requests); his actions are his
three takes **[idle, sit, walk]** (no alias adds one: `run`, `lie`, `dance`, `wave` find no needle), sit once, walk
loops, and he stands in the idle take. Cleo's `avatar_url` is a character image
(`/characters/{name}/images/{file}`), so it is asked for as the cut-out `…/cleo.png?transparent=1`
(`transparentPortraitUrl`), answered with `props/poster.png` (2 × 2 PNG) → the picture replaces the initials "CM".

**Ada** stands on her own point (no placed location): (−50, 30). Tile (−1, 0) is not
loaded → overview: fx = (−50+256)/256 = 0.8046875 (i = 0, tx = 0.8046875),
fz = (30+256)/256 = 1.1171875 (j = 1, tz = 0.1171875);
north = 0·(1−tx) + 4·tx = 3.21875, south = 0 + 8·tx = 6.4375,
y = 3.21875·0.8828125 + 6.4375·0.1171875 = **3.595947265625** → (−50, 3.595947265625, 30).

**Bram** is in `loc-house` (placed, no `map3d.area_model` → building, a mounted tile). His `room_id` names no room
the house scene gives a floor (no `floor_plan` entry → no centre), so the room ladder puts him in the huddle and does
not hide him: one character of one → x = (0 − 0)·2.3 = 0, z = width·0.36 with width = bounding box of
the boundary ±6 = 12 → z = 4.32; yaw 0 → world (64 + 0, 128 + 4.32) = (64, 132.32).
Height = the TILE ground ladder (Task 29, `tileGroundY`): no lattice, no declared floor, no plate → the datum 4, against
the world in the loaded tile (0, 0): h = 2·(64/64) + 132.32/64 = 2 + 2.0675 = 4.0675 (the tile is linear in i and j,
so bilinear = linear) → the higher one, **4.0675** → (64, 4.0675, 132.32).

**Cleo** travels, but her row's `travel` block is display state (plan E6 Tasks 4 and 6: no waypoints, no progress) and
she has no order, so she stands on her row pos (260, −100).
Overview: fx = (260+256)/256 > 2 → clamped to 2 (i = 1, tx = 1); fz = 156/256 = 0.609375
(j = 0, tz = 0.609375); north = heights[0][2] = 0, south = heights[1][2] = 8;
y = 8·0.609375 = **4.875** → (260, 4.875, −100).

**Heights.** Ada's GLB is 1.74 m tall in the file (glTF POSITION max y 1.7400002,
min y −1.8e−7; Blender's `measured.dims_m` z = 1.74), not normalised in the fixture
answer → scale = 1.60 / 1.74 → measured body height **1.60**. (The real server marks this
file `normalized` — its sidecar lists the `normalize` step — and would draw it at 1.74;
the fixture says `false` to exercise the scale rule.) Bram's FBX animal is 0.5 m tall in the file → scale 1.80 / 0.5
= 3.6 → **1.80** (an animal that tall is a fixture's licence; the scale rule is the point).
Cleo is a portrait: no body height, her tag anchors at `tagAnchorY(null)` = −0.15 m (below the sprite).

### Clips (Task 27 poses, Task 28 the whole library)

The clip choice follows the browser's movement poses (rules: `native/Core/Figures/FigureClips.cs`,
vectors `shared/test-vectors/figure_clips.json`). `movement_poses` names three poses:
`standing` → `" Stand-Relaxed "` (public `idle`), `walking` → `mob1-walk` (public `walk`),
`running` → `""` (public `run`); the other four are absent. Resolved (`resolveMovementPoses`: trim +
lower-case, blank or missing → the pose default): standing **stand-relaxed**, walking **mob1-walk**,
running **run** (blank kind → default), swimming/treading_water/crawling/crawling_rest their defaults.

**The listing** (`animation_clips.json`, nine entries, listing order = download priority and commit order;
`urls.json` decides what exists):

| # | kind (as committed) | set | file | flags | download |
|---|---|---|---|---|---|
| 1 | `stand-relaxed__a` (role `a` → `<kind>__<role>`) | "" | — | loop | **404** |
| 2 | `idle` | "" | — | loop | **404** |
| 3 | `stand-relaxed` | female | — | loop | **404** |
| 4 | `Stand-Relaxed` (spelled as listed) | "" | `shared/models/clips/idle.fbx` | loop | ok |
| 5 | `walk` | female | — | (missing = loop) | **404** |
| 6 | `walk` | "" | `walk.fbx` | (missing = loop) | ok |
| 7 | `waiting` | female | `female/waiting.fbx` | loop, `root_motion.mode` keep → root motion | ok |
| 8 | `waiting` | "" | `waiting.fbx` | **one-shot** (`loop: false`) | ok |
| 9 | `reading` | "" | `reading.fbx` | **one-shot**, `root_motion.mode` strip → no root motion | ok |

→ **clips_loaded = 5, clip_failures = 4**, every URL requested exactly once over the whole run.
`commitInListOrder` (first file per (kind, set) wins, a failed one leaves a gap): kinds in commit order
**[Stand-Relaxed, walk, waiting, reading]** — `waiting` with two sets (female from #7, "" from #8); no female
`stand-relaxed`/`walk` (both 404). The browser keeps the kind as the server spells it in the index and
lower-cases only when it names the actions.

**Ada's set chain** (`animation_sets: ["female"]` in both polls; `clipsFor` = per kind the first file along
`[female, ""]`): Stand-Relaxed → "" (#4), walk → "" (#6, the female one failed), **waiting → female (#7)**,
reading → "" (#9) — four clips. Her **actions** (the `Figure` constructor): the four names lower-cased —
`stand-relaxed, walk, waiting, reading` — then the `CLIP_SYNONYMS` aliases a name does not carry literally,
through `resolveClipName` (exact before substring, needle order ranks): `idle` ← needles idle (no name is or
contains it), **stand** (`stand-relaxed` contains it) → alias `idle` = the stand-relaxed clip; `walk` literal;
`run`, `sit`, `lie` (lie/lay/sleep), `dance` (dance/samba), `wave` (wave/greet): no name contains a needle (`waiting`
holds none of them) → **actions [stand-relaxed, walk, waiting, reading, idle]**, kinds_bound = 5 + Bram's 3 = 8,
`missingClipKinds` = none → unbound_clips = 0. The loop flag is the FILE's: Ada's `waiting` loops (#7) although
the neutral #8 is a one-shot; `reading` is a one-shot.

**Track list of the clip files** (from the FBX connection table, read with a 60-line
binary-FBX reader outside the repo — not from Godot): both files hold 70 Model nodes
(Armature + 69 LimbNodes of the reference rig) and 53 AnimationCurveNodes with curves:
`Lcl Rotation` on 52 bones — Hips, Spine, Spine1, Spine2, Neck, Head, and per side
Shoulder, Arm, ForeArm, Hand, UpLeg, Leg, Foot, ToeBase (16) and Thumb/Index/Middle/Ring/
Pinky 1–3 (30) — and `Lcl Translation` on Hips only. Not keyed: HeadTop_End, LeftEye, RightEye,
LeftRibbon1, LeftRibbon2, both Toe_End and the ten `…4` finger/thumb tips (17 bones).

**Ada's skeleton** (glTF `skins[0].joints`): 52 joints — exactly those 52 keyed bones
(`mixamorig:` names; the 17 unkeyed reference bones are absent).

Bound per clip = 52 rotation tracks + 1 hips position = **53**; stand-relaxed + walk on the one
GLB figure → **bound_tracks = 106**, unbound_clips = 0.

Bound per clip = 52 rotation tracks + 1 hips position = **53** (all four files are takes on the reference
rig; Ada carries the same 52 joints of each); four clips on the one GLB figure → **bound_tracks = 212**.

Godot's FBX importer emits only the curves that move and keeps the constant ones as the node default; the
retarget writes those back as one-key tracks, which is why the count is the file's 53. The check proves the
binding on the standing clip (`idle.fbx` served as Stand-Relaxed): after one evaluation Ada's `LeftUpLeg` (a
moving track) holds key 0 rest-corrected and her `LeftForeArm` (no Godot track — constant in the file) the
corrected node default; both differ from her own rest, so an unbound track would fail.

**Hips** (`mapHipsTrack`, vectors `hips_tracks.json`): with P the hips' parent frame in the template (root
transform included, three's `parent.matrixWorld`), the local track value is `rest + P⁻¹·(0, b, 0)` with
`b = (|y|·scaleFix − ref)·k`, `k = (P·rest).y / ref`, `ref` = the rig's rest hips height (1.1303). In world terms
`P·value = P·rest + (0, b, 0)`: x and z stay at the rest (in place), and
`y_world = (P·rest).y + (|y| − ref)·(P·rest).y/ref = |y|·(P·rest).y / ref` (scaleFix 1: idle's hips median ≈ 1.10 is
not above 1.5 × 1.13). The check reads Ada's posed hips back in that frame and demands exactly this.

### Clip choice (`CheckClipChoice`, `Figure.play` over Ada's five actions)

| asked | `clipKindChain` (poses as above) | `resolveClipKind` → action | pace (`gotFamily` by family) |
|---|---|---|---|
| (poll 1, standing, `activity_animation` "") | `standingClipFor("", idleClip(walk_run)="")` = stand-relaxed | **stand-relaxed** (exact) | 1 |
| `waiting` | [waiting, stand-relaxed, idle] | **waiting** (the female file) | 1 |
| `idle` | [idle] | **idle** (the alias) | 1 (family idle found) |
| `lie` | [lie, sit (CLIP_FALLBACK), stand-relaxed, idle] | **stand-relaxed** (lie/sit: no relative) | 1 (family lie ≠ idle/run) |
| `Run-Fast` → `run-fast` | [run-fast, walk (fallback of family run), stand-relaxed, idle] | **walk** | **1.5** (run family missing) |
| "" | the standing pose's kind stand-relaxed | **stand-relaxed** | 1 |

The pace is the player's `speed_scale`; a switch to another action is `play(action, 0.25)` (the browser's
`fadeIn/fadeOut(0.25)`), the same action for another kind only changes the pace.

### Second poll (`worldmap_poll2.json`)

Bram is gone → **figures = 2**. Ada moves to (−40, 30), her `model_sig` becomes `ada-2` (`model_rev` stays r1)
→ `model3d` is asked again (2 requests), the GLB URL is unchanged → no second download (template cache per URL
and set chain), clips not downloaded again. Cleo has no `model_sig` and no `model_rev` (absent both times) →
not asked again. Cleo's row pos moves to (250, −100) (her `travel` block is display state since plan E6 Task 4).
Ada's row now says `activity_animation: "reading"`. Cleo walks to her new pos — the first-frame and sixth-frame numbers
are derived under "Travel additions" above.

The browser's NPC walk (Task 30, `npcWalk.ts`, vectors `npc_walk.json`), stepped by the check in frames of
dt = 0.5 s. Nothing moves until the first frame: Ada still stands at (−50, 3.595947265625, 30). Her goal is the free
point (−40, 30) at its terrain height **3.7705078125** (fx = 216/256 = 0.84375, north = 3.375, south = 6.75,
y = 2.9794921875 + 0.791015625); the ground under her is `grass` (no `meta.movement` → `walk_run`, no water).
- Frame 1: distance 10 > `RUN_DISTANCE` 6 on `walk_run`, not travelling → **runs**: step = min(10, 3.5·0.5 = 1.75;
  `NpcWalk.RunSpeed` 3.5 m/s since 2026-12-17 — 1.4·1.8 = 2.52 from 2026-12-10, 3.4·1.8 before) → x = **−48.25**; the root height eases ×4/s: min(1, 0.5·4) = 1 → y = 3.7705078125 at once. She turns into the step:
  yaw target atan2(1, 0) = π/2, eased min(1, 0.5·10) = 1 → **π/2**. The clip: `moveClip(walk_run, true)` = the running
  pose's kind **run** → chain [run, walk (`CLIP_FALLBACK` of the run family), stand-relaxed, idle] → the **walk** take
  at the stand-in pace **1.5** (no run family bound).
- Frames 2–3: 8.25, 6.5 > 6 → runs again → x = −46.5, −44.75. Frame 4: 4.75 ≤ 6 → walks min(4.75,
  1.5·0.5 = 0.75; `WALK_SPEED` 1.5 m/s since 2026-12-17) → x = **−44.0**, clip `moveClip(walk_run, false)` = `mob1-walk` → chain [mob1-walk, walk,
  stand-relaxed, idle] → **walk** at pace 1.
- Frames 5–9: 0.75 each → −43.25, −42.5, −41.75, −41.0, −40.25. Frame 10: 0.25 > 0.05 → the whole 0.25 (the
  direction is exactly +1 on x, so x lands on **−40**). Frame 11: distance 0 ≤ 0.05 → standing; no marker, no neighbour within 4.5 m → she keeps facing
  +x; `standingClipFor("reading", "")` = **reading** (exact),
a one-shot: advanced past its end the player stops and the skeleton keeps the clip's LAST frame (her
LeftUpLeg equals the bound track at t = length — the browser's `clampWhenFinished`).

**Model revision** (`refreshIfChanged`): the same poll again (sig ada-2, rev r1 = the `model.model_rev` she was
loaded with) → no request (still 2); the same poll with `model_rev: "r2"` → one reload → **3** requests, the
GLB still downloaded once (same URL).

**Model queue** (width 3, `createFocusQueue`): the three poll-1 jobs are pushed in one pass; the check's focus
target is (263, 0, −100) (near Cleo at y 0). Distances² Cleo 3² + 4.875² = 32.8, Bram (64, 4.0675,
132.32): 199² + 4.0675² + 232.32² = 93 590, Ada (−50, 3.596, 30): 313² + 3.596² + 130² = 114 882 → start order **Cleo, Bram, Ada** (no avatar in the fixture; the avatar
priority is a unit test, `FigureRuntimeRulesTests`).

### Tiers (`CheckTiers`, npcs.ts `tickFigureTiers` with main.ts' 25/35 m)

Ada's model3d answer carries `low_url` (the tracked low bake of the same Ada GLB). Her wish starts **full**
(`tierWanted.get(name) ?? 'full'`); per tick: distance < 25 → full, > 35 → low, else the last wish. The camera on
her +x side at 30, 24, 30, 36, 30, 24, 36 m → **full, full, full, low, low, full, low**. The first low loads the
low edition (one download of the `tier=low` URL, no model3d request — the tier reuses the answer it has), the way
back to full and the last low are cache swaps (no download): the full URL stays at 1 download, the low at 1. The
low bake has the same 52 joints → 212 bound tracks as well.

### Retired models (`CheckRetire`, Task 35, figures.ts `retireModels` / `freeRetired`)

After the tiers Ada wears her low edition and three templates are built: Ada full, Ada low, Bram. A retirement pass
frees **nothing** — every template's URL is named by a current model3d answer (Bram's answer stays known although his
figure left in poll 2, like the browser's `tierCache`). Then Ada's model changes: `model_rev` r3, and the answer
(a check override, `FixtureSource.ModelAnswers`) now serves the old LOW file as her only edition (no `low_url`). The
reload reuses the low template (same URL, set chain and height → no download), so Ada's body is live on it. The full
edition's URL is now named by no answer and shown by no figure → the pass frees **exactly 1** template and the count
drops 3 → 2; a second pass frees 0; Ada keeps animating on the template she uses.

### Placement orchestration on its own (`CheckPlacementRule`, `FigurePlacement.Plan`)

A hand tile `h`: centre (10, 0, 20), yaw 90° (tileToWorld(lx, lz) = (10 + lz, ·, 20 − lx)), width 10, a building,
CLOSED (fade 0), room "hall" with a centre; tile ground 0.5, terrain 0.25 everywhere. Amy and Zed on its ground, Hal in
"hall" → sorted Amy, Hal, Zed (i 0..2 of 3): x = (i − 1)·2.3, z = 3.6 → (13.6, 0.5, 22.3), (13.6, 0.5, 20),
(13.6, 0.5, 17.7); Hal hidden (closed interior), the others not; all three snap (first placement) and their shown
placement becomes {null, false}. A traveller (any travel block, plan E6 Task 4: display state) with a `pos` → its pos on
the terrain (7, 0.25, 8, "journey-pos"); a traveller without `pos` and a row with neither location nor `pos` → off
the map; Run's live journey (id, `starts_in_s` 99) changes nothing → its pos (0, 0.25, 0, "journey-pos"); Wil in the wilderness (5, 6) whose last placement
was in a room → "free", a SNAP, shown reset to {null, false}.

### Importer cross-check against three (`rest_reference.json`)

The ORACLE of the rest-pose correction is now `shared/test-vectors/retarget.json` (hand cases [1]–[10] of
`scripts/smoke_clip_retarget.mjs`, consumed by `native/tests/RetargetVectorTests.cs`); the C# math lives in
`native/Core/Figures/RestCorrections.cs` on plain pose data. `rest_reference.json` stays as an IMPORTER
cross-check only — it proves what no vector can: that Godot's FBX/glTF importers hand that math the same clip
values and rests as three's loaders, and that the Godot adapter's sole sampling off the skinned mesh
(`RestAdapter.Gather` and `Compute`, the input of `footStance`) finds what three's `restSolesOf` finds (Bram's foot stance).
The values are the browser's own output:

    node native/fixtures/rest_reference.mjs      # from the repo root; needs npm install

The script bundles itself with esbuild, loads the reference rig and the clips with three's `FBXLoader` and
three demo bakes with `GLTFLoader` (images stripped), runs `restPoseOf` → `restCorrections` →
`bindRelativeValues` and writes per model the corrected-bone count, the bones a stance rule turned, and for idle
@ 0 s / 5 s and walk @ 0 s / 0.4 s the raw clip quaternion and the corrected one for 16 bones. Re-run it when
an importer, a clip or one of the rigs changes, and commit the JSON.

| model | corrected bones | stance rule | why it is in |
|---|---|---|---|
| Ada Wren | 51 (all but the hips) | none | the `--check` figure (Ada) |
| Johanna Falk | 51 | **leg** (both legs, upleg → toebase) | `legStance` on real rests |
| Bram Holt | 51 | **foot** (both feet + toebase) | the mesh-sole sampling feeding `footStance` |

`CheckRestReference` demands, per model, the same corrected-bone count and stance set, and per sample and bone:
Godot's clip value within 0.5° of three's (measured 0°) and the corrected rotation within 0.5° (measured max
0.056°, 192 comparisons); end to end on Ada after `Seek` of the bound clip, her pose within 0.5° (measured max
0.04°).

## Scatter (Task S3)

### Reference vectors (`scatter_reference.json`)

The generator `scatter_reference.mjs` bundled itself with esbuild (like `rest_reference.mjs`) and ran the
browser's own functions (`scatter.ts`, `occupancy.ts`, `scatterLod.ts`, `undergrowth.ts`). Plan E3 deleted
the browser scene and with it the generator, so the JSON is FROZEN: it is the browser's last word, and the
generator's last state is `git show f4ee783afbe52098c1531253bbb0b780a714b789:native/fixtures/scatter_reference.mjs`. A change to
the C# port that moves these numbers is a deliberate re-derivation, not a regeneration. `Check/ScatterCheck.cs` demands every instance (x, z, yaw,
variant) within **1e-6 m** of the TS output:

| case | input | what it exercises |
|---|---|---|
| `plain-ring` | concave L ring, 5 / 100 m² | the stream, the ring test |
| `footprint-hole-clearance` | 50 × 40 box, a 10 × 10 footprint + a prop box turned 30°, clearance 1.5 m | `footprintDistance` / `propBoxFootprint` |
| `occluder-above` | same box, a triangle painted above | the occluder subtraction |
| `spacing` | 30 / 100 m², `min_spacing_m` 2.5 | the spacing buckets |
| `maxpoints-prefix` | the same with `maxPoints` 25 | must be the PREFIX of `spacing` (checked) |
| `cell-variants-occupancy` | half-painted cell (1, 0), 3 variants, epoch seed `…:e4` (7265 s / 30 min), a pre-filled occupancy with two foreign circles and one of the row's OWN tag, `occupyR` 2 > spacing 1.5 | `scatterCellInstances`, the variant formula, the own-tag exemption |
| `cell-pinned-aligned` | the same with `variant` 1 and `yaw_mode aligned` 90° | the pin, the aligned yaw without an axis |

Plus `instanceHash`, `undergrowthShade`, FNV-1a seed hashes and the sha256 of the
64 × 64 blade texture (with four sample texels).

### E4 rows and world props (Task 36)

The same generator wrote an `e4`
section in the reference (frozen with it). Its row input is `e4_terrain.json`: a straight fixture
stroke from (16,30) to (96,30), width 6. Along rows run first, then edge and
center rows, sharing real cell occupancy. The edge uses ribbon `opposite`,
aligned yaw 0, offset **0.8 m**, jitter **5 m**, reshuffle **120 game minutes**
and pinned variant 2. At 14465 and 21665 seconds its epochs are 2 and 3;
the reference holds 8 along / 10 edge / 1 center and 8 / 9 / 1 respectively.

This extension is separate from `terrain.json` because the current native
`ScatterCheck` explicitly requires zero unported rows. The row-porting task can
consume `e4.epochs` without rebasing the existing spread/undergrowth checks.
The existing fixture baseline remains 453 scatter instances, 211 drawn, and
370 undergrowth parent points (the sampler's; what is drawn from them is the styled layer's, see below).

`worldmap.json` adds three fixture props at (64,128), (264,128), (564,128).
Against the reference camera (40,30,110), horizontal distances are
`sqrt(24²+18²)=30`, `sqrt(224²+18²)≈224.722` and
`sqrt(524²+18²)≈524.309` m: full, low, culled at 105/135/360 m.
The near prop sits on the fine tile at 4 m; the other two use the overview's
clamped east edge at z=128, `(8+16)/2=12` m. The reference serializes the
world-prop scene specs, scaled cfg, distances and tiers under `e4.worldProps`.

### The fixture world (`terrain.json`, anchor of `--goto=harbour`)

- **Areas**: `area-wood` (forest) `[[8,72],[200,72],[200,200],[8,200],[8,72]]` —
  `cleanRing` drops the closing duplicate → 192 × 128 m; `area-path` (path) the
  strip 100…110 × 60…210 painted OVER it (an occluder for both layers).
  `forest` carries `meta.undergrowth` 0.02 and `sway_m` 0.2; `path` none.
- **Rows** of the wood: #0 the Broadleaf (`prop_height_m` 8, `min_spacing_m` 3,
  `sway_factor` 0.5 → wind 0.2 · 0.5 = 0.10 m, `ground_offset_m` −0.1, tiers
  `full`/`low`), #1 the built-in tuft (no model, h = 0.8).
- **Window**: anchor (64, 128) lies in cell (1, 2); k = ceil(120 / 64) = 2 →
  cells x −1…3, z 0…4 = **25**, row-major from (−1, 0). The wood's box 8…200 ×
  72…200 meets cells x 0…3, z 1…3 = 12 of them.
- **Wanted per cell**: trees round(4096 / 100 · 1.0) = round(40.96) = **41**,
  tufts round(61.44) = **61**; undergrowth density 0.8 · 100 · 0.02 = 1.6 per
  100 m² → round(65.536) = **66** (each per-cell layer must stay ≤ 66).
- **Footprints**: house ±6 at (64, 128), yaw 0 → the square 58…70 × 122…134
  (inside the wood); the yard turned 30° at (−100, 50) (outside); the prop box
  (150, 160), yaw 30°, half 3 × 1.5 → corners (150 + lx·cos30 + lz·sin30,
  160 − lx·sin30 + lz·cos30) = (146.652, 160.201), (151.848, 157.201),
  (153.348, 159.799), (148.152, 162.799).
- **Clearance**: estimated (no mesh yet) tree 8 · 0.5 = **4 m**, tuft 0.8 · 0.5 =
  0.4 m. Measured from the full GLB's POSITION bounds: x −0.70574…0.76030
  (1.46604), z −0.64740…0.75268 (1.40008), y −0.95243…0.78964 (1.74207) →
  spread 1.46604 / 1.74207 = **0.84155**; the low GLB gives 1.43363 / 1.71079 =
  0.83799; the widest wins → clearM = 0.84155 · 8 / 2 = **3.3662 m**, and the
  wood is re-sampled once the measurement lands (`noteSpread`).
- **Heights**: everything stands on tile (0, 0) of `tiles.json`, h = 2·i + j at
  64 m steps = x/32 + z/64; trees + `ground_offset_m` −0.1.
- **Triangles per instance**: full tier 17 727 indices / 3 = **5909**, low tier
  4431 / 3 = **1477** (the GLBs' accessor counts; the sidecar of the low file says
  `tris 1477, tris_before 5909`); the tuft cone 5 sides + 5 base = **10**; the
  undergrowth (terrain look stage 4a) draws the fixture's unstyled kind as the `grass` style — grass and tall grass,
  both a three-card star of 3 × 2 = **6** triangles (one winding, the program draws both sides).
- **Undergrowth cells** within 128 m of (64, 128): candidates x −1…3, z 0…4
  (25). Distance of the anchor to each cell's square per axis: x cells
  −1/0/1/2/3 → 64/0/0/64/128, z cells 0/1/2/3/4 → 64/0/0/64/128. A cell is in when
  dx² + dz² ≤ 128²: every pair except those combining 128 with a non-zero other
  axis — (3, 0), (3, 3), (3, 4), (−1, 4), (2, 4) → **20 cells**, nearest first,
  ties in string order (`0,1`, `0,2`, `1,1`, `1,2`, …).
- **Far camera** (2000, 50, 2000): every entry's instance sphere (the wood's,
  radius ≤ hypot(192, 128)/2 + 8.5 ≈ 124 m) is ~2.6 km away → every entry hidden,
  undergrowth beyond every element's cull + 10 m (≤ 100 m) → **0 instances drawn**.
- **Counts after the LOD at the fixture camera** (40, 30, 110), forward (1, 0,
  0.5), vertical FOV 45°, aspect 16:9: NOT hand-derived — they are the reference
  script's run of `instanceTier`/`instanceVisible`/`inViewCone` over the TS
  sampler's points (fresh tiers, full tier mounted): trees 84 low + 16 full, tufts
  111 low. The check then demands triangles = 84 · 1477 + 16 · 5909 + 111 · 10 = **219 722** for the scatter.
  The undergrowth (terrain look stage 4a) no longer reads the reference's one-tuft `visible`/`height0`/`texture`:
  per layer the parent points must equal the reference's, each parent's element must be the `grass` mix's pick of
  its own position hash (Grass < 0.90 ≤ TallGrass), the clump children at most 4 per parent and of the fill mix, and
  every part must draw exactly the instances within its cull (fade end + 10 m) of the camera, counted by the check
  from the part's positions; triangles = Σ drawn × 6. The run on the fixture: 11 layers, 1194 instances (370 parents
  + 824 children of the cells within 40 m of the anchor), 130 drawn, 780 triangles.
- **Not in the fixture on purpose**: `along`/`edge`/`center` rows — the native
  client skips them (S3 report), and a fixture with one would make the browser's
  occupancy differ from the port's.
- **The worker build (Task 26, `CheckWorker`)**: the window moves one cell east,
  (64 + 64, 128) → cells x 0…4 (the column x = −1 leaves, x = 4 comes); the
  undergrowth window round (128, 128) keeps **20** cells (the same 25 candidates
  shifted by one column, the same five corners out). `SetAnchor` returns with the
  old props standing (`Rebuilds` unchanged, none disposed) and a build on the
  worker; the undergrowth has dropped its leaving column at once and misses the new
  one until its worker build lands. The same terrain is set again while that build
  runs → the build is thrown away (**discarded 1**), the old props draw until the
  new terrain's build stands, then all of them are gone. Two moves in a row
  ((192, 128) then back to (64, 128)) = **2** builds (the second coalesced behind
  the first). Back at the anchor the worker's window is the reference again: every
  row's points, the bins at the fixture camera (84 + 16 trees, 111 tufts) and the
  undergrowth's 11 layers / 370 parent points and their per-part counts — the same function the inline
  boot build runs, so equality here is the before/after proof.

## Ground surfaces (Task S3b)

`node native/fixtures/ground_fixture.mjs` writes the layer bake, the library and the PNG;
`ground_reference.json` was written by `ground_reference.mjs` from the browser scene's own TS functions;
plan E3 deleted that scene and the generator (last state: `git show f4ee783afbe52098c1531253bbb0b780a714b789:native/fixtures/ground_reference.mjs`),
so the reference is FROZEN. The fixture script is deterministic: a re-run is byte-identical. `Check/GroundCheck.cs` compares the C# port with the reference (1e-9; pairs, keys, bytes exact)
and the rest with the numbers below.

**The bake is cut down in ONE place**: `tile_m` = 32 instead of 256 (a 32² id mask and a 64² sd mask per tile;
32 because `wantedTiles` refuses more than 64 tiles per axis in its 560 m radius). Every other number is the
server's: id 1 m, sd 0.5 m, band 8 m, zero 128, 127/8 = 15.875 codes per metre,
`code = clamp(round(sd · 15.875) + 128, 1, 255)`; rule 3 of § A16.7 collapses an id texel to (own, own) when its
nearest sd texel lies farther from the line than ½ blend(A) + min(0.5, ½ blend(A)) + 1 m (path: 1 m,
forest: 2.25 m).

Layers: 0 grass (`grass`, 1.5 m), 1 forest (`forest`, 1.5), 2 path (`path_blend`, 0 = hard cut), 3 lake (water,
bed `grass`, surface `grass`, 1.5), 4 meadow (`meadow_tex`, 1.5). Tiles: 2,3 uniform forest; 3,3 forest | path at
x = 100 (path painted later = A, sd = x − 100); 4,3 path | forest at x = 140 (sd = 140 − x); 2,4 forest | grass at
z = 139 (forest = A, sd = 139 − z); 3,4 uniform meadow; 5,3 uniform lake. Overview: origin (32, 64), step 8,
24 × 24, forest except cell (0, 0) = lake and columns i ≥ 20 (x ≥ 192) = meadow.

Library: `grass` → `ground_grass.png` (4 m), `forest` → `repo:shared/surface_textures/dark_stone_2_1785267141.jpg`
(6 m; a tracked 1024 × 1024 JPEG, the SOF says so), `path_blend` = a blend (no url), `meadow_tex` → a URL the
fixture source answers 404, `unused` → never asked for. `terrain.json` types carry `surface`: forest `forest`,
path `"Path_Blend "` (trimmed + lower-cased → `path_blend`), meadow `meadow_tex`, lake `water`; grass has none.

- **Want set** around the anchor (64, 128), radius 560 m: all six tile keys; distance of the anchor to each
  32 m square: 2,3 and 2,4 → 0 (the anchor is on their corner), 3,3 and 3,4 → 32 (d² 1024), 4,3 → 64 (4096),
  5,3 → 96 (9216); ties in string order → **2,3; 2,4; 3,3; 3,4; 4,3; 5,3**, ONE request (≤ 16). Requests:
  the index (`""`), then that batch.
- **Window**: tiles x 2…5, z 3…4 → span max(4, 2) = 4 → **idSize 128, sdSize 256, origin (64, 96)**; tile 3,5
  (z 160…192) lies inside the square window but was never offered → neutral fill (0, 0) with sd byte 255 =
  (255 − 128)/15.875 = **8 m** → the point (110, 170) is bare ground although the coarse mask says forest.
- **Block distance 2 cm west of x = 100** at (99.98, 100.2): id texel ix = ⌊99.98 − 64⌋ = 35 → sd texels 70, 71,
  centres 99.25 / 99.75 → sd −0.75 / −0.25 → codes 128 + round(−11.906) = 116 / 128 + round(−3.969) = 124 →
  −12/15.875 = −0.755906 / −4/15.875 = −0.251969; fx = (99.98 − 99.25)/0.5 = 1.46 (EXTRAPOLATED past the centre)
  → sd = −0.755906 + 1.46 · 0.503937 = **−0.020157**. Pair (2, 1) (path, forest), path blend 0 → no noise push,
  hard cut at a 5 cm pixel: clamp(−0.020157/0.05 + 0.5) = **0.096850**.
- **Soft edge** at (80.4, 138.6): iz = ⌊138.6 − 96⌋ = 42 → sd texels 84, 85, centres 138.25 / 138.75 → +0.75 / +0.25
  → 0.755906 / 0.251969; fz = 0.7 → **0.403150**; pair (1, 0), forest blend 1.5 → push cap 0.5 (the noise value
  and the smoothstep come from the reference).
- **Far branch** (outside the window x 64…192, z 96…224): (33, 65) → cell (0, 0) → lake 3; (200, 100) → i 21 →
  meadow 4; (40, 150) → (1, 10) → forest 1; (−100, −100) → clamped to (0, 0) → lake 3; (192, 100) → the window's
  far edge is exclusive → i 20 → meadow 4; (63.99, 100) → i 3 → forest 1. Distance there = the band, 8 m.
- **Slices**: 0 grass → `texture:grass`; 1 → `texture:forest`; 2 path → `path_blend` has no image →
  `colour:#a08a60`; 3 lake → its surface `grass` (the bed's) → `texture:grass`; 4 meadow → the image 404s →
  `colour:#7a9a50`. Metres per tile = the library `size_m` of `surfaceOf(bed_kind || kind)` when that image
  loaded, else 3: **(1.5, 4), (1.5, 6), (0, 3), (1.5, 4), (1.5, 3)**, the remaining 59 entries (0, 3).
  2 textures loaded, 1 failed, 2 colour slices; downloads: exactly the three URLs a layer names.
- **Colour-slice bytes** (three's `SRGBToLinear` of the hex, × 255, rounded): #a08a60 → r 160/255 = 0.627451 →
  (0.627451 · 0.947867 + 0.052133)^2.4 = 0.35153 → 89.6 → **90**; g 138 → 0.25415 → **65**; b 96 → 0.11697 →
  **30**; #7a9a50 → **(50, 82, 20)**. The grass slice is the PNG's one colour everywhere: **(60, 140, 50)**.
- **Shader parameters**: `lc_near` (64, 96, 1, 128), `lc_near_sd_geom` (64, 96, 0.5, 256), `lc_sd_code`
  (128, 15.875), `lc_band_m` 8, `lc_far` (32, 64, 8, 0), `lc_far_size` (24, 24), `ng_field` (−256, −256, 256, 0),
  `ng_field_size` (3, 3), `ng_strength` 1 (the field is not flat: 0…16); bound by the terrain node (Task 23):
  `tl_normal_span` = `tl_base_step` = `tile_step_m` 2, `tl_far_geom` (−256, −256, 256, **2** levels),
  `tl_far_levels[0]` (3, 3, 256, 0); the near height window = the loaded tile (0, 0) = 0…256 grown by
  max(16, 2 · 256) = 512 → **−512…768 at 2 m = 641 × 641**, `tl_near_geom` (−512, −512, 2, **6** levels),
  `tl_near_levels[0]` (641, 641, 2, 0), rect (−512, −512, 768, 768).
  **33** uniform declarations: 11 layer cut + 4 natural ground + 14 CDLOD stage (`tl_near`, `tl_far`, both geometries,
  both level arrays, the near rect, the frame, the rings, base step, normal span, the cap texture, its geometry and
  fit) + roughness/metallic + the basement hole's `hole_rect` / `hole_on` (Task 16, off at the build); the water
  variant adds 5 `tw_*` (`tw_wave`, `tw_kind`, `tw_flow`, `tw_look`, `tw_sky`) + 4 lift uniforms (`tl_water`,
  `tl_water_sd`, `tl_water_geom`, `tl_water_levels`) = **42** (each variant + the veil's 7 `fv_*` since Task 26: 40 / 49 / 22; + the hemisphere term `av_hemi` on each
  and the wet one's ripple switch `tw_ripple_on` since Task 26b: **41** / **51** / **23**) — since Task 25 the fragment reads the lift's own sd
  field and lattice (`tl_sd_at`, `tl_water_geom`), the old `tw_sd` / `tw_geom` window is gone; the
  plain terrain is the 14 + its colour = **15**. Godot's dummy renderer runs the shader-language front end, so a
  shader that does not parse reports none.
- **AO** on the overview h = 4·i·j (bilinear, exact everywhere inside): at the anchor (64, 128) the four taps of a
  bilinear field average to the centre → **0**. At (−255, 128): u = (−255 + 256)/256 = 0.00390625, v = 1.5 → own
  4uv = 0.0234375; tap x + 3 → u 0.015625 → 0.09375; tap x − 3 → u < 0 → CLAMPED to the border texel → 0; the two
  z taps average to own → ring mean (0.09375 + 0 + 2 · 0.0234375)/4 = 0.03515625 → t = 0.01171875/2 = 0.005859375
  > 0 → shade −0.12 · t = **−0.000703125**. Outside the raster (−400, 0): **0**.
- **Shading normal** (span s = 2 m, n = normalize(−Δx h, 2s, −Δz h)): at the anchor the fine tile h = x/32 + z/64 →
  Δx = 4/32 = 0.125, Δz = 4/64 = 0.0625 → **normalize(−0.125, 4, −0.0625)**; at (−200, −100) (margin of the near
  window, filled from the overview): h = 4uv, u = 56/256, v = 156/256 → Δx = 16v/256 = 0.0380859375,
  Δz = 16u/256 = 0.013671875 → **normalize(−0.0380859, 4, −0.0136719)**; at (800, 0) (beyond the near rect → the
  overview lattice, clamped to its last column, u = 2): Δx = 0, Δz = 4 · 2 · 4/256 = 0.125 →
  **normalize(0, 4, −0.125)**.
- **Fallbacks**: `/play/terrain-layers` answering 503 → the plain material stays on the mesh and the log says
  `ground surfaces failed, keeping the plain material: HTTP 503 …`; the library answering 503 → still the layer
  material, every slice its catalog colour (grass `#6f9a4a`, forest `#3f6e3a`, path `#a08a60`, lake → bed grass
  `#6f9a4a`, meadow `#7a9a50`), every tile 3 m; `--plain-ground` → no request at all.

## S3c world (`s3c/`, Task S3c)

A second small world, hand-written (no byte of a real world), for the scene shapes the real payloads have and
the S1a fixtures did not: an avatar whose location is OPEN, rooms on two storeys, outdoor rooms, door/window
models, world props, a wet height tile. `heightfield.json`, `terrain*.json` and `surface_textures.json` come
from the main fixtures (fallback directory). Built with `--goto=Glass` → anchor **loc-open (64, 7.34375, 120)**
(overview: fx = 320/256 = 1.25, fz = 376/256 = 1.46875 → north 4·0.75 + 8·0.25 = 5, south 10 →
5·0.53125 + 10·0.46875 = 7.34375).

### View: rings, open location, tiers

Stream points = the avatar Pia Lund's `pos` (64, 120) and the anchor (64, 120); footprint distances (yaw 0):

- loc-open: inside → 0, and pinned (the avatar's) → **near**, OPEN, storey of room `r-ground` = **0**;
- loc-closed (−40, 100), square ±4: local (104, 20) → nearest corner (4, 4) → √(100² + 16²) = 101.27 ≤ 150 → **near**;
- loc-far (600, 128): local (−536, −8) → corner (−4, −4) → √(532² + 4²) = 532.02 ≤ 520 + 40 → **far**;
- loc-gone (2000, 2000) → **gone**: no scene request at all → **4 locations, 1 gone, 3 scenes**.

Static tiers from the start camera = anchor + (0, 24, 40) = (64, 31.34375, 160):
- loc-open building: datum = tile ground (64, 120) = 2·1 + 1.875 = **3.875**; distance √(40² + 27.46875²) =
  48.52 − 10·√½ = 41.45 < 45 → **full**. loc-closed building: datum = overview (−40, 100): fx = 0.84375,
  fz = 1.390625 → north 3.375, south 6.75 → 4.69336; distance √(104² + 60² + 26.65²) = 122.99 − 8·√½ = 117.3
  → **low** (only `full` exists → that URL). Interior/outdoor specs: near → **full** (no area detail), far → **low**.

### Primitives

loc-open (open, storey 0): storey plate L1 → **storey**; room plate of `r-up` (L1) → **storey**; plate of the
always-visible `r-garden` (thickness 0, both sides, texture `grass`) → **drawn**. Walls: contour w1 + room wall w2
on L0 → **drawn, camera-culled**; w3 of `r-up` → **storey**; the `door_prop` leaf + the `window_model` pane →
**panes 2**; the plain glass pane → **drawn** (translucent, opacity 0.3, not culled); the zero-length wall →
**degenerate**. Extras: textured tread + lift glass → **drawn 2**.
loc-closed (closed): plate of outdoor room `o1` → **drawn**; wall of `r-in` + the lift pad → **interior 2**.
loc-far (closed, no model → far shell): 2 opaque walls → **shell copies 2**; the glass wall + the riser →
**interior 2**.

drawn = 6 + 1 + 2 = **9** (plates 2, walls 5, extras 2; shell 2; culled 2); skipped = degenerate 1 + interior 4 +
storey 3 + panes 2 = **10**.

Interior mounted (Task 15 — every location mounts its interior once; Task 16 — every storey of it): loc-open w1,
w2, the plain glass pane + 2 extras + the level-1 storey plate + the `r-up` plate + w3 = 8 (the garden plate hangs
outside; the panes a model fills are not drawn); loc-closed the `r-in` wall + the pad = 2; loc-far (far ring:
primitives are part of the shell mount there too) 3 walls + the riser = 4 → **14**. The counts above (drawn,
storey …) still describe the view at the build's storey 0.

### Models

loc-open: the plan-hull building is KEPT when open (cutouts instead of a fade) → placed ONCE, its 8 surfaces wear
cut materials (Task 17) with the cutout in world xz (61, 117) (67, 117) (67, 123) (61, 123) (pin (64, 120), yaw 0),
no padding, switched OFF at fade 0 and ON after one 1/60 s frame (f = 1 − e^(−1/15) = 0.0645 > 0.03); the pin and
(66.9, 122.9) are discarded, (67.1, 120) kept; chair (`r-ground`) → prop;
lamp (`r-up`, level 1) → mounted in its room group since Task 16 (hidden at storey 0), its URL has no fixture
→ **missing**, still counted **storey**; the `door:` model (`measure: "fit"`) → door; the `window:` spec has no URL but
`placeholder_dims` → **placeholder**; the `room` diorama has neither → **missing**; bench (`r-garden`) → prop.
loc-closed: building; well (no room) → prop; shelf (`r-in`) → mounted in the hidden interior since Task 15 (near
ring, `mountDetail`), its URL has no fixture → **missing**. loc-far: post → prop at **low**.
World props (camera (64, 160), landmark LOD = scatter × 3 = 105 / 135 / 360 m, cold start `low`):
wp1 (80, 150) d = 18.87 → **full**, variant 1 → `…?variant=1&tier=full`; wp2 (64, 600) d = 440 → **culled**;
wp3 (200, 160) d = 136 > 135 → **low**.
→ placed building 2, prop 4, door 1, world 2; placeholders 1, missing 3 (diorama, shelf, lamp), interior 0, storey 1,
culled 1; tiers placed: full 6 (open building, chair, door, bench, well, wp1), low 3 (closed building, post, wp3);
building GLBs 2 × (2220 / 3330). The lamp's and the shelf's URLs are requested at the mount.

Heights (§ A16.9 lift = ground(anchor) − datum, level 0, non-building):
- chair anchor (2, −1) → world (66, 119): tile h = 2x/64 + z/64 → 2.0625 + 1.859375 = 3.921875 → lift
  **0.046875** = its bottom in the location frame (bottom_y 0);
- door anchor (−5, −1.5) → (59, 118.5): 1.84375 + 1.8515625 = 3.6953125 → bottom **−0.1796875**, height
  **2.1** (`fit` scales y to `size_m[1]`);
- placeholder anchor (−5, −3.5) → (59, 116.5): 3.6640625 → y = 0.9 − 0.2109375 = **0.6890625**, yaw 90°;
- wp1 bottom = tile ground (80, 150) = 2.5 + 2.34375 = 4.84375 + 0.5 − 0.25 = **5.09375**.

### Parser fields (Task 15)

`scene_loc-open.json` carries, by hand, one entry of every § B1 block no native code draws yet, so
`tests/ScenePayloadParseTests.cs` can read each field back: a top-level `boundary`; `r-ground` an opening (edge 3,
at 0.65, 1 × 2.1 m door to `r-garden`, prop `door:s3c0001`, mirrored) and an ambience (daylight 0.6, tint
`#ffd9a0`); `r-garden` an overlay (centre (0, 3), rect x −5 z 1 w 10 d 4, y 0.02) and an ambience with a null
tint; the floor-plan entry `floor_kind` "planks" and a `map_water` (area-pond, lake); one flight of stairs, one
prop marker (m-chair), one doorway, two problems (one `scope: "editor"`), one corridor, one boundary opening; on
models: the door's `door` block (opening 0, left, swing −1, leaf box), the diorama's `clip_outline` and
`walk_y_world` 0.05, and on the storey-hidden lamp `walkable`, `width_estimated`, `cut_plane`, `slots`, `light`,
a 3 × 2 `surface`, a `water` region and a top-level `leaf_bbox`. None of them changes a count above: the floor plan only feeds `hasInterior` of a location that has an
interior anyway (the marker, the flight, the corridor and the problems feed the places data since Task 19, see
"Places"), the lamp has no mesh fixture
(missing since Task 16 mounts storey 1), the diorama has no mesh, the door block and the rest are read by no native code yet.

### Places (Task 19)

`PlaceInventory.Compose` on loc-open (pin (64, 120), yaw 0 → tileToWorld(lx, lz, ly) = (64 + lx, 3.875 + ly, 120 + lz)):
- **m-chair** (prop marker, `r-ground`, storey 0): lift point = its anchor (2, −1) → (66, 119), lift = 3.921875 − 3.875 =
  **0.046875**; slot (2, −1) at y_world 0.45 − root_offset 0.42 + lift → **(66, 3.951875, 119)**. view=3d has no room names,
  so the only key is `r-ground`.
- **flight 0**: foot (2, 0.01, −0.9) → **(66, 3.885, 119.1)**, head (2, 3.03, −3.1) → **(66, 6.905, 116.9)**, at (2, −1.5) →
  (66, 118.5), dir = normalize(head − at) = **(0, −1)**.
- **vertical targets**: the lift glass is an `elevator_*` box → (elevator, −1); the tread names stair 0 = flight 0 →
  (stairs, 0). No `elevator_pad` → **no stop**.
- **corridor** `__floor__1`: the storey-1 plate without a room id has top 3.0 → stand (0, −2.5) at 3.0 + 0.01 →
  **(64, 6.885, 117.5)**.
- loc-closed's pad (0, 0.05, −2), size y 0.1 → stop on storey 0 at **(−40, 4.693359375 + 0.1, 98)**; target (elevator, −1).
- **problems**: of the two, the `scope: "editor"` one is skipped → **one toast** "2 rooms cannot be reached", key
  `loc-open|unreachable_rooms|`; asked again → none.
- **re-datum**: a flat tile (0, 0) at 10 m moves loc-open's datum 3.875 → 10 (+6.125). Foot/head/stand ride the step →
  10.01 / 13.03 / 13.01; the chair seat rides to 10.076875, then its lift 0.046875 → 0 takes 0.046875 off → **10.03**
  (= 10 + 0.45 − 0.42), one location with moved seats; loc-closed (overview) keeps its stop.

### Verify (§ B5a, Task 15)

`Check/VerifyCheck.cs` builds both worlds and reads each location's report. A plate checks `top_y` (+ `bottom_y`
for a body), a wall `base_y`, `top_y`, `centre.x`, `centre.z`; a placement `bottom_y` (+ its storey-0 lift),
`anchor.x/z` and — where every angle keeps the box axis-parallel — `max_m` (or `size_m.w/h` for `fit`); a spec
that placed nothing one `geladen` row. Measured: every MOUNTED plate/wall of every storey (Task 16; a pane a model
fills from its geometry), not degenerate pieces. The GLB boxes come from the glTF accessors: `building_*.glb`
18.845 × 9.14 × 14.4 (x, y, z); every model's scale is chosen so its own measure equals its `max_m` / `size_m`.

- **loc-house**: wall 4 + the level-1 plate 2 (Task 16) + building 4 (fix 90 and yaw 0 are axis-parallel: bottom,
  anchor, `max_m` 12) + the crate `geladen` 1 → **11 checked, 1 row**, models 1/2.
- **loc-yard** (yaw 30°: the box centres turn back exactly, no extent is read): the level-1 plate via its shell
  copy 2 + 7 walls × 4 = **30, 0 rows**, models 0/0.
- **loc-open**: garden plate (bare) 1 + the level-1 storey plate 2 + the `r-up` plate 2 + walls w1, w2, w3, the
  glass pane and the two panes a model fills 6 × 4 = 24; building 4, chair 4, door 5 (fit at yaw 90: size 1 × 2.1 ×
  14.4/18.845 turned → max(x, z) = 1, y = 2.1), window placeholder 4 (max of 1 × 1.2 × 0.1 = 1.2), bench 4, the
  diorama and the level-1 lamp `geladen` 1 each → **52, 2 rows**, models 5/7.
- **loc-closed**: plate 2 + wall 4 + building 4 + well 4 + shelf `geladen` 1 → **15, 1 row**, models 2/3.
- **loc-far**: 3 walls 12 + post 4 → **16, 0 rows**, models 1/1.

Cross-checks: V1 the house's merged interior wall mesh measured on its own (4 numbers, clean) and against a spec
5 cm higher (base_y/top_y, delta −0.05 each); V2 loc-open's chair against `bottom_y` + 0.1 (one row, −0.1).

### Water (tile 0, 0)

`h(i, j) = 2i + j` on the 5 × 5 lattice (step 64). Five lattice points carry a level of 6 m;
`liftedHeight = h + (w − h)·smoothstep(0, 0.5, sd)` where w > h:

| (i, j) | h | sd | gate | lifted | lift (`v_wet`) |
|---|---|---|---|---|---|
| (0, 0) | 0 | 1.0 | 1 | **6** | **6** |
| (1, 0) | 2 | 0.25 | 0.5 | **4** | **2** |
| (0, 1) | 1 | 1.0 | 1 | **6** | **5** |
| (1, 1) | 3 | −0.5 | 0 | **3** | **0** |
| (0, 2) | 2 | 0.125 | 0.15625 | **2.625** | **0.625** |
| (2, 0) | 4 | dry | 0 | **4** | **0** |

→ **1 wet tile, 5 wet texels**; the fragment's fields ride on the NEAR lattice at 2 m with the lift's (Task 25): sd at
world (64, 0) = the tile's (1, 0) = **0.25**, at (32, 0) the mix (1 + 0.25)/2 = **0.625**, at the dry (128, 128)
**−10 000**; one look row and no flow → every row 0, every flow (0, 0);
the layer table's only water layer `lake` → **1 look row**, its surface `water` has no library entry and no
painted area carries a profile → the default look, opaque depth ¾ · 2 = **1.5 m**, water areas **0**. With
`--no-water`: no lift, no wet program, no variant, `water[off: --no-water]`. The lift is drawn by the wet program's
vertex stage (Task 23); the table's points inside the s3c frame (z ≥ 36) are checked through the shader twin in
"CDLOD terrain" T5.

### Shaders

Every spatial shader goes through the headless front end once and logs one line; the check requires
`ground`, `ground-water`, `terrain-plain` (Task 23), `recipe[opaque]`, `recipe[translucent]` and `recipe[opaque,both-sides]` to be
`compiled (N uniforms)` with N = the shader's own uniform count, and the plan hull's cut shader
`cut[std+corridor+cutouts]` with **19** (Task 53: +1 material `occ_gate`; four corridor globals do not count): the generator's 14 uniforms of a glTF material without emission/normal/AO/alpha
(albedo, texture_albedo, albedo_texture_size, point_size, roughness, texture_metallic, metallic_texture_channel,
texture_roughness, specular, metallic, uv1_scale, uv1_offset, uv2_scale, uv2_offset) + cut_pts, cut_off, cut_len,
cut_on.

## Storeys world (`storeys/`, Task 16)

A third small world, hand-written, for the storey switch at runtime (`Check/StoreysCheck.cs`, `--check storeys`):
a tower with a cellar, a ground floor, an upper floor and an always-visible terrace on it, and a pit whose ground
model covers a basement. Heightfield, tiles, terrain layers and surface textures come from `fixtures/` (fallback).
Built with `--goto=Tower`; the avatar Tess Vale stands in `r-hall` of loc-tower → **loc-tower near, OPEN, storey 0**
(the browser's buildTile starts every tile at 0; the avatar's storey is followed only when embodied); loc-pit at
(−40, 100), the s3c loc-closed position → **near** (101.27 m), closed. Datums: tower = tile ground (64, 120) =
2·1 + 1.875 = **3.875**; pit = overview (−40, 100) = **4.693359375** (see "S3c world").

**Tower** (`scene_loc-tower.json`, yaw 90°, boundary ±6 × ±4, storey_m 3, levels −1 / 0 / 1 at floor_y −3 / 0 / 3).
Rooms: `r-cellar` (−1), `r-hall` (0), `r-study` (1) inside; `r-terrace` (1, always visible) off the tile.

| piece | unit | storey −1 | storey 0 | storey 1 |
|---|---|---|---|---|
| P1 slab −1 (ground) | interior, slab −1 | shown | – | – |
| P2 `r-cellar` plate (ground, ghost 1 → no twin) | room `r-cellar` | shown | – | – |
| P3 slab 1 (upper) | interior, slab 1 | – | – | shown |
| P4 `r-study` plate (upper, ghost 0.4) | room `r-study` | – | – | shown, **solid** |
| P5 `r-terrace` plate (upper, ghost 0.4, bare) | room `r-terrace` (outdoor) | shown, ghost | shown, **ghost** | shown, **solid** |
| W1 cellar wall | room `r-cellar`, wall −1 | shown | – | – |
| W2 hall wall | room `r-hall`, wall 0 | – | shown | – |
| W3 contour wall (no room, t 0.25) | interior, wall 0 | – | shown | – |
| W4 study wall (upper) | room `r-study`, wall 1 | – | – | shown |
| W5 glass pane (no room) | interior, other | shown | shown | shown |
| E1 stair tread, E2 lift shaft | interior, other | shown | shown | shown |

Rule per row: a room group shows when outdoor or on the storey (`roomVisible`); a slab on its storey; an outline
wall on its storey (fade > 0.03); a room plate solid on the displayed storey, its composed ghost elsewhere
(`storeyPieceOpacity` — so the terrace floor is 40 % at storeys 0 and −1 and solid at 1, both directions). The desk
(`r-study`, level 1) and the barrel (`r-cellar`, −1) are placeholders in their room groups → shown only at 1 / −1.

- **Interior mounted**: P1–P4 + W1–W5 + E1, E2 = **11** (P5 hangs off the tile); pit P1 + W1 = 2 → **13**.
- **Stats at the build (open, storey 0)**: drawn = P5 (outdoor) + W2, W3, W5 + E1, E2 = **6** (plates 1, walls 3,
  extras 2, culled walls 2 = W2, W3); storey = P1–P4 + W1, W4 = **6**; the pit (closed, its ground model stands)
  → interior **2**; models storey = desk + barrel = **2**; placeholders desk, barrel, the pit's model = **3**.
- **Verify (every storey)**: tower plates P1–P4 2 each + P5 1 = 9, walls 5 × 4 = 20, desk and barrel 4 each (yaw 0:
  bottom, anchor x/z, `max_m` = the largest placeholder side, 1.2 / 0.9) → **37, 0 rows, models 2/2**; pit slab 2 +
  wall 4 + its building placeholder 4 (8 × 0.5 × 8, `xz` 8) → **10, 0 rows, 1/1**.
- **Level switch**: 3 declared storeys → buttons **−1. EG 1.** (ascending; `EG` for 0); the first lift box E2 (the
  tread E1 comes first but never anchors) → (4, −1.5). Tile-local (4, floor_y(lv) + 2, −1.5), turned by 90°
  (x = 64 + lz, z = 120 − lx) → world **(62.5, 3.875 + 2 + floor_y, 116)**: y 5.875 / 8.875 / 2.875 at 0 / 1 / −1.
  The active button follows the filter. The pit (levels −1, 0) has buttons **−1. EG**.
- **Room labels** (names from `locations.json`; `__floor__1` has an empty name → none): hulls = `floor_plan` for
  `r-hall` (x −6…0 → centre (−3, 0)), the room outline for the other storeys (`r-cellar` (0, 0), `r-study` (−3, 0),
  `r-terrace` (3, 0)); y = floor_y + min(1.5, 0.8·3) = floor_y + 1.5; turned → Hall **(64, 5.375, 123)**, Study
  **(64, 8.375, 123)**, Cellar **(64, 2.375, 120)**, Terrace **(64, 8.375, 117)**. Drawn at fade > 0.5 where the room
  group shows: storey 0 → Hall, Terrace; 1 → Study, Terrace; −1 → Cellar, Terrace. The pit has a display-ground
  model → an area location → no labels.
- **Door marks** (a building in the near ring; one group per DECLARED storey): D1 (−1, width 1, depth max(0.3,
  W1 0.2) = 0.3, at (0, −3 + 0.02, −4)), D2 (0, width 1.2, depth max(0.36, W2 0.2 — the first non-pane wall of
  storey 0) = 0.36, at (−3, 0.02, 4)), D3 width 0 → none, D4 (1, width 0.9, depth max(0.27, W4 0.2) = 0.27, at
  (−3, 3.22, −4)), D5 storey 2 is not declared → none → **3 marks on 3 storeys**, yaw atan2(−0, 1) = 0 (tile frame).
  Shown at fade > 0.5, only the filter's storey.
- **Locks**: `lockedRooms {r-terrace}` answered for loc-tower, avatar in `r-hall` → D4 (`r-study`, `r-terrace`)
  red, D1/D2 gold; avatar on the terrace → its own room is left out → all gold; the same map answered for loc-pit →
  nothing painted in the tower. `lockedLocations {loc-tower}` → its boundary mark shows.
- **Boundary mark**: opening at (6, 0), width 2, inward (−1, 0) → world (64, 114), inward (0, 1) → yaw 0, scale
  (2, 1, max(0.6, 0.3) = 0.6), y = ground(64, 114) + 0.05 = 2 + 1.78125 + 0.05 = **3.83125**.
- **Basement hole**: storey −1 of the tower, camera (100, 30, 147): bounds of the turned boundary x 60…68,
  z 114…126; camera − centre = (36, 27), length 45 → u = (0.8, 0.6) → maxX + 12·0.8, maxZ + 12·0.6 →
  **[60, 114, 77.6, 133.2]**; off at storeys 0 and 1 and once the tower closes. The pit at −1 (camera (−10, 30, 140):
  u = (0.6, 0.8), width 8) → **[−44, 96, −31.2, 110.4]**, its ground model hidden; back at storey 0, or at fade
  exactly 0.03 (the gate is > 0.03).
- **Switch input** (1600 × 900, camera on the anchor at 20 m → the box centred at (800, 450) ± 1 px): a left click
  on `1.` → storey 1, the camera's click counter stays 0; a right-drag starting on `G` turns nothing; a click at
  (200, 800) → the camera's click (1).

## Placement world (`placement/`, Task 29)

`Check/PlacementCheck.cs`, `--check placement`. Ground from `fixtures/` (tile (0, 0): **g(x, z) = x/32 + z/64**). Built
with `--goto=Inn`; the avatar Tess Vale is in the inn → **loc-inn near, OPEN, storey 0**; loc-shed at (100, 160) →
**near**, closed. The check snaps the inn's fade to 1, the shed's to 0.

**Inn** (`scene_loc-inn.json`): pin (64, 128), yaw 90° → tileToWorld(lx, lz) = (64 + lz, ·, 128 − lx), worldToTile(x, z) =
(128 − z, x − 64); datum = g(64, 128) = 2 + 2 = **4**; boundary ±6 × ±4 → width 12, huddle z = 4.32. Rooms: `r-hall`
(storey 0, x −6…0), `r-bed` (0, x 0…6), `r-loft` (1, all; its plate top 3.02), storey-1 corridor `__floor__1` (anchor
(3, 3), on the storey's own plate, top 3.0). No building model → `modelWalkY` none → plate ceiling 1.2 → the storey-1
plates are out of reach of the ground ladder.

Stands (`DeriveStands`, every derivation through `roomSpotsOf`):
- hall: centroid (−3, 0) → world (64, 131), floor = terrain g(64, 131) = 2 + 2.046875 = 4.046875 → centre
  **(64, 4.056875, 131)**; bedroom: centroid (3, 0) → (64, 125), g = 3.953125 → **(64, 3.963125, 125)**; loft: declared
  3.02 (its plate) → 4 + 3.02 = 7.02 at its centroid (0, 0) → **(64, 7.03, 128)**; corridor: 4 + 3.0 + 0.01 at
  tileToWorld(3, 3) → **(67, 7.01, 125)**.
- props are placeholders (bottom centre at the anchor, w along tile x, d along tile z, lift = g(anchor) − 4; tile x →
  world −z, tile z → world +x): stool (−4, 2) → world (66, 132), lift 0.125, top 4.575, over the hall floor
  4.575 − 4.046875 = 0.528 → **sit** (0.4 × 0.4) at **(66, 4.585, 132)**; table (−2, −2) → (62, 130), lift −0.03125,
  top 4.86875, over 0.82 → nothing; cot (3, 3) → (67, 125), lift 0.046875, top 4.546875, over the bedroom floor 0.59,
  footprint 2.0 × 0.9 → **lie** at **(67, 4.556875, 125)**.
- bench1 (ROOM marker of the hall, slots (−3, ∓1), y_world 0.45, root_offset 0.4, facing 90, tilt 5): re-derived height
  = base floor at the mean slot (−3, 0) → g(64, 131) 4.046875 − 0.4 + 0.45 = **4.096875**; bed1 (PROP marker, slot (3, 0),
  y_world 0.55, facing 180): composed 4 + 0.55 + lift at its anchor (g(64, 125) − 4 = −0.046875) = **4.503125**.

After the pool, ONE frame of 0.1 s (Task 30): the facing is eased ×10/s → min(1, 0.1·10) = the whole turn; every
figure was snapped onto its point, so nobody steps and no height moves.

P1 — storey 0, open (rows sorted Ada, Bea, Cy, Dov, Eli, Fay, Gus, Ivo, Tess = i 0…8 at the inn):

| figure | room / row | branch | world point | facing / lean | shown |
|---|---|---|---|---|---|
| Ada Ash | hall, place bench1 slot 1, sit | seat | slot (−3, 1) → **(65, 4.096875, 131)** | 90° → tile (1, 0) → world (0, −1): yaw **π**; lean **5°**, 0 | yes |
| Bea Birch | bedroom, place bed1, lie | seat | **(64, 4.503125, 125)** | 180° → tile (0, −1) → world (−1, 0): yaw **−π/2** | yes |
| Cy Cole | bedroom, lie-down (family lie) | pool | lie[1 mod 1] = the cot **(67, 4.556875, 125)** | — | yes |
| Ivo Isle | hall, sit | pool | sit[2 mod 1] = the stool **(66, 4.585, 132)** (hall mates Ada 0, Dov 1, Ivo 2, Tess 3) | — | yes |
| Dov Dunn | hall, pos (61, 131) | pos | local (−3, −3); g(61, 131) = 1.90625 + 2.046875 + 0.01 → **(61, 3.963125, 131)** | — | yes |
| Tess Vale | hall, pos (63, 129) | pos | g(63, 129) = 1.96875 + 2.015625 + 0.01 → **(63, 3.994375, 129)** | — | yes |
| Eli Elm | loft, no pos | centre | **(64, 7.03, 128)** | — | **hidden** (storey 1) |
| Fay Fern | `__floor__1` | corridor | **(67, 7.01, 125)** | — | **hidden** (storey 1) |
| Gus Gale | ground, target loc-shed | tile (huddle) | i 6: x = (6 − 4)·2.3 = 4.6 → **(68.32, ·, 123.4)**, y = standY(4, g = 2.135 + 1.928125) = **4.063125** | towards the shed pin: (31.68, 0, 36.6) → yaw atan2(31.68, 36.6) | yes |

Shed (`scene_loc-shed.json`, pin (100, 160), yaw 0, datum g = 3.125 + 2.5 = **5.625**, width 6 → z 2.16, closed): Hal
(room `s-room`, which has a centre) and Ivy (ground) sorted i 0, 1 → x ∓1.15 → Hal **(98.85, 5.625, 162.16)** — the TILE
ladder: the datum 5.625 beats the world's g = 3.0890625 + 2.53375 = 5.6228125 (drift D6: the world alone would sink him
2.2 mm) — **hidden** (closed interior); Ivy **(101.15, 5.6946875, 162.16)** (the world 3.1609375 + 2.53375 is higher),
visible. Kai Kerr in the wilderness (20, 40): **free**, g = 0.625 + 0.625 = **1.25**. Counts: 12 figures, **hidden 3**
(Eli, Fay, Hal), **seated 4** (seat + pool), offmap 0.

P2 — storey 1: Eli, Fay and Gus visible (Gus is in no room); Ada, Bea, Cy, Dov, Ivo, Tess hidden. Back to storey 0:
Eli hidden again, Ada visible.

P3 — the inn closed (fade 0): every room figure is huddled AND hidden, a snap (a view change): Ada i 0, x = −9.2 →
**(68.32, 4.27875, 137.2)** (g = 2.135 + 2.14375 above the datum); Tess i 8, x = 9.2 → (68.32, ·, 118.8), g = 3.99125 <
datum → **4.0** (D6 again); no lean any more. Gus stays where he was (stay). Visible at the inn: Gus only. Opened again:
Ada snaps back onto the bench, Cy onto the cot.

P4 — the fallback pool: `model3d.json` answers null for everyone → the manifest (`repo:static/fallback-models/…`):
Soldier, Xbot, Robot (T3mia is assign-only and assigned to nobody); the library (this directory's clip list, 5
importable clips) fits Soldier and Xbot (mixamo bones), not the Robot (its own `Foot.L` … skeleton) → the random pool is
[Soldier, Xbot]; `seededRandom('model:' + name)` (scatter.ts, FNV-1a + the murmur finaliser), first draw ·2: Ada Ash
0.4481 → **Soldier**, Bea Birch 0.6390 → **Xbot**, Fay Fern 0.5009 → **Xbot**, Kai Kerr 0.6467 → **Xbot**, Tess Vale
0.1066 → **Soldier** (computed with the browser's function in node, 2026-10-26). Height = manifest default **1.7**; the
Soldier's own takes `Idle`, `Run`, `TPose`, `Walk` come first as `idle`, `run`, `tpose`, `walk`, the library adds
`stand-relaxed` and the rest; the tag anchors on 1.7.

F — foreign avatars (plan E4 Task 6; `remote_poll1.json` … `remote_poll5.json`, each Tess Vale's row plus two other
rows with `pos_report` = `{n, at_s, reason}`; frames of 1/60 s). Rule (`RemoteWalk`, contract § A1.4): v = the
displacement between two reports over 0 < Δt ≤ 30 s (none for `stop`), glide at clamp(|v|, 1.5, 3.5) m/s, set within
0.05 m, then extrapolate v for at most 2.0 s; a report farther than max(5, 4.5·Δt) from the shown point is set at once
(walk 1.5, run 3.5 and 3 × 1.5 = 4.5 since 2026-12-17; 1.4 / 2.52 / 4.2 from 2026-12-10, 6.12 and 10.2 at 3.4 m/s before),
v = 0. Rex Roe walks z = 0, Sam Sloe z = 4 (out of each other's way), both in the wilderness (g(x, z) = x/32 + z/64).
- **F1** poll 1 Rex (10, 0) {n 1, 10, tick} (fresh: snapped there, no predecessor → v = 0); poll 2 right after it (no
  frame between) (12, 0) {n 2, 12, tick} → v = (12 − 10)/(12 − 10) = 1 m/s, gap 2 < max(5, 9) → glide at
  clamp(1, 1.5, 3.5) = **1.5 m/s**: 1.0 s later x = 10 + 1.5 = **11.5** (±0.05). The 1 Hz placement pass then hands
  the same pair (2, 12) → unchanged. Arrival at 12 within 0.05 after (2 − 0.05)/1.5 = 1.30 s (78 frames of 0.025), then
  +1 m/s for 2.0 s → **14.0** at about 3.3 s; 5.0 s after poll 2 Rex stands at **(14, g = 14/32 = 0.4375, 0)** (polls 3–5
  repeat his pair). Largest frame step 1.5/60 = 0.025 m → **no frame jump over 0.2 m**.
- **F2** Sam the same up to poll 2; poll 3 two seconds after poll 2: (14, 4) {n 3, 14, stop}. Sam is then at
  12 + 0.7 = 12.7 (arrived after 1.30 s, extrapolated 0.7 s); a stop has v = 0 → glide 1.3 m at 1.5 m/s = 0.87 s, then
  stand: at 5.0 s **x = 14.0, standing**, and no frame ever past 14.0 — no extrapolation after a stop.
- **F3** poll 4: (44, 4) {n 4, 16, tick} after {n 3, 14}: Δt = 2 → limit max(5, 4.5·2) = 9 < 30 = |44 − 14| → set:
  after ONE frame Sam is at **x = 44.0**, v = 0, so one second later still 44.0.
- **F4** poll 5: Sam with `place` bench1 slot 0 in the hall (and a `pos_report`): a place is the room placement, no
  `RemoteWalk` (`Remote` null): the seat branch at slot (−3, −1) → tileToWorld = (64 − 1, ·, 128 + 3) = **(63, 4.096875,
  131)** (the bench's re-derived height, the same for both slots, see P1). Rex keeps his walk.

## Fidelity world (`fidelity/`, Task 17)

A fourth small world, hand-written, for model fidelity (`Check/FidelityCheck.cs`, `--check fidelity`). The ground
files come from this directory (heightfield, tile (0,0) with h[j][i] = 2i + j at 64 m steps, i.e. ground(x, z) =
2x/64 + z/64 on the tile). The three GLBs are written by `fidelity/make_glbs.py` (stdlib, see its docstring):
`hull_full.glb` / `hull_low.glb` (a closed 10 × 2 × 10 m box, no metallicFactor, node extras
`interior_cutout_padding_m: 0.25`) and `box.glb` (1 m cube, metallicFactor 1 with a metallicRoughnessTexture).

| location | pin, yaw | datum | scene |
|---|---|---|---|
| loc-hull "Hull" | (64, 120), 0° | tile 2 + 1.875 = **3.875** | plan-hull building (full/low) with the cutout (−3,−3)…(3,3); room diorama `r-hall` (box, max_m 4) with clip (−5,−5)…(5,0) |
| loc-prop "Workshop" | (−40, 100), 90° | overview **4.693359375** | prop `table` (box, anchor (1, 2)) with cut_plane n (1,0,0) c −0.5; placeholder `crate` (no URL, 1 m dims) with cut_plane n (0,0,1) c 0 |
| loc-area "Quarry" | (20, 140), 0° | 40/64 + 140/64 = **2.8125** | `area_detail`, display `shell_area` building (hull_full) with the cutout (−2,−2)…(2,2); outdoor prop `stone` (box, anchor (3, 0)) |

`scene_loc-hull.v2.json` is the same hull scene with signature `hull-2` and the diorama's anchor at (0, −1).

- **F1** hull_full's material had no metallicFactor (glTF 1.0, untextured) → **0**; box keeps **1** (textured) →
  1 neutralised at the boot, **2** once hull_low is loaded by the first swap.
- **F2** cut shaders: `cut[std+corridor+cutouts+pad]` **19** (14 + 4 + Task 53 corridor gate, padding is a define), `cut[std+clip]` **15**,
  `cut[std+plane]` **15**, the placeholder `cut[shaderN+plane]` **N + 1** with N = the recipe placeholder shader's
  count. 5 cut placements (hull, diorama, table, crate, area), one surface each, the stone none.
- **F3** hull: scale 10 / 10 = 1 → padding 0.25 (square 0.0625); world cutout x 61…67, z 117…123: (64, 120) inside,
  (67.2, 120) and (60.8, 120) 0.2 m outside → discarded by the padding, (67.3, 120) and (64, 123.3) 0.3 m outside →
  kept; switched off nothing goes. Clip world (59, 115) (69, 115) (69, 120) (59, 120): (64, 118) kept, (64, 121)
  dropped. Table at yaw 90° (local x → world −z, local z → world +x): plane point (0.5, 0, 0) → world z 99.5,
  n (0, 0, −1), c **99.5** (z 99 kept, z 100 dropped); crate n (1, 0, 0), c = −(1 · −40) = **40** (x −39 kept, x −41
  dropped).
- **F4** both opened, one frame: the hull's cutouts on; the shell area's stay shut and its model is a roof part.
- **F5** boot camera = anchor (64, overview 7.34375, 120) + (0, 24, 40): |(0, 27.46875, 40)| = 48.5235, − 12·√½ =
  40.04 < 45 → **full**. Cameras straight behind the pin at d + 12·√½: 70 → **low** (swap), 44 → **full** (swap),
  50 → stays full (no swap), 61 → **low** (swap); each swap replaces the node in the group, the old one leaves the
  tree, the cut handle is new and on (the hull is open).
- **F6** a flat tile (0,0) at 10 m: hull 3.875 → **10**, area 2.8125 → **10** (2 datums), prop unchanged (overview);
  the stone's lift ground(23, 140) − 2.8125 = 2.90625 − 2.8125 = 0.09375 → **0** (moves by −0.09375, 1 re-lifted);
  the diorama's anchor is the pin (lift 0 before and after).
- **F7** a sweep with unchanged signatures remounts nothing (3 scene requests); with `scene_loc-hull.v2.json` only
  loc-hull is remounted: new slot, signature `hull-2`, still open, its group at today's datum 10, the diorama
  centred at z −1, the old group freed.

## Props world (`props/`, Task 18)

A fifth small world, hand-written, for texture slots, mirrors, prop lights, doors and ambience (`Check/PropsCheck.cs`,
`--check props`). Ground files from this directory (ground(x, z) = 2x/64 + z/64 on tile (0,0)). GLBs and the picture are
written by `props/make_glbs.py` (stdlib, see its docstring): `frame.glb` (wood / slot_picture_1 / slot_glass_1 quads,
extent 1), `mirror.glb` (wood quad + the pane of smoke_mirror_plane [1], extent 1.2), `door.glb` (nodes `frame` and
`leaf`, the leaf box (0.05, 0, 0)…(0.85, 2, 0)), `poster.png` (2 × 2). The world map carries `game_time.hour_fraction` 22.

**loc-room "Lamp House"**, pin (64, 120), yaw 0, datum tile 2 + 1.875 = **3.875**; levels −1 (floor −3) and 0. Rooms:
`r-parlour` (±5, ambience daylight 0.4, tint #ffcf9a; floor_plan ±5), `r-closet` (2…4, no ambience; floor_plan),
`r-cellar` level −1 (outline (−5…−3)², ambience 0.2 / #8899ff), `r-hall` (the corridor block, ambience 0.8, no tint;
`corridors[]` outline ±6). A storey-0 non-building placement at local (x, z) is lifted by ground − datum =
(2x + z)/64.

- **P1** `frame` (anchor (−3, −4), bottom 1, a keep-all cut_plane n (0,1,0) c 10 so every surface is cut): the picture
  surface's cut clone takes `texture_albedo` = the 2 × 2 poster, `albedo_texture_size` (2, 2), albedo white; the glass
  surface's cut clone comes from the glass preset (albedo alpha **0.3**, roughness **0.06**, metallic **0**, blend_mix,
  cull_disabled); the wood's clone has no texture and alpha 1; the template keeps no texture and an opaque glass
  material; `frame-2` (same GLB, no slots, no cut) has no override at all.
- **P2** mirrors `mirror-a/b/c` at anchors (0, 4), (−2, 4), (2, 4), max_m 1.2 = extent → scale 1; fix −centre
  (0.1, 0.3, 0.15) and outer y = 0.6 + lift seat the pane centre (0.1, 0.3, 0.2) at tile (x, 0.6 + lift, 4.05): A lift
  4/64 → world (64, **4.5375**, 124.05), B lift 0 → (62, 4.475, 124.05). The measured plane is the pane's own surface:
  (0.1, 0.3, 0.2), |n_z| = 1. Closed: the interior is hidden → **0** passes; opened and faded in, a camera at
  (64, 4.5375, 128.05) looking −z sees all three: budget 2 over the panes in list order P0, P1, P2 → frames
  **{P0,P1} {P0,P2} {P1,P2}**. Reflection of A: d = 4, eye′ (64, 4.5375, **120.05**), back (0,0,−1), right (−1,0,0),
  window x_c ∈ [−.25, .25], y_c ∈ [−.5, .5] → size **1**, offset (0, 0), near **4**. B: x_c = −(x − 64) ∈ [1.75, 2.25],
  y_c = y − 4.5375 ∈ [−0.5625, 0.4375] → offset (**2**, **−0.0625**), size 1, near 4. Godot's own
  `UnprojectPosition` of B's camera (512 px): the pane centre → (256, 256), the corner (61.75, 4.975, 124.05) → u =
  (2.25 − 1.5)/1 = 0.75, v = (0.4375 − 0.4375)/1 = 0 → **(384, 0)**, and the lookup rows give the same (0.5, 0.5) /
  (0.75, 0). A camera at z 160 (36 m) refreshes nothing (all panes have rendered).
- **P3** lamps 1…8 at local (x, 0), x = 1, −2, 3, −4, 5, −6, 7, −8 (range 4 → cutoff 34; lamp 2 `night` with glow 0.1,
  lamp 3 in the cellar at level −1 / bottom −3, lamp 4 candle with glow 0.12, lamp 5 fire), height 2: world
  (64 + x, 3.875 + x/32 + 2, 120) — lamp 1 (65, **5.90625**, 120); lamp 3 has no lift (level −1): (67, **2.875**, 120).
  The lantern row at (−40, 100) is 107 m from the focus (64, 5.875, 120). Night 1, storey 0 (cellar hidden): by
  distance **1, 2, 4, 5, 6, 7** — the first tick fades in from gain 0, so all six lamps are at energy 0 and **hidden**
  (Task 26b: Godot clusters a visible omni light whatever its energy). Second tick: gain 0.5 → every lit lamp shown, a dark
  one stays hidden; lamp 1's energy 2 · 0.5 / π = **0.3183099** (Task 21: Godot energy = three intensity / π);
  candle within ±8 %; fire colour between #ffb35c and #ff6a20. Day (night 0): lamp 2 drops, survivors keep their
  slots, lamp 8 fills slot 1 → **1, 8, 4, 5, 6, 7**; lamp 2's halo hides. Cellar storey (night 1): only the cellar room
  is shown → **3**; the parlour's halos hide.
  What draws them: one MultiMesh per 16 m cube. Lamp 2's halo (x 62) and lamp 4's two (x 59.75, 60.25; y ≈ 5.8, z 120)
  are all in cube (3, 0, 7) → one batch of **3** instances at night, **2** by day, **0** in the cellar view; an instance is
  the halo's edge (2 · glow_m) as scale, its place, its linear colour and opacity. Lamp 4 moved to x 76 → cube (4, 0, 7).
- **P4** `door:0` (fit, opening 0 → doorway at (0, −5), level 0, rooms [r-parlour], swing +1): pivot at
  LeafPivot((0.05,0,0)…(0.85,2,0), fix 0) = (min x, min y, centre z) = **(0.05, 0, 0)**, axis +y; the leaf's own position
  (−0.05, 0, 0) so leaf + pivot = its original (0, 0, 0). Overview: angle **0**. An avatar 1 m away for one 60-fps
  frame → **0.05** rad; the next overview frame eases it back to 0 (|0.05| ≤ one step).
- **P5** the open location, focus at local (0, 0) → parlour (area 100; the cellar rect (−4, −4) is elsewhere);
  (3, 3) → the closet (area 4) → no ambience; (5.5, 5.5) → no rect → the corridor r-hall → 0.8; (−4, −4) → the cellar
  rect (area 4 < 100, any storey) → 0.2; a closed / unknown location → none. Stage at noon (sun 2.25, fill 0.55, hemi
  1.55), from neutral towards the parlour for dt 0.5: k = 1 − 1/e, daylight 1 − 0.6k = **0.6207276647** → sun
  2.25·d/π = 0.444563, fill 0.55·d/π = 0.108671, ambient 1.55·d/π = 0.306255;
  tint g = 1 − (48/255)k = 0.8810126, b = 1 − (101/255)k = 0.7496307 (the sun's red stays 1); then 4 × 0.125 s back to
  neutral = one τ: 1 − (1 − 0.62073)/e = **0.8604735** → sun 2.25·0.8604735/π = 0.616269.
- **P6** a flat tile (0,0) at 10 m: datum 10, lamp 1's lift 0 → (65, **12**, 120).
- **P7** `game_time.hour_fraction` 22 → sin((16/12)π) < 0 → night **1**.

## Light (Task 21, `Check/LightCheck.cs`, no fixture world)

The stage of `World/StageAmbience.Build` (the call Main makes), read back from Godot. Sources: engine.ts (constructor,
`setGameHour`, `applyAmbience`, frame()), skyLight.ts `gameHourLights`, three r185 ColorManagement, Godot 4.7.2
`color.h` / `light_storage.cpp` / `render_scene_data_rd.cpp`.

**Mapping.** three lights a Lambert surface with albedo/π · I · colour · N·L (directional) and albedo/π · I · mix(G, S,
½ + ½·n.y) (hemisphere); Godot with albedo · E · colour · N·L (energy ×π in light_storage.cpp, Lambert ÷π) and albedo · E
· colour (ambient, no π). So **E = I / π**. A light/ambient/background `Color` is sRGB-encoded (Godot decodes it with
`srgb_to_linear`), so a three linear colour c goes in as `linear_to_srgb(c)` with Godot's exponent 1/2.4; an unblended
hex therefore arrives as **its bytes / 255** (three's decode and Godot's decode are the same formula). The water's
`tw_sky` takes the sRGB BYTES of `getHex(sky · daylight · tint)` / 255, as scene-render's `setSurfaceSky` does.

**Hours** (a = (h − 6)/12 · π, day = clamp(sin a, 0, 1), dusk = clamp(1 − |h − 12|/6, 0, 1); I_sun = 0.25 + 2·day,
I_hemi = 0.35 + 1.2·day, I_fill = 0.15 + 0.4·day; offset (60 cos a, 80 max(0.08, sin a), 25), the light's +Z = the offset
normalised; night = clamp(1 − 3·day, 0, 1)):

| h | day | sun → Godot | sky → Godot / tw_sky bytes | E sun / hemi / fill | +Z (towards the sun) | night |
|---|---|---|---|---|---|---|
| 6 | 0 | moon 9fb4e0 → (159, 180, 224)/255 | night 1a2340 → (26, 35, 64)/255 | 0.25/π, 0.35/π, 0.15/π | (60, 6.4, 25)/√4265.96 = (0.918635, 0.097988, 0.382764) | 1 |
| 7 | sin 15° = 0.258819 | warm→noon by smoothstep(0.522048) = 0.533050: linear (1, 0.676035, 0.428080) → (1, 0.841203, 0.685835) | day→dusk by (0.35 − 0.2588)/0.2 = 0.4559: → (0.771432, 0.707033, 0.732679); bytes (197, 180, 187) | 0.767638/π, 0.660583/π, 0.253528/π | (57.9555, 20.7055, 25)/66.4265 = (0.872468, 0.311703, 0.376352) | 1 − 3·0.2588 = 0.223543 |
| 9 | 0.707107 | noon fff2d8 → (255, 242, 216)/255 | day 9fc7e8 → (159, 199, 232)/255 | 1.664214/π, 1.198528/π, 0.432843/π | (42.4264, 56.5685, 25)/75 = (0.565685, 0.754247, 0.333333) | 0 |
| 12 | 1 | noon | day | 2.25/π = 0.716197, 1.55/π = 0.493380, 0.55/π = 0.175070 | (0, 80, 25)/83.8153 = (0, 0.954480, 0.298275) | 0 |
| 18 | 1.2e-16 (≤ 0.05) | moon | night (dusk 0 → factor 0.3 · 0) | 0.25/π, 0.35/π, 0.15/π | (−60, 6.4, 25) → (−0.918635, 0.097988, 0.382764) | 1 |
| 22 | 0 (sin 240° < 0) | moon | night | 0.25/π, 0.35/π, 0.15/π | (60 cos 240°, 6.4, 25) = (−30, 6.4, 25)/39.5722 = (−0.758108, 0.161730, 0.631756) | 1 |

Proof per hour: Godot's renderer colour `Color.SrgbToLinear() · E · π` equals three's linear colour · I (1e-5).

**Before the clock** (constructor): sun 2.0/π = 0.636620, hemi 1.5/π = 0.477465, fill 0.5/π = 0.159155, sun fff2d8,
sky 9fc7e8; an ambience applied now changes nothing (`applyAmbience` has no `baseLights` yet); `tw_sky` stays.

**Hemisphere** S = linear(dfeeff) = (0.737911, 0.854993, 1), G = linear(8a9a78) = (0.254152, 0.323470, 0.188021).
Ambient colour (S + G)/2 = (0.496031, 0.589068, 0.593910) → Godot (0.732737, 0.791229, 0.794121); pair colour (S − G)/2 =
(0.241879, 0.265925, 0.406090) → Godot (0.529008, 0.552531, 0.669733); all three at E = I_hemi/π. Godot's sum
ambient·E + pair·E·max(0, n.y) − pair·E·max(0, −n.y) at noon: n.y = 1 → 1.55·S/π = (0.364070, 0.421837, 0.493380); n.y = 0
→ 1.55·(S + G)/2/π = (0.244732, 0.290635, 0.293024); n.y = −1 → 1.55·G/π = (0.125394, 0.159433, 0.092667) — three's values.
Fill from (−30, 20, −25) to the origin: /√1925 → (−0.683763, 0.455842, −0.569803).

**Ambience** daylight 0.5 at noon: every energy halved; tw_sky = getHex(linear(9f, c7, e8) · 0.5) = (0.173352, 0.285562,
0.403476) → sRGB bytes (116, 146, 170); the background stays.

**Shadow fit** max distance ceil((d + 70)/10)·10: d 80 → 150, 5 → 80, 150 → 220. Godot's fit at 150 m (45° vertical,
16:9, near 0.2): far corners (±110.4569, ±62.1320, 150), centre z 75.1, radius √(110.4569² + 62.1320² + 74.9²) = 147.2112
× 4096/4094 = 147.2831 → texel 2r/4096 = **0.0719156 m** (browser 140/2048 = 0.0683594 m). Atlas 4096 (Godot default).

**Materials** `building_original.glb`: all 8 materials Lambert + `DisableReceiveShadows` after `GlbLoader.BrowserLook`;
the scatter shader `diffuse_lambert, shadows_disabled`; a terrain tile `CastShadow = Off`; `--msaa` default 2× (a bench run too), `0` off.

**L6 the terrain's hemisphere term** (Task 26b). The pair light lights a Lambert surface with
`linear(colour) · E · π · max(N·L, 0) / π`, the lower negative one subtracts the same for −n.y, so the pair adds
`linear(colour) · E · n.y` for every n.y; the ground shaders add exactly that (× albedo × (1 − metallic), as Godot does for
the lights) as `av_hemi · n.y` and the terrain sits on render layer 20 (bit 1 << 19), which both pair lights' cull mask
(0xFFFFFFFF without that bit) leaves out. Noon: `av_hemi` = (n.y = 1) − (n.y = 0) = (0.364070 − 0.244732, 0.421837 −
0.290635, 0.493380 − 0.293024) = **(0.119338, 0.131202, 0.200357)** = 1.55 · (S − G)/2/π. Ambient + term · n.y equals the
lit sum at n.y = 1, 0.75, 0.5, 0.2, 0, −0.5, −1 (1e-6); sun and fill keep layer 20, the pair keeps layer 1.

## Bench matrix (Task 26b, `Check/MatrixCheck.cs`, props world)

The props world (above) with the stage at noon, a camera carrying the fog pass and its compute twin, a backdrop ring
(seed 7, arc [90, 135] → 2 rings), the veil at full height (45 m, fogged → alpha 0.72) and one underwater ghost + one prop
water sheet hung on the world props' water list; three prop ticks at night light the pool and grant a mirror pass. Every
variant of `BenchMatrix.Variants` is switched and read back on the live nodes (sun shadow off; the caster gate off with
more instances on its layer; both pair lights hidden and `av_hemi` 0 on every bound material; fog pass hidden and no
compute; `fv_alpha` 0; rings hidden; ghost + its twin meshes + the sheet hidden; mirror `Tick` grants 0; the light pool
hidden; every cut surface wears its `Source`; pixel scale factor 0.5; atlas 4096 → 2048 in the detail), then restored —
one snapshot of everything the switches touch must equal the one taken before. Headless has no RenderingDevice: the
compute fog (the default since Task 26c) is unavailable, the screen pass fogs the main view, and `fog-pass` reports
`applied: false`. The props world has no figure manager, so `no-figures` (Task 35) reports `applied: false` with the
detail "no figure manager". The schedule (Task 26c) is 2n − 1 = 29 passes for the 15 variants: baselines at every even
position, the 14 variants in their order at the odd ones.

## Shadow casters (Task 26c, `Check/ShadowCheck.cs`, `--check shadow`, S3c world)

The S3c world (above), built fresh. **H1** world props (2 placed) cast nothing. loc-open's interior: its plates are
level 1 thickness 0.2 (contour → `Recipe_slab1_*`), level 1 thickness 0.02 (room r-up → `Recipe_plate1_*`) and level 0
thickness 0 (r-garden) — so by `castShadow = level > 0 && thickness > 0` exactly the tags slab1 and plate1 cast; walls
(`wall*`), extras (`other`), the chair/door/window/room placements and the stand-in box do not. The 3 meshes outside the
interior (the building GLB's 2 meshes and the garden plate) cast at fade 0 and stop at fade 1 (shell flag below 0.4); the
interior keeps its flags through the fade. A bare group with a casting and a non-casting mesh and NO interior keeps both
flags at fade 1 and back at 0. **H2** the stage at noon with the gate on the world: the sun's caster mask is 1 << 18; one
pass at loc-open's datum (camera distance 40) gives the 3 shell meshes the layer; a box 300 m along +x (light x at noon,
beyond 78 m) and a box on the hemisphere layer at the target do not; the gate off gives the far box the layer, on again
takes it away; freeing the far box drops the registry by one. **H3** `max_clustered_elements` = 64 = 2 · 32 slots (a lamp and its twin); a scatter tuft
material is bound to `av_hemi` and the textured two-sided shader prints the term; `--fog` defaults to compute, `pass` /
`compute` parse; the pass quad is on layer 18 (1 << 17) and, headless, the overview camera keeps that layer (no compute).


## Fog (Task 22, `Check/FogCheck.cs`, no fixture world)

Sources: three r185 `fog_vertex` / `fog_fragment` / `meshphysical.glsl.js` (fog AFTER `colorspace_fragment`),
`WebGLMaterials.refreshFogUniforms` + `getUnlitUniformColorSpace` (fog colour in the output space when the canvas is the
target), engine.ts (`THREE.Fog(sky, 220, 520)`, `setGameHour` copies the sky into it), fogConstants.ts; Godot 4.7.2
`scene_forward_clustered.glsl` (`fog_process`: `length(vertex)`, linear-space mix), `resolve.glsl` (MSAA depth = mean).

**One path.** Godot's Environment fog is off and no material fogs itself; one screen pass (`Sky/FogPost.cs`, a 2 × 2
quad under the camera, material priority 127) fogs the finished picture.

**Factor.** Overview camera near n = 0.2, far f = 800. Godot's reverse-Z depth d = n(f − z)/((f − n)z), the pass gets
the view depth back as z = nf/(d(f − n) + n) (z = 370 → d = 0.2·430/(799.8·370) = 2.906132e-4). t = (z − 220)/300,
fog = t²(3 − 2t): 0.2 m and 220 m → 0, 295 → ¼ → 0.15625, 370 → ½ → 0.5, 445 → ¾ → 0.84375, 520 and 799 → 1. Depth 0
(nothing drawn) is the sky and stays.

**Colour.** three shows mix(sRGB(colour), sRGB(sky), f). A wall pixel of bytes (60, 62, 58) at 370 m: noon sky 9fc7e8 →
((60 + 159)/2, (62 + 199)/2, (58 + 232)/2) = (109.5, 130.5, 145.0); 22:00 sky 1a2340 → (43, 48.5, 61). (A linear-space
mix — Godot's own fog — would show (122.4, 151.0, 174.3) at noon.) The pass's `fog_srgb` is three's LinearToSRGB of the
clock sky: boot 9fc7e8 → (159, 199, 232)/255, 07:00 → (0.771432, 0.707033, 0.732679), 22:00 → (26, 35, 64)/255; the
room ambience does not change it.

**F6** (with a renderer only, `xvfb-run` + lavapipe): walls of bytes (60, 62, 58) at 100, 370 and 600 m under the boot sky
(159, 199, 232), drawn by the screen pass and by the compute pass, without and with 4x MSAA. Today's band: f = 0, 0.5, 1 → the wall,
(109.5, 130.5, 145), the sky. Band 0/740 m, density 0.5: t = 0.13514, 0.5, 0.81081 → f = t²(3 − 2t)/2 = 0.02492, 0.25, 0.45308 →
(62.47, 65.41, 62.34), (84.75, 96.25, 101.5), (104.86, 124.07, 136.84). The software renderer resolves 2x to an empty depth.

## Backdrop (Task 22, `Check/BackdropCheck.cs`, `--check backdrop`, no fixture world)

Sources: backdrop.ts (`ridgeGeometry`, `applyTint`, `sync` key), backdropProfile.ts (vector-checked in
`BackdropVectorTests`), main.ts (`takeBackdrop` on every poll, the frame hook `position.set(target.x, 0, target.z)`).

**Strips.** 96 segments = 3.75°. Arc [90, 135]: start (90°, 0), nodes i = 25 … 35 (11), end (135°, 0) → 13 points →
12 quads → 48 vertices, 72 indices per ring. Full ring [0, 360]: 96 nodes + the closing one = 97 points → 96 quads → 384
/ 576. Two arcs [0, 45] + [45, 90]: 13 + 13 points, the join pair (45°, 0) → (45°, 0) skipped → 24 quads.

**Heights** (every draw ½, height 120): front node = 120·(0.45 + 0.55·½) = 87, back 150·0.725 = 108.75; node 30
(112.5°) is the peak vertex 25 at (380 sin 112.5°, 87, 380 cos 112.5°) = (351.0742224, 87, −145.4197043); node 25
(93.75°) is 3.75° into the arc → taper t = 0.3125 → t²(3 − 2t) = 0.2319336 → 20.17822266. Seeded:
backdrop.json "[20] ridge seeded north" (seed 7, [157.5, 202.5], 100 m, 8 segments) puts 66.38405470992438 at 180° →
quad 0's vertex 3 at (0, 66.384, −380).

**Winding.** Godot's front faces wind clockwise: three's (b, b+1, b+3)/(b, b+3, b+2) is emitted as (b, b+3, b+1)/(b, b+2,
b+3); the front normal −(v1 − v0)×(v2 − v0) of the first triangle at 0° is ∝ (−0.81h, 0, −24.85h) — towards the centre.

**Tint** mix = min(0.92, 0.30 + 0.55·night + 0.18·layer), linear lerp of the base rock to the sky, sent as Godot channels:
front by day lerp(5f6d84, 9fc7e8, 0.30) = linear (0.184116, 0.278386, 0.403604) → (0.466243, 0.564235, 0.667881); back by
day (0.48) → (0.547455, 0.662256, 0.773704); at night (sky 1a2340) front 0.85 → (0.175381, 0.212774, 0.309809), back
1.03 → capped 0.92 → (0.168005, 0.203566, 0.301058).

**Several sections** (B4–B6; the choice between skylines: `tests/Derivations/backdrop_math.md`). East [67.5, 118.5]: nodes
19 … 31 (13) + two ends = 15 points → 56 vertices per ring; north [106.5, 247.5]: nodes 29 … 65 (37) + 2 = 39 points → 152.
B5 pins the SHA-256 of `StageSky.AtmosphereCode` at commit a2c018552: one skyline is drawn by the text of before. B6 runs
only with a display (`xvfb-run`; `ANIMA_BACKDROP_SHOTS=DIR` keeps the pictures): each of two skylines is pixel-equal to itself
alone, and a seam has no hole. A point 18 m up at 380 m, seen level from 6 m, is 12 / 380 · 270 / tan 27.5° = 16.4 px above the
middle row; front towers fill at least 0.55 of their 14 m, so no gap there is wider than 6.3 m = 8.6 px.

## CDLOD terrain (Task 23, `Check/TerrainCheck.cs`, `--check terrain`)

Sources: terrainLod.ts (`createTerrainLod`: `setField`, `buildFar`, `buildNear`, `buildWater`, `buildSd`, `update`,
`patchGeometry`, the GLSL generators), ground.ts (`plateExtent`, `BASE_MARGIN_M` 60). The selection maths
(`selectLodNodes`, `selectLodFitted`, `lodRanges`, `lodLambda`, `nodeBounds`, the cap functions, `lodVertex`) is
`Core/Terrain/TerrainLod.cs`, vector-checked in `dotnet test` (terrain_lod.json); `nodeHasWater` has no shared vector
yet — its hand cases (smoke_terrain_lod.mjs § (c)) run in `TerrainFieldTests`.

**T0 shaders.** ground **41**, ground-water **51**, terrain-plain **23** uniforms (Task 26b: + `av_hemi` each, +
`tw_ripple_on` wet; Task 26: 33 / 42 / 15 + the veil's 7; Task 25: the wet one was 44 with the separate fragment window) (counts under "Ground surfaces"). The
text prints `TL_PATCH_N = 32.0`, `TL_MORPH_START = 0.5`, `TL_CAP_NONE = 6.0`, six rings, the descent j = 5 … 1, the
outline band `sd / 0.5` and `TL_SD_DRY = -10000.0` — the twin (`Core/Terrain/TerrainShaderTwin.cs`) reads the same
numbers from C#. Only the wet program has `tl_lift`.

**T1 the main fixture's field.** Base step = `tile_step_m` 2 → leaf 32 · 2 = 64 m, root 64 · 2⁵ = 2048 m.
- Near pyramid: the near window (−512 … 768 at 2 m, "Ground surfaces") → 641; each next level (c − 1)/2 + 1 →
  321, 161, 81, 41, 21 (6 levels); first rows 0, 641, 962, 1123, 1204, 1245; texture 641 × **1266**.
- Far pyramid: the overview 3 × 3 at 256 m, round-to-nearest at its own lattice = the heights; next (3 − 1)/2 + 1 = 2
  → 2 × 2 at 512 m = the corners (0, 0, 0, 16); next would be 1 → stop: **2 levels**, texture 3 × 5 (the level-1 rows
  padded with 0): data 0,0,0, 0,4,8, 0,8,16, 0,0,0, 0,16,0.
- Frame: `world_bounds` (−104, −203) … (300, 134) ± 60 → **(−164, −263) … (360, 194)**.
- Range: from (0, 0) over both level-0 lattices: the far corner 16, the near window clamps the overview there too →
  **(0, 16)**. Stats: tile 0,0 (min 0, max 12, err 0) → every level error 0 → the rings are the geometric ladder
  **128, 256, 512, 1024, 2048, 4096** at any pixel scale.
- Node bounds: a square over tile 0,0 (and ≤ 64 tiles) = (0, 12) (0,0 seen; the other covered tiles unseen → min/max
  with 0); a square that covers no known tile = the range (0, 16).

**T2 far camera (98, 10000, −34.5).** Roots: x ⌊−164/2048⌋ = −1 … ⌊(360 − ε)/2048⌋ = 0, z −1 … 0 → 4 roots, each
overlaps the frame. Box distance ≈ 9984 > every ring → no split; λ = 6 (the last ring starts at 2048 + ½·2048 = 3072
and ends at 4096) → morph 6 − 5 = **1**. **4 pieces** (−2048, −2048), (0, −2048), (−2048, 0), (0, 0), size 2048,
level 5, 32 cells → 4 · 2048 = **8192 triangles**, 1 draw.

**T3 the bench start camera (64, 31.5, 168)** (anchor + (0, 24, 40)). A node at level L splits while its box distance
d < ring[L − 1]; each child that is still inside ring[L − 1] is visited at L − 1, else emitted as a parent QUADRANT
(child size, level L, 16 cells); a child outside the frame is skipped (x ≥ 360, z ≥ 194, x + size ≤ −164,
z + size ≤ −263). dy = 31.5 − 12 = 19.5 over tile 0,0, 31.5 − 16 = 15.5 elsewhere. Roots in z-then-x order:
- Root (−1, −1): d = √(64² + 168² + 15.5²) = 180.44 → down the only overlapping children (−1024, −1024) → (−512, −512)
  → level 3 children (−256, −512) d √(64² + 424² + 15.5²) = 429.08 < 512 → level 2, ≥ 256 → **whole L2**;
  (−256, −256) d 180.44 → level 2 splits: (−256, −256) d √(192² + 296² + …) = 353.16 ≥ 256 → **quadrant L2**,
  (−128, −256) d 303.24 → **quadrant L2**, (−256, −128) d 255.59 < 256 → level 1, ≥ 128 → **whole L1**,
  (−128, −128) 180.44 → **whole L1**. 5 pieces.
- Root (0, −1): d = √(168² + 15.5²) = 168.71 → (0, −1024) → (0, −512) → level 3 children: (0, −512) d 424.28 →
  **whole L2**; (256, −512) d 465.70 → **whole L2**; (0, −256) d 168.71 → splits: (0, −256) 296.41 **quadrant L2**,
  (128, −256) 303.24 **quadrant L2**, (0, −128) 168.71 **whole L1**, (128, −128) 180.44 **whole L1**; (256, −256)
  d 255.59 < 256 → splits: (256, −256) 353.16 **quadrant L2**, (384, ·) outside, (256, −128) 255.59 **whole L1**.
  8 pieces.
- Root (−1, 0): d = √(64² + 15.5²) = 65.85 → (−1024, 0) → (−512, 0) → (−256, 0) at level 2 splits: (−256, 0)
  196.73 **whole L1**; (−128, 0) 77.05 → level 1 splits into 64 m children: (−128, 0) dx 128, dz 104 → 165.6 ≥ 128
  **quadrant L1**, (−64, 0) √(64² + 104² + 15.5²) = 123.09 **leaf**, (−128, 64) 134.99 **quadrant L1**, (−64, 64)
  77.05 **leaf**; (−256, 128) 192.62 **whole L1**; (−128, 128) 65.85 splits: (−128, 128) 128.94 **quadrant**,
  (−64, 128) 65.85 **leaf**, (−128, 192) √(128² + 24² + …) **quadrant**, (−64, 192) 70.08 **leaf**. 10 pieces.
- Root (0, 0): d = 19.5 → (0, 0) → (0, 0) → level 3 children (0, 0) d 19.5 and (256, 0) d 192.62. (0, 0) at level 2
  splits into four 128 m nodes (d 44.5, 77.95, 19.5, 66.91 — all < 128), each into four 64 m children; a child's dx
  is 0, 0, 64, 128 for x₀ = 0, 64, 128, 192 and dz 104, 40, 0, 24 for z₀ = 0, 64, 128, 192; with dy 19.5 every
  child with x₀ ≤ 128 stays < 128 (worst √(64² + 104² + 19.5²) = 123.66) → **12 leaves**, the x₀ = 192 column
  ≥ √(128² + 19.5²) = 129.48 → **4 quadrants L1**. (256, 0) at level 2 splits: (256, 0) 196.73 and (256, 128)
  192.62 → **whole L1** each. 18 pieces.

**41 pieces**: 16 leaves, 13 quadrants, 12 whole nodes above level 0 → triangles (16 + 12) · 32² · 2 + 13 · 16² · 2 =
57 344 + 6 656 = **64 000**, one draw (no water). The dry instance buffer carries exactly these 41 rows in this order
(identity transform, custom = (x, z, size, level)); the wet one is empty. In T2, T3 and T5 the pieces cover the frame
exactly: they are disjoint quadtree squares and Σ area(piece ∩ frame) = the frame's area (`TerrainField.Coverage` = 1) —
no hole, and the clamp of every vertex to the frame closes the world edge.

**T4 the twin.** For 11 patch vertices of every piece (corners, edges, (1, 1), (7, 3), (16, 16), (17, 9), (31, 30),
(16, 32), (5, 16)) the twin run on the uniforms and textures READ BACK from the ground material equals
`TerrainLod.LodVertex` (x, z to 1e-9, y to 1e-6). A vertex closer than 63 m to the eye has λ = 0 (the first ring starts
at ½ · 128 = 64 m; a block owner of j ≥ 1 would need λ ≥ 1, i.e. ≥ 128 m, but lies within 2^j · 2 · √2 m) → it is drawn
at level 0 = `heightAt` (to 1e-4; the near lattice samples the tile, and h is linear in the tile).

**T5 the s3c world** (tile 0,0 wet, see "Water (tile 0, 0)"; `world_bounds` (−44, 96) … (2004, 2004) → frame
(−104, 36) … (2064, 2064)).
- Water cap of tile 0,0. The water pyramid lives on the near lattice; the level there is the masked bilinear of the
  64 m tile: all four corners of the cell [0, 64]² carry 6 m, so the whole cell is 6 m; the next cells have a dry
  corner (wet only on shared edges). Lifted solid = w > h (h ≤ 3 there) and sd > 0, with sd over the cell
  = 1 − 0.75·u·(1 + v) (u = x/64, v = z/64; corners 1, 0.25, 1, −0.5) — negative at the far corner (64, 64). A
  (2⁵ + 1)² = 33 × 33 block (64 m) would need the whole cell → no; a 17 × 17 block round (16, 16) has u, v ≤ 0.5 →
  sd ≥ 0.4375 → yes → **cap 4**. The grid: the tile plus a two-tile ring, 4 × 4 corners from (−256, −256) at 256 m,
  each the minimum of its 4 tiles → **4** at the corners (0, 0), (256, 0), (0, 256), (256, 256), 6 elsewhere.
- Far camera (1000, 10000, 1000): roots x −1 … 1, z 0 … 1 (6). λ = 6 everywhere. The cap over a square (corners in a
  one-corner ring, `lodCapOverSquare`) is 4 for the roots (0, 0) and (−1, 0), none for the rest. Level 5 > 4 forces
  the split: in root (0, 0) the child (0, 0) has cap 4 → visited at level 4 → not above its cap, d > 1024 → **whole L4
  (morph min(6, 4) − 4 = 0)**; (1024, 0), (0, 1024), (1024, 1024) have no cap → **quadrants L5** (morph 1). Root
  (−1, 0): (−2048, ·) outside, (−1024, 0) cap 4 → **whole L4**, (−1024, 1024) **quadrant L5**. Roots (1, 0), (−1, 1),
  (0, 1), (1, 1) → **whole L5**. 10 pieces; wet = a closed rectangle over tile 0,0: the two L4 nodes (x −1024 … 0
  reaches tile 0 at x = 0) → **2 wet, 8 dry**; triangles 6 · 2048 + 4 · 512 = **14 336**, two draws.
- Close camera (32, 10, 32): the lattice points of "Water (tile 0, 0)" inside the frame — (0, 64) **6 / 5**, (64, 64)
  **3 / 0**, (0, 128) **2.625 / 0.625** (lifted height / depth `v_wet`) — are drawn at exactly these numbers by EVERY
  piece that has a vertex there (all levels of both pyramids agree on these points: 512 + x and 512 + z are
  multiples of 64), and only by wet pieces (a piece touching tile 0,0's border is wet by the closed rectangle). With
  `--no-water`: no cap, the far camera draws the 6 roots dry, and (0, 64) is drawn on its bed, h = 1.

**T6.** Pixel scale = viewport height / (2 · tan 22.5°) = 1080 / (2 · (√2 − 1)) = **1303.6753236814712**; 0 without a
viewport or lens. The frame without bounds is the 200 m square (−100 … 100); a point bound (5, 7) keeps (−55, −53) …
(65, 67).

## Terrain streaming (Task 24, `Check/StreamCheck.cs`, `--check stream`)

Sources: ground.ts (`setHeightAnchor`, `refreshTiles`, `takeTiles`, `evictTiles`, `fillMissingStats`, `groundBusy`,
`refreshLayerTiles`, `reindexLayers`, `applyHeight`, `sync`, `reload`), heightTiles.ts (`wantedTiles`, `tileBatches`),
terrainLod.ts (`nearWindow`). The policy is unit-tested in `tests/TerrainStreamTests.cs`; this section is the client
wired to it.

**The world.** The main fixture (`--goto=harbour`, anchor (64, 128)) with the relief and the masks answered by hand
(`StreamSource`): a strip of ten indexed tiles `0,0` … `9,0` (256 m), each a 2 × 2 grid flat at height k (+ the lift,
0 then 5), its own stats min = max = height, err 0 except tile 9: err [0.5, 1, 2, 4, 8]. The overview: 12 × 4 at
256 m from (−256, −256), flat at the lift, `tile_stats` empty and `tile_stats_complete: false`. The masks: the same ten
keys (tile 256 m, id 1 m), each `uniform: 1`, under the cut `L1`. The LRU cap is shrunk to **4** for the check.

Want set per axis (box distance ≤ 560 m; the strip is row 0 and every anchor has z = 128, inside it, so dz = 0):
- anchor x = 64: tile 0 d 0, 1 d 192, 2 d 448, 3 d 704 → **0, 1, 2**;
- x = 1000 (tile 3): 3 d 0, 4 d 1024 − 1000 = 24, 2 d 1000 − 768 = 232, 5 d 280, 1 d 488, 6 d 536, 0 d 744, 7 d 792 →
  **3, 4, 2, 5, 1, 6**;
- x = 2000 (tile 7): 7 d 0, 8 d 48, 6 d 208, 9 d 304, 5 d 464, 4 d 720 → **7, 8, 6, 9, 5**.

**S0 boot.** Tiles `0,0;1,0;2,0` (one request), masks `0,0;1,0;2,0`, height revision 1 (one batch). Near window over
tiles 0 … 2: x 0 … 768, z 0 … 256, margin max(16, 2 · 256) = 512 → (−512, −512) … (1280, 768), 897 × 641 (no cap).

**S1 the statistics fill** (the overview is capped): 10 indexed, 3 known from the tiles → one request
`stats 3,0;4,0;5,0;6,0;7,0;8,0;9,0`. Level errors at base step 2: level L ↔ mip 2 · 2^L m = mip index L − 1 → max over
the tiles = tile 9's → **[0, 0.5, 1, 2, 4, 8]**. The idle poll (same signatures) reloads nothing; its frame:
`world_bounds` (−104, −203) … (2600, 134) ± 60 → **(−164, −263) … (2660, 194)**.

**S2 target (1000, 128).** Missing 3, 4, 5, 6 → `tiles 3,0;4,0;5,0;6,0` then `masks 3,0;4,0;5,0;6,0`.
- LRU: before the batch the held tiles are touched in want order (2, then 1) → order 0, 2, 1; the batch appends 3, 4, 5,
  6 → 7 > 4 → from the front, skipping wanted tiles: **0 evicted**, then 2, 1, 3 … 6 are all wanted → 6 held (over the
  cap, as the rule says). Held **1 … 6**, revision 2, one field build.
- Near window over tiles 1 … 6: x 256 … 1792 → −256 … 2304 → 1281 columns > 1025 → capped and centred on the anchor:
  x₀ = ⌊(1000 − 1025) / 2⌋ · 2 = **−26**, z: 641 rows → half 641 → z₀ = ⌊(128 − 641) / 2⌋ · 2 = **−514** →
  **(−26, −514) … (2022, 766)**. Ground at (1000, 128) = **3** (tile 3).
- Masks: held 0 … 6, tile 0 left the want set → dropped → window over 1 … 6: origin (256, 0), span max(6, 1) = 6 →
  id size 256 · 6 = **1536**.

**S3 target (2000, 128).** Missing 7, 8, 9 → `tiles 7,0;8,0;9,0`, `masks 7,0;8,0;9,0`.
- LRU: touch 6 then 5 → order 2, 1, 3, 4, 6, 5; append 7, 8, 9 → evict **2, 1, 3, 4** (5 evictions in all) → held
  **5 … 9**, revision 3; ground at (2000, 128) = **7**.
- Near window over 5 … 9: x 1280 … 2560 → 768 … 3072 → 1153 > 1025 → x₀ = ⌊(2000 − 1025) / 2⌋ · 2 = **974** →
  **(974, −514) … (3022, 766)**.
- Masks: 1 … 4 leave (5 dropped in all) → window over 5 … 9: origin 1280, span 5 → **1280**.

**S4 new `height_sig` `s2`** (everything 5 m higher). The poll reloads: `height-index`; the tiles go with the old relief
(0 held, revision **4**), the field is rebuilt at once without a near pyramid and with the new far pyramid (all **5**).
The anchor forgot its tile, so the next tick at (2000, 128) refetches the want set in its order:
`tiles 7,0;8,0;6,0;9,0;5,0` (revision 5, ground **12**); the fill (waiting while the ring was missing) then asks for the
rest in index order: `stats 0,0;1,0;2,0;3,0;4,0`. The model tick sees the new revision: the house's tile 0 is not held,
so its pin reads the overview, 5 instead of 0 → its datum moves **+5** (the yard too: 2 datums moved).

**S5 new `terrain_sig` `t2`.** A new ground for the anchor: `terrain`, `mask-index`, masks in want order
`7,0;8,0;6,0;9,0;5,0`; the terrain wears the new ground material; the held terrain signature is the payload's `t2`, so
the same poll again reloads nothing.

**S6 target back to (1000, 128) while the masks were re-cut (`L2`).** Height: missing 3, 4, 2, 1 (want order) →
`tiles 3,0;4,0;2,0;1,0`; touched 5, 6 → order 7, 8, 9, 5, 6, + 3, 4, 2, 1 → evict **7, 8, 9** (8 in all) → held 1 … 6.
Masks: missing 3, 4, 2, 1 → `masks 3,0;4,0;2,0;1,0` answers under `L2` ≠ `L1` → dropped, `mask-index` (says `L2`) →
re-indexed: a new ground with that index (`terrain`, then the masks of the want set `3,0;4,0;2,0;5,0;1,0;6,0`), held
masks 1 … 6, one re-index. Near window again (−26, −514) … (2022, 766).

## Water (Task 25, `Check/WaterCheck.cs`, `--check water`, fixtures `water/`)

Sources: waterShade.ts (`terrainWaterFragmentGlsl`, `twRipple`), waterPlaneMath.ts (shore, foam, opaque depth),
waterfall.ts (`waterfallQuad`, `buildWaterfall`, `patchCurtain`), pkg waterfall.ts (`waterfallsFrom`), submergedGhost.ts,
walk.ts (`ghostCutY`, `groundWaterLevel`, `groundScope`), propWater.ts + propWaterMath.ts, materials.ts
(`applyWaterShader`, `surfaceMaterial`). The pure functions are vector-checked in `dotnet test` (water.json,
prop_water.json); the ripple's sample coordinates have no shared vector — its identities (smoke_water_shade.mjs § [5]/[6])
are hand tests in `WaterExtrasTests`.

**W0 shaders.** `ground-water` **51** uniforms (42 + the veil's 7, Task 26, + `av_hemi` and `tw_ripple_on`, Task 26b) (its look reads the lift's `tl_sd_at` + `tl_inside` and `tl_water_geom`,
no `tw_sd` / `tw_geom`), `waterfall-curtain` 4, `waterfall-foam` 1, `prop-water` 4, `water-ghost[back|disabled|front]`
5 each; every one compiles in the headless front end (a bogus render mode does not — `depth_test_inverted` is a real
4.7.2 mode). The wave map is three's `CanvasTexture` uploaded with flipY, so three's sample (u, v) reads canvas row
(1 − v)·N = Godot's (u, −v) on the periodic map: the terrain ripple (`uv * f`, f = (1, −1), gradients too), the curtain
(`vec2(s.x, -s.y)`) and the sheet (`vec2(uv.x, -uv.y)`) all read it so.

**W1 shore gradient** (inside 1, opaque 1.5 m = ¾ · 2 m default, rim max(fwidth, 5 cm) = 5 cm). rim = min(d/0.05, 1),
shore = s(d/1.5), s(x) = x²(3 − 2x); absorption twA = shore·rim; surface twS = rim·(0.35 + 0.65·shore);
raw foam = 1 − s(d/0.6); foam = raw·min(shore + 0.15·raw, 1)·rim:

| d (m) | rim | shore | twA | twS | raw | foam |
|---|---|---|---|---|---|---|
| 0.025 | 0.5 | 0.0008240741 | **0.000412037** | **0.1752678241** | 0.9949363426 | **0.0746523251** |
| 0.05 | 1 | 0.0032592593 | **0.0032592593** | **0.3521185185** | 0.9803240741 | **0.1473504238** |
| 0.1 | 1 | 0.0127407407 | **0.0127407407** | **0.3582814815** | 0.9259259259 | **0.1403978052** |
| 0.3 | 1 | 0.2²·2.6 = 0.104 | **0.104** | 0.35 + 0.0676 = **0.4176** | 0.5 | 0.5·0.179 = **0.0895** |
| 0.59 | 1 | 0.3424272593 | **0.3424272593** | **0.5725777185** | 0.0008240741 | **0.0002822873** |
| 0.6 | 1 | 0.4²·2.2 = 0.352 | **0.352** | **0.5788** | 0 | **0** (the foam band's edge) |
| 0.75 | 1 | 0.5 | **0.5** | **0.675** | 0 | **0** |
| 1.5 | 1 | 1 | **1** (the opaque edge) | **1** | 0 | **0** |
| 2.0 | 1 | 1 | **1** | **1** | 0 | **0** |

**W2 waterfalls** (`water/terrain.json`, areas in z-order). `lake`: polygon water, profile flat at 5, no stroke → no
fall. `bank`: sand over the lake, no profile. `river`: stroke 4 m, axis (x, z, s, level) (0, 22, 0, 10), (10, 22, 10,
10), (12, 22, 12, 6), (20, 22, 20, 6): only segment 1 is steep (drop 4 over run 2 = 2 > 0.5), the run 1 … 2 drops 4 > 1
→ **one fall**, two knots → midpoint (11, 22), dir (1, 0), chord 2, width 4, 10 → 6. `sliver`: a fall of its own
(9 → 5 over 2 m) but its three collinear points enclose nothing (`buildAreaGeometry` = null) → skipped.
- Quad: h = 4, across = (dir.z, −dir.x) = (0, −1), half width 2, half run 1, lean 0.3 · 4 = 1.2; lip (10, 22), foot
  (11 + 1 + 1.2, 22) = (13.2, 22) → corners lip-left **(10, 10, 24)**, lip-right **(10, 10, 20)**, foot-left
  **(13.2, 6, 24)**, foot-right **(13.2, 6, 20)**; uvs (0, 1) (1, 1) (0, 0) (1, 0).
- Scroll √(9.81 · 4 / 2) = 4.4294469 m/s / 2.5 = **1.7717788 tiles/s**; tiles (4/2.5, 4/2.5) = **(1.6, 1.6)**.
- Foam: r = max(4/2, 0.5 · 4) = **2**, centre **(13.2, 6.05, 22)** alpha 0.6; rim point 0 (13.2 + 2, 6.05, 22), point 6
  (a = π/2: (r cos a, 0, −r sin a)) **(13.2, 6.05, 20)**, alpha 0; 26 vertices, 24 triangles, the first three's
  (1, 2, 0) emitted as (1, 0, 2).

**W3 the ghost.** A box (albedo texture, both sides, alpha scissor 0.5): dry → **nothing built**. A crate base at 4.6
in the lake (mirror 5, the topmost area's flat profile): 5 − 4.6 = 0.4 ≥ 0.05 → cut **5**; one twin under the box, same
mesh, identity transform, no shadow, the `cull_disabled` variant, the texture, alpha test 0.5, tint (63, 127, 184)/255.
The lake rises to 5.75 → the cut follows, nothing is built again. Dry → hidden, kept. The switch hides it. A skinned
body: the twin carries the same skin and resolves the same `Skeleton3D`. Figure gate: the river at (5, 22) = 10 over
a bed at 9 → **10**; in a built scope → dry; on the sandbank (topmost area without a profile) → dry.

**W4 prop water** (`water/prop_spec.json`, lift 0.25): region 0 (4 × 4 with a 1 × 1 hole, y 1.5) → **8** triangles at
**1.75**; region 1 (2 × 2, y 2) → **2** at **2.25**; one material for `#3f7fb8|0.7`, albedo 0.25 · raw + 0.75 · linear =
(**0.0990446**, **0.2836829**, **0.5398823**) (linear 0.0497066, 0.2122308, 0.4793202), opacity 0.7; re-lift 1.0 →
**2.5**; the hour's sky reaches the cached material; at (3.5, 3.5) the higher mirror 2 + 0.25 = **2.25** (bed 1.75).

## Veil (Task 26, `Check/VeilCheck.cs`, `--check veil`, fixture `explored.json`)

The exploration haze of the browser scene's `fogVeil.ts` on the three ground shaders and the shared uniforms
(`World/VeilUniforms.cs`); its math (`fogGrid`, `fogTexUv`, `fogHeightAlpha`, …) is vector-checked in `dotnet test`
(`fog_veil.json`), the state (A/B, crossfade, strength, `syncExplored`) is hand-tested in `FogVeilStateTests`.

**V0 shaders.** +7 uniforms on every variant (`fv_cells_a`, `fv_cells_b`, `fv_geom_a`, `fv_geom_b`, `fv_mix`,
`fv_alpha`, `fv_color`): ground 40, ground-water 49, terrain-plain 22 (Task 26b: **41** / **51** / **23** with
`av_hemi` and `tw_ripple_on`). The samplers are
`hint_default_black, filter_linear, repeat_disable` (three's LinearFilter + ClampToEdge; an unbound sampler reads
"unexplored"); `uv = (p / 64.00 − geom.xy) / geom.zw`; `fv_alpha ≤ 0` reads no texture. Output (three mixes the FINISHED
colour, Godot has no hook after the lighting): dry and plain `ALBEDO · (1 − a)` + `EMISSION = colour · a`; wet — the
browser inserts the veil's body before the water's `tlodWaterOut`, so ((L·(1 − a) + C·a)·(1 − k) + S·k)·(1 − f) + f →
`ALBEDO = alb·(1 − k)(1 − f)(1 − a)`, `EMISSION = (C·a·(1 − k) + S·k)·(1 − f) + f`. Boot: alpha 0, mix 1, the neutral
1 × 1 zero texel on both samplers, geometry (0, 0, 1, 1), colour 0x9fc7e8 linear = ((159/255 + 0.055)/1.055)^2.4 …
= **(0.3467, 0.5711, 0.8069)**.

**V1 cells.** `explored.json` = `["0,0", "2,1"]`, sig "2". Grid x 0…2, z 0…1 plus one ring → cx0 = cz0 = −1,
cols = 2 + 1 + 2 = **5**, rows = 1 + 1 + 2 = **4**; texel of (0, 0): (1, 1) → 1·5 + 1 = **6**, of (2, 1): (3, 2) →
2·5 + 3 = **13**. One request; the same signature again asks nothing. Every bound material: B = the new texture, A =
the neutral texel, mix 0, `fv_geom_b` (−1, −1, 5, 4).

**V2 the soft edge** (bilinear twin, texel coordinate = x/64 + 1 − 0.5 = x/64 + 0.5 on this grid): (32, 32) → 1.0
(the centre of the explored cell); x = 64 → 1.5 → halfway between texel 1 (1) and texel 2 (0) = **0.5** on the shared
boundary; x = 80 → 1.75 → **0.25**; x = 96 → 2.0 → **0** (32 m into the unexplored cell: FOG_BLEND_M); far outside →
the clamped zero ring.

**V3 crossfade.** 0.3 s → mix 0.3 / 0.6 = **0.5**; 0.6 s → 1, A takes B (both samplers on the new set, geometry
copied); a material bound afterwards gets that state at once.

**V4 strength.** Camera 32.5 m above its target → t = (32.5 − 20)/25 = 0.5 → smoothstep 0.5 → 0.72 · 0.5 = **0.36**;
`fogged: false` (show all) → **0**; fogged again → 0.36; a new sky reaches every material; an empty signature (no
avatar) → the empty memory, B = the neutral texel (no request), after the fade A as well.

## Walk world (`walk/`, Task 30, `Check/WalkCheck.cs`, `--check walk`)

The browser's NPC walk (the browser scene's `npcs.ts` `tick`, pure rules `game/npcWalk.ts` / `walk.ts` / `doors.ts` /
`stairs.ts`; vectors `npc_walk.json`, `npc_ground.json`; the stair module by hand in `tests/StairsTests.cs`). Constants:
WALK_SPEED 1.5 m/s and the run 3.5 m/s (since 2026-12-17, user decision; 1.4 and ×1.8 from 2026-12-10, 3.4 before) beyond 6 m (+10 m while a station is left,
only on `walk_run` ground, never travelling), stations retire at 1.5 m (0.4 m while a stair ride runs), standing at
≤ 0.05 m, yaw eased `min(1, 10·dt)`, root height `min(1, 4·dt)`, neighbours within 4.5 m. At dt = 0.25 s: run step
3.5·0.25 = 0.875 m, walk step 1.5·0.25 = 0.375 m, the height ease is whole.

**The world.** Flat: `heightfield.json` all 0, no tiles → every terrain height and the datum are **0**. `terrain.json`:
default `grass` (no movement word → `walk_run`), a `lake` area x 20…60, z −20…20 with `meta.movement swim`,
`move_sink_m` 0.35, `idle_sink_m` 1.3, `swim_from_m` 1 and a constant water profile → mirror **1.5** over a bed 0
(1.5 ≥ 1 → swim). The hall `loc-hall` at (100, 0), yaw 0 → tileToWorld(lx, lz) = (100 + lx, ·, lz); rooms `r-a`
(storey 0, x −6…0), `r-b` (storey 0, x 0…6), `r-up` (storey 1, its plate top 3.02). Doorways: the party wall `r-a`/`r-b`
at tile (0, 2), base 0 → world **(100, 0, 2)**; `r-b`'s outside door (3, 4). One flight storey 0 → 1: at (0.5, −2),
dir +x, run 2.5, width 1, foot landing (0, 0.01, −2) → world **(100, 0.01, −2)**, head landing (3.5, 3.01, −2) → world
**(103.5, 3.01, −2)**; `stairY` = 0.01 + clamp((x − 100.5)/2.5, 0, 1)·3. Centres: r-a (97, 0.01, 0), r-b (103, 0.01, 0),
r-up (100, 3.02 + 0.01, 0) = **(100, 3.03, 0)**. Inside the footprint the scope is built (room rectangles), so the
ground word there is `walk_run`, dry.

**W1 — poll 1** (`worldmap.json`; avatar Dora → the hall open, the check snaps fade 1). Every figure is a pool body
(model3d answers null). Placed and snapped: Dora (r-a, pos (97, 1)) at **(97, 0.01, 1)**, Sam (r-a, (97, 2)) at
(97, 0.01, 2), Rex free at (−80, 0, 60), Lia free at (40, 0, 0) (the terrain under her: the bed). Frame 0.1 s:
- Dora's only neighbour within 4.5 m is Sam (1 m): direction (0, 0, 1) → yaw **0**; Sam's is Dora: (0, 0, −1) → target
  π, from 0 the shortest turn is +π (the wrap keeps +π), eased min(1, 1) → **π**. Rex has neither marker nor neighbour:
  his target stays the initial π (south) → **π**.
- Lia stands in the lake: `idleClip(swim)` = **treading-water**, the idle sink 1.3 (`sinkForState(false, …)`, the
  wilderness keeps it) → `floatRootY(0, 1.5, 1.3)` = max(1.3, 1.5) = 1.5; eased from 0: 0 + 1.5·min(1, 0.4) =
  **0.6**; the body drops 1.3 under the root; the ghost `ghostCutY(bed 0, 1.5)` = **1.5** (1.5 ≥ 0.05). Dora plays the
  standing pose `stand-relaxed`, dry (no drop, no ghost).
Frame 0.25 s: Lia's root 0.6 + 0.9·1 = **1.5**.

**W2 — poll 2** (`worldmap_poll2.json`). Dora → r-b (103, 1) and Sam → r-up (no pos → its centre (100, 3.03, 0),
hidden on storey 1) are real room changes WITHOUT a server order: since plan E3 Task 9 each walks a client-local `walk`
(`local:<n>`, `FigureManager.StartRoomWalk`) over the hall's navmesh at `LocalOrders.DefaultSpeedMS` 1.5 m/s — the
old door/stair stations and the guided ride of the room routing are gone (no waypoint, no ride on the figure). The
walk world's navmesh bakes the floors only (no party wall), so Dora's path is the straight **6 m** from (97, 1) to
(103, 1) and rides no link; Sam's path rides exactly **one** link section (the flight). Both end on their row's point
— Dora **(103, 0.01, 1)**, Sam **(100, 3.03, 0)** — after the 0.3 s blend into the rest placement; the door gap of a
real party wall is checked in the orders world (OrderCheck R7). Rex → (−70, 60), Lia → (46.8, 0), frames of 0.25 s:

| frame | Rex | Lia |
|---|---|---|
| F1 | 10 > 6 → run 3.5·0.25 = 0.875 → **−79.125** | swim 1.5·0.25 = 0.375 (no run on `swim`) → **40.375**, root max(0.35, 1.5) = 1.5, **breast-stroke**, drop 0.35, ghost 1.5 |
| F2–F4 | 9.125, 8.25, 7.375 > 6 → run → −78.25, −77.375, −76.5 | 0.375 each |
| F5 | 6.5 > 6 → run → **−75.625** | |
| F6 | 5.625 ≤ 6 → **walk** 0.375 → **−75.25** | |
| F18 | | 18·0.375 → **46.75** |
| F19 | | the rest 0.05 ≤ `MoveEpsM` 0.05 → no step: she **stands at 46.75** |
| F20 | 14 walks of 0.375 after F6 (5.25 / 0.375 = 14) → **−70** | |

(Walk 1.5 m/s and run 3.5 m/s since 2026-12-17; at 1.4 / 2.52 Rex ran until F7, Lia arrived on 46.8 at F20 and Rex at
F23.) Clips: Rex walks `mob1-walk` from F6. After both room walks: everyone stands; Lia treads water again (drop 1.3), her
root stays at max(0 + 1.3, 1.5) = **1.5**.

## Bridges world (`bridges/`, Task 31, `Check/BridgeCheck.cs`, `--check bridges`)

Three figures on the walk world's flat grass (height 0 everywhere, no water there), 10 m apart — farther than the
neighbour radius 4.5 m, so nobody faces anybody: Mia (Test3_mia.glb, not normalised, 1.70 m → scale 1.70 / raw),
Bea and Rae (Soldier.glb, 1.70 m). The listing's transition table (`transition_clips`, resolved kinds):

| from | to | bridge | accel |
|---|---|---|---|
| `sitting-at-the-table` | `*` | `get-up-chair` | 0 (holds) |
| `laying` | `*` | `get-up-bed` | 0 (holds) |
| `idle` | `walk` | `start-walk` | 0.5 (ramps) |

`get-up-chair` / `get-up-bed` carry `root_motion.mode = foot_lock` with the sidecars' `travel_m` (0.035, 0.553) and
(−0.574, −0.086); `start-walk` carries none. `run` (plan E7 Task 3) is listed for the gait-speed measurement of
`--check clips` C9 (`native/tests/Derivations/gait_speed.md` [d]); Test3_mia fits it, Soldier's embedded `Run` take
wins that kind (the check probes the library clip on Soldier's rig instead). Nobody here runs: Rae walks (4 ≤ 6).

**Poll 1** (`worldmap.json`): Mia at (−60, 0, 30) sitting, Bea at (−50, 0, 30) lying, Rae at (−40, 0, 30) standing
(`idle`, the standing pose). One 0.1 s frame turns everybody to the default target yaw π (the browser's
`targetYaw = Math.PI`): the ease is `rot + d · min(1, 0.1 · 10)` = the target exactly. Then 30 frames of 1/30 s.
Bea lies IN A BED: the room placement puts a lying root on the bed surface, which a free placement cannot express,
so the check puts her root on a 0.40 m bed in the frame before poll 2.

**Poll 2** (`worldmap_poll2.json`) — the server's stand points, `room_stand.bridge_stand_point` = seat + `travel_m ×
height / ref_height_m` (ref 2.011 m, ratio r = 1.70 / 2.011 = 0.845351), turned by the facing π (`toWorld(x, z, π) =
(−x, −z)`):

- Mia: (−60, 30) + (−0.035 r, −0.553 r) = (−60.029587, 29.532521);
- Bea: (−50, 30) + (0.574 r, 0.086 r) = (−49.514769, 30.072700);
- Rae: 4 m north, (−40, 34) — 4 ≤ 6, so she walks (no run).

Frames of 1/30 s from here (frame k = clip time k/30 of a bridge that opened on F1):

- **B1** the fit per rig (`relockRootPaths`): both bridges carry a travel, a lift and a turn; the chair's
  |ψ_end| ≤ 8°, the bed's ψ_end in [−115°, −98°] (smoke_bridge_root.mjs [B13]: measured −4.78 / −4.46 and
  −105.83 / −105.55 on Test3_mia / Soldier).
- **B2** F1: Mia's goal is 0.47 m away, so she would walk — `paceLimitFor(walk)` asks the rule that switching WOULD
  open (sitting-at-the-table → * = get-up-chair, accel 0): `bridgePace(0, 0) = 0`, no step; the clip opens the bridge,
  which holds the facing and the height. Bea: `rootYBefore − goalY = 0.40 − 0` is handed to the lift
  (`beginBridgeLift(0.40)`), the root goes onto the floor (0); her lift is 0.40 until the ramp, which starts
  `LIFT_RAMP_S` = 0.6 s before her first contact (≥ 0.25 s), i.e. after F1.
- **B3** Mia's root stays on the seat on every bridge frame; get-up-chair runs its whole clip (4.767 s); the planted
  feet measured on the RENDERED bones (the check's own contact detection, the importer's bands, frames ≥ 0.30 s):
  ≤ 1.5 cm for both bridges ([6]; the browser measures 0.58 cm on Test3_mia's chair and 1.30 cm on Soldier's bed).
- **B4** the hand-over in a 0 s frame (`takeTravel` + the owner's root moved by it): the rendered feet move ≤ 1 cm
  ([7]); the root keeps base + ψ_end (π + ψ_end, 1e-6); the body is back on its base.
- **B5** standSettle: the root lands within `STAND_ADOPT_M` = 0.25 m of the server's stand point (browser [B10] on
  Test3_mia's chair: 9.6 cm) and keeps the spot — no step in the next 15 frames.
- **B6** the lift's end: `endLift × baseScale` (1e-6), and with it the last frame's lowest foot point stands on the
  rig's rest floor (± 0.1 cm: `endLift = restFloor − lowest` by definition). The chair's end as RENDERED, lift
  included: per side the lowest of Foot / ToeBase / Toe_End over the rest floor, median from 3.5 s, within ± 1 cm.
  (Until 2026-12-25 without the lift, the browser's [B17]. Test3_mia's legs lean 8.4° against its hips, so leg stance
  stands them upright since 079d61033: without the lift the right ball went from −0.94 to −1.25 cm, with it, as drawn,
  from about −2.1 to −0.7 cm.)
- **B7** Rae: step k = min(4, 1.5 / 30) · pace_k (`WALK_SPEED` 1.5 since 2026-12-17; 1.4 from 2026-12-10, F1 then 0.00093333 m;
  3.4 before, F1 then 0.0022667 m). F1: `paceLimitFor(walk)` = `bridgePace(0.5, 0)` = 0.02 (the ramp's floor) → 0.001 m. The bridge opens on F1 at the clock of F1, so on frame k ≥ 2 it has run (k − 1)/30 s:
  pace_k = max(0.02, min(1, 0.5 · (k − 1)/30)) = 0.02 (F2: 0.0167 < 0.02), 0.0333, 0.05, 0.0667, 0.0833, 0.1, 0.1167,
  0.1333, 0.15 (F3 … F10); steps 1.5/30 × those. A ramping bridge keeps the facing (`holdsFacing` false) and has no
  travel.
- **B8** the deadline: the gate opens at start + length + 0.5 s (start = the clock of F1) even if the clip's end never
  came — still closed 1 µs before, open 1 µs after.

## Pairs world (`pairs/`, Task 32, `Check/PairCheck.cs`, `--check pairs`)

Ground from `fixtures/` (tile (0, 0): **g(x, z) = x/32 + z/64**), the inn of "Placement world" (pin (64, 128), yaw
90° → tileToWorld(lx, lz) = (64 + lz, ·, 128 − lx); datum 4; bench1 re-derived to **4.096875**, its slots tile (−3, ∓1)
→ world (63, 131) / (65, 131), centre (64, 131); the loft declared 3.02 → floor 7.02, stand **7.03**). The check snaps
the inn's fade to 1. Models: role a → Test3_mia (raw height 2 m), role b → Soldier, 1.70 m each.

**The halves' root paths** (Godot's FBX import is in metres; the browser's FBXLoader reads the same file in
centimetres): the hips' rest x of the handshake halves is ∓0.366742 (constant: Godot drops the curve, the node default
is the one key), of the hug ∓0.211896, of `comforting__b` +0.3 — the sidecars' `anchor_xz_m` (−0.367 / +0.367,
−0.212 / +0.212, +0.300; 3 decimals), z = 0. `comforting__a` is not listed.

**Box** (`low_box.glb`, written by `native/tools/box_glb.py`: one box, x 0.1…0.5, y −0.3…0.55, z −0.2…0, no rig, served as
`rig: "none"`): raw height 0.85 → scale 1.70 / 0.85 = **2**; the anchoring offset = −(centre_x, min_y, centre_z) · 2 =
**(−0.6, 0.6, 0.2)**: in the root frame the body's box is x −0.4…0.4, y **0**…1.70, z −0.2…0.2. Before, its bottom
stood 0.6 m under the root. Test3_mia's skinned bind box spans y −1…1 (raw 2 m, scale 0.85) → body lifted **0.85 m**.

Frames of 1/30 s. The anchor formula (§ A8a): x = ax + rx·cos(yaw) + rz·sin(yaw), z = az − rx·sin(yaw) + rz·cos(yaw).

**The clip clock is the order's** (plan E5 decision 12): every row with a pair carries its `order` (kind `pair`,
status `active`, `scene` + `pair` blocks; roots `motion_now` and `order_seq` on every file); the rows'
`interaction` is the play state only (no `elapsed_s`/`clip_s`/`rate`/`tempo`, no row `finale`). An active order
accepted at client time t starts at clip_s + (motion_now − clip_at_motion_s) · tempo; the fixture's clip_s 0 @ clip_at =
`motion_now` gives **0** at the accept (frame 0). Every half of an order reads its ONE clock; no poll moves it.

**Poll 1** (`worldmap.json`, `motion_now` 1000), then 30 frames:

| figure | row / order | expectation |
|---|---|---|
| Ann Hand (a) | `ord-hs1` revision 1 (Ann only): handshake `hs1`, anchor (20, 40), yaw −π/2 (c 0, s −1), tempo 1, one-shot 3.533 | (20, g, 40 + rx) = (20, **1.244270**, 39.633258); clock 30/30 = **1.0**; the player one frame ahead (seek, then advance) **1.0333** |
| Ben Hand (b) | not in the order yet, pos (20, 41) | his point (20, g = 1.265625, 41), `idle` |
| Cy Seat (a) / Dee Seat (b) | `ord-hug1`: hug on place `bench1`, anchor (64, 131), yaw 0, **tempo 0.5**, loop 4.033 | (64 ∓ 0.211896, **4.096875**, 131) — slot 0, not the hall floor; ONE clock, 1 s · 0.5 = **0.5**, players 0.5 + 1/60 both |
| Gil Loft | room r-loft, `sitting-at-the-table` | sits |
| Eve Solo (a) / Fay Solo (b) | `ord-cf1` comforting, anchor (30.5, 40), yaw 0, Eve's half missing | Eve on her own point (30, g = 1.5625, 40) with `idle`; Fay (30.8, g = 1.5875, 40) with `comforting__b` |
| Box Low | free (40, 40) | root (40, g = 1.875, 40), body bottom on it |

**Poll 2** (`motion_now` 1001): `ord-hs1` revision 2 names Ann AND Ben (Q3b, a late joiner); `ord-hug1` revision 1 again
with clip_s 0.5 (Q3c); Gil's activity "" (stand). One frame:
- Ann's clock runs on: **31/30**; Ben joins the same clock object: **31/30** too; both players in phase (Δ 0). Task 84
  blends Ben from z=41 toward 40+0.366742: at 1/30 s, u=1/12 and smoothstep=17/864, so z=41+(0.366742−1)·17/864
  (about 40.98754), y=g(20,z). After .4 real seconds he reaches the current clip root.
- Cy/Dee: the repeated revision is not read (no snap): (31/30) · 0.5, still in lockstep.
- Gil opens get-up-chair (sitting-at-the-table → *); 15 more frames: still bridging (4.767 s clip).

**Poll 3** (`motion_now` 1001.533, frame 46): Gil and Hal: `ord-hs2` (start value 0), anchor (64, 128) yaw 0, place
none, in the loft; Ann's clock 47/30 next frame. One frame:
- Gil: the bridge ENDS (not bridging, no held height), `greeting-handshake__a` plays; Gil (64 − 0.366742, **7.03**,
  128), Hal (64 + 0.366742, 7.03, 128) are the targets — the room rung, not ground g(64, 128)=4.
  Their first frame is each rendered adoption point plus 17/864 of its target delta. Twelve more frames finish
  the .4 s blend; no bridge travel remains held (offset ≤ 1e-12).

**Freeze** (Q4) at frame 59: `game_rate` 0 for 12 frames: players, clocks (hug 59/30 · 0.5, handshake 59/30) and roots
unchanged; the thaw's first frame reads 60/30 · 0.5 — no jump.

**Lockstep and one-shot end** (Q3, Q7): 60 more frames = 120 unfrozen frames: Ann and Ben read 120/30 · 1 = **4.0**, Cy
and Dee 120/30 · 0.5 = **2.0** (± ClipTol); 4.0 > 3.533: the handshake's phase is clamped, the player holds its end
(**3.5333**), Ann and Ben alike.

**Task 84 entry and feedback**: a first-sighted pair (`ord-task84-first`) at age zero retains its placed root. After Q9,
Ann gets a new order `ord-task84` (pair `task84-frozen`, clip_s 0 @ `motion_now`) in a frozen world, from (10,2,30),
yaw 0, toward the handshake anchor (20,40), yaw −π/2. At .2 real seconds weight=.5: (15,(2+g(20,40+rx))/2,(30+40+rx)/2),
yaw −π/4; the clip clock stays 0. The reseek is a NEW order `ord-task84b` of the same pair id (so the blend runs on),
active with clip_s 10 @ `motion_now` (start value **10**) and anchor x=24, the world thawed: halfway x=17, no blend
restart; at .4 s she reaches x=24. Its revision 2 with anchor x=28 applies directly; revision 3 sets `scene.tempo` 0.5
(T4): twelve frames add 12/30 · 0.5 = 0.2, the player runs at speed 0.5. Box Low is made the own avatar for visual
invite tests: turn toward Ben, retain it over 20 idle seconds, restore on refusal, and let steering win over a late
refusal. The prop-action check also sends actual HUD begin/keep/rollback commands to an arrived B1 seat owner and
checks that its private playback keeps the preview.

**Task 96 finale** (`pairs/worldmap_finale.json`, `motion_now` 2000): fresh Cy/Dee loop the handshake in `ord-f96`
(clip_s 0.5 @ 2000: start value **0.5**) on bench1. Only Cy has a finale in `scene.finales`: `greeting-hug`, role a,
duration 1.033, started 2000 (age 0). Both finale clocks start at zero; .5 + frozen .5 + .5 + .04 ends the pair finale,
while the clock underneath reaches 0.5 + .5 (1.0, held while frozen) + .5 + .04 = **1.54**. Cy's finale root is
**(63.788104, 4.096875, 131)**, using hug root −.211896 rather than handshake root −.366742; Dee retains her handshake
half. Gil sits at bench1 slot 0 in a solo scene order `ord-gil96` (prop_action, `sitting-at-the-table`) with the solo
finale `idle` (duration 1.333); .3 more seconds ends it and restores the place pose directly. Revisions of `ord-f96`
cover a new id for the same clip (from 0), a revision without the entry (the local finale plays on), `lazy-96` started
0.9 s ago (< 1.033: deferred fitting from frame zero), missing pair/solo clips, and the revision `ended`: finale and both
halves go in that frame, the solo scene stays, and after the release blend (0.4 s) Cy plays her row's clip.
Only fixture clips are used; they demonstrate protocol playback without requiring any additional asset pack.
The prop-action checks cover the private arrived avatar: solo returns to its authored held pose, and a
synthetic pair half with root (.25,.5) uses its private anchor height .129, plays once, then loops again.

**Task 112 alternatives** (`pairs/worldmap_alt.json`, `motion_now` 3000, Q112): the listing's `alt_clips` adds
`greeting-hug__a~wave`, explicitly mapped to the existing hug role-a FBX as an offline alias;
no additional published animation asset is required. In `ord-alt-112` Cy's actor requests `wave`, Dee's an absent
`missing` alt and plays role b's base. Start value .5 plus .5 frame seconds: both clocks read **1**;
the hug roots remain **(63.788104, 4.096875, 131)** and **(64.211896, 4.096875, 131)**.
The check also removes the alt from one rig's available actions, removes its root, then removes only
the base root to prove fallback and actual-clip root lookup without changing the anchor or entry blend.
A new handshake order `ord-alt-finale-112` (clip_s 1 @ 3000: start value **1.0**) gives each participant a 1.033-second
hug finale in its `scene.finales`: Cy plays the alt, Dee falls back, both start at zero, and .5 + .54 ends them while
action time reaches 1.0 + 1.04 = **2.04**. Cy returns to handshake root **(63.633258, 4.096875, 131)**. A comforting order
for Cy alone (role a: neither alt nor base) leaves ordinary placement, despite role b's available root.

**Q8 loop flag per figure** (Task 35): Ann and Hal both wear Test3_mia, so their players bind the SAME
`greeting-hug__a` Animation; the listing calls the hug a cycle (`loop` absent → Linear), length **4.0333 s**. Called
directly (no manager tick, which would put their handshakes back): Hal `playPair(hug, 0.2, loop: false)`, then Ann
`playPair(hug, 0.2, loop: true)` — the order in which the old code's last write (Linear) made BOTH loop. Now the shared
Animation stays Linear, Hal plays his own twin `loop/greeting-hug__a` (LoopMode None, every key bit for bit the
shared one's), Ann the shared clip. ⌈(4.0333 + 0.5) · 30⌉ = 136 frames of 1/30 s: Hal holds the last frame
(**4.0333**), Ann has wrapped: (0.2 + 136/30) mod 4.0333 = 4.7333 − 4.0333 = **0.7**.

**Q9 clip memory** (Task 35, ruling P3-R11): every library clip of Ann's template is retargeted twice — through the
one-call key writer and key by key — and compared track by track, key by key: time bits, transition and value bits all
equal (41 718 keys, 477 tracks); freed, the one-call set gives back less static memory (1352 KiB against 1573 KiB on
this machine — the key-by-key vectors carry the 1.5× growth's spare slots). Then Ann's model is fitted again at
1.50 m (its own template: the height is in the key): of its 11 actions 10 play the very same Animation objects as her
1.70 m template (identical content → shared), and the one that does not is the root-motion bridge `get-up-chair`,
re-locked at the new scale.

## Secondary motion (`secondary/chain.glb`, Task 33, `Check/SecondaryCheck.cs`, `--check secondary`)

`chain.glb` is written by `python3 native/tools/chain_glb.py native/fixtures/secondary/chain.glb`: one skin over
`Root (0,0,0)` → `anchor (0,0,0)` → `c1 (0,0,0)` → `c2 (0,−1,0)` (the chain of `shared/test-vectors/secondary_chain.json`)
and `Root` → `mixamorig:Spine1 (0,0,0)` → `mixamorig:Spine2 (0,1,0)` → `B (0,1,1)` (the rig of
`scripts/smoke_extension_rig_anchor_blend.mjs`), all bind rotations identity. c1 carries the ring (±0.1, −0.5, 0) /
(0, −0.5, ±0.1), c2 the same ring at y −1.5, B one triangle at (0, 1, 1.5). B's node extras:
`{"anchor_blend": {"mixamorig:Spine1": .5, "mixamorig:Spine2": .5, "mixamorig:Missing": .3}}`. One plain material
(base colour, double sided). Each case imports a fresh copy as a `Figure` body at the origin, yaw 0, and steps
`Figure.UpdateFigure(dt)` + `SecondaryMotionModifier.StepNow(dt)` by hand.

- **M1** Godot 4.7 imports a joint's glTF extras as the bone meta `extras` (probed on this file: bone `B` → the
  dictionary above; the bone NAMES are sanitised to `mixamorig_Spine1`, the extras keep `mixamorig:Spine1`, both read
  the same through `BoneNames.Norm`).
- **M2** vector [C3] (girth 2, length 1.5, gravity 0, gain 0) after 400 × 1/120 s: c1's scale axis is the bone axis to
  c2 (0, −1, 0), s = 1, so the scale is girth 2 across and length 1.5 along: c1 world diag(2, 1.5, 2); c2 sits at the
  lengthened end (0, −1.5, 0). Skinned rings: half width 0.1 · 2 = 0.2, centre distance 0.5 · 1.5 = 0.75 and
  1.5 · 1.5 = 2.25. Exactly the binds of c1 and c2 are pushed (B's group is not in this payload). c1 has no shear here,
  so its nearest TRS scale is the exact (2, 1.5, 2). Normal (1, 1, 0)/√2 under M = diag(2, 1.5, 2): stock ∝ (2, 1.5, 0)
  at atan(0.75) = 36.870°, browser ∝ (0.5, 0.667, 0) at atan(4/3) = 53.130°: 16.260° apart; (M Mᵀ)⁻¹ n' reproduces the
  browser normal exactly.
- **M3** one-link group on c1 (freq 2 Hz, ζ 1, gravity 0, gain 1, max_deg 180, squash [0.1, 3]). Frame 1 (1/30 s) puts
  the particle on its target. The figure then moves 0.1 m along +x in one frame of 1/30 s: target velocity 3 m/s for
  1/30 s from rest is vector [S3] — p = 0.034222 m while the target moved 0.1, so the particle trails by
  d = 0.065778 m behind the lever end 0.5 m below c1. axis_gain 1, translate 0, s = 1: c1 turns by
  atan(d / 0.5) = 7.4946° (the soft limit's knee is 90°: linear).
- **M4** the figure moves 2.9 m in one frame: more than 2 m is a jump → reset → tilt 0 (without the reset the 90 m/s
  step trails ≈ 75.9°: the counter-probe). The next 0.1 m frame trails 7.4946° again.
- **M5** `SecondaryFrozen` (the world's `game_rate` 0): the particle rides along with its target (p += ΔT), so a further
  0.1 m step and a 1 s frozen gap (no dt > 0.25 reset while frozen) keep 7.4946°.
- **M6** `LoadedTier = Low` (far): the toggle resets and the gain is 0 — tilt 0 on every further step.
- **M7** group on B (gravity 0, gain 0): at bind B's head is (0, 1, 1). Spine2 turned 20° about +X moves B's head
  about (0, 1, 0) to (0, 1 − sin 20°, cos 20°); the blend {Spine1 .5, Spine2 .5} (Missing ignored) puts it at
  (0, (2 − sin 20°)/2, (1 + cos 20°)/2) = (0, 0.828990, 0.969846).
- **M9** with `SecondaryManual` off, three engine frames step the modifier at least twice (Skeleton3D runs it after
  the mixer in its deferred update).
- **M10** a resting figure: 64 frames of 1/64 s = 1 s = 8 beats of 0.125 s → 8 poses and 8 steps of the modifier; awake again
  both come every frame.
- **M8** information only: a demo-world figure with an extension group (54 joints), one group over
  its non-Mixamo joints with the shipped declaration's parameters, a 1 s walk at 1.5 m/s and a 1 s stop at 60 fps: the
  particles built, the corrected surfaces and the largest stock-normal error its extension binds reach.

## Animals world (`animals/`, Task 34, `Check/AnimalCheck.cs`, `--check animals`)

The FBX files are written by Blender 5.2 with the server's quadruped exporter settings
(`app/blender/scripts/quadruped_rig.py`: NLA strips as takes, no leaf bones, −Z forward / Y up, texture path
stripped):

    blender --background --factory-startup --python native/tools/animal_fbx.py -- native/fixtures/animals

(`animal_takes.fbx` ≈ 240 KB — the exporter bakes every bone's T/R/S per frame and take —, `animal_static.fbx` ≈ 41 KB,
`animal_basecolor.png` 4 × 8 px.) The tool's docstring lists the geometry; in Godot's frame (x, z, −y of Blender's,
metres — the `Rig` node carries ×100 over the file's 0.01 units; three keeps the centimetres, which the scale
`height / raw` cancels): body box x ±0.15, y 0.3…0.5, z −0.3…0.3; legs at x ±0.1, z ±0.2 (FL/FR at z +0.2), y 0…0.3;
tail z −0.4…−0.3, y 0.43…0.47. Bones: `Body` (the spine, along the body, rolled 90° — so the hips' parent frame is NOT
the world's), `Hip_{FL,FR,BL,BR}` head (±0.1, 0.3, ±0.2) → `Paw_*` head (±0.1, 0.05, ±0.2), `Tail` head (0, 0.45, −0.3);
every vertex weighs 1 on one bone. Bounding box x ±0.15, y 0…0.5, z −0.4…0.3: 0.7 ≤ 1.5 · 0.5, so the clients'
Z-up rule (`s.z > s.y · 1.5`) leaves it standing. Godot imports the bones in file order Body, Hip_FL, Paw_FL, Hip_FR,
Paw_FR, Hip_BL, Paw_BL, Hip_BR, Paw_BR, Tail (three traverses them in another order; with exactly four legs the
result does not depend on it).

**Probes (Step 0, numbers measured, the browser's by three's FBXLoader on the same file):**
- UVs: the file has body (0.375, 0.1875), legs (0.875, 0.4375), tail (0.125, 0.8125). three's FBXLoader keeps them;
  Godot's import gives (0.375, 0.8125), (0.875, 0.5625), (0.125, 0.1875) — **v → 1 − v**. The browser draws the
  texture with `flipY = false`: v = 0 is the image's top row, the texel is (⌊u·4⌋, ⌊v·8⌋ from the top). So the
  native client flips the image rows once (`FigureTemplates.FbxTexture`): Godot's v' = 1 − v then reads row ⌊v'·8⌋ of
  the flipped image = row ⌊v·8⌋ of the original.
- Takes: three sees walk, idle, sit, each 13 keys at 24 fps for every bone (33 tracks); Godot's import names them
  idle, sit, walk (alphabetical in the player), 0.5 s, keeps only the curves that differ from the node's imported
  default (walk: the 4 hips) and adds samples on its 30 fps grid (0.1, 0.2667, 0.4333 s) — on linear keys these are
  the linear values. A take whose curves are all constant arrives with NO track (probed with a variant whose idle
  holds the tail at 30°: idle empty, the tail's 30° became the bone's imported pose). Without the dropped curves
  Godot's mixer leaves the last walk value on a bone sit does not key (Hip_FL 16° measured) where three's sit puts it
  back — hence `FigureTemplates.CompleteFbxTake`.
- Texture: the FBX names `animal_basecolor.png`; Godot's FBX import looks for it next to the temporary file, fails
  and logs two errors and a warning per model (harmless — the client dresses the mesh in `texture_url` itself).

**Rex Takes** (`generic`, `animal_takes.fbx`, `clips` {walk loop, sit once}), **Spot Static** (`generic`,
`animal_static.fbx`, no takes), **Dot None** (rig `none` on a COPY URL of `animal_takes.fbx` — a template is cached
per URL), each `height_cm` 50 on its free point (−50, 30 / 40 / 50); `animation_clips.json` has no clips and the
poses standing → idle, walking → walk, running → run.

- **N1** scale 0.5 / 0.5 = 1, body height 0.5; bind anchoring (three's Figure constructor): x centre 0, z centre
  (−0.4 + 0.3)/2 = −0.05 → **(0, 0, 0.05)**, the bottom on the root (the browser's offset on the same file:
  (0, 0, 0.05)). Actions [idle, sit, walk] (no alias), idle loops (no flag), walk loops, sit once; Rex stands in idle.
  Material: roughness 0.85, metallic 0, Lambert, no received shadows, clamped, the texture as albedo. Three texture
  requests (one per URL).
- **N2** per UV group (all vertices of a group lie in their part's box): body → texel (1, 1) = **(96, 48, 200)**, legs
  (3, 3) = **(224, 112, 200)**, tail (0, 6) = **(32, 208, 200)**; without the flip the body would read (96, 208, 200)
  (the counter-probe: dropping `FlipY` fails exactly there).
- **N3** walk: Hip_FL keys 0 / +20° (frame 4 = 0.125 s) / 0 (0.25 s) / −20° (0.375 s), linear; after the 0.25 s
  crossfade, at 0.3 s every hip is 20 · (0.3 − 0.25)/0.125 = **8°** from rest (both 0.2917 and 0.3333 s are on the
  same straight segment). sit (one-shot) after 1 s: Hip_BL, Hip_BR at their last key **60°**, Hip_FL **0°** (the
  counter-probe without `CompleteFbxTake`: 16°).
- **N4** Spot and Dot (rig `none` drops the takes: `clips: rig === 'none' ? []`): static, four chains. In the root
  frame (bind offset +0.05 in z, scale 1) the feet are the paws at y 0.05 (≤ 0 + 0.25 · 0.5), the hips 0.25 higher
  (≥ 0.12 · 0.5), the tail (y 0.45) is no foot; `Body` has five child bones, so every chain stops at its hip. The
  footprint is longer in z (0.3 < 0.7) → world axis X. By z: back pair BL, BR (z −0.15), front FL, FR (z 0.25); by x
  inside each: **walk BL 0, FL π/2, BR π, FR 3π/2; trot BL = FR = 0, BR = FL = π** — the browser's findLegChains on
  three's import of the same file gives the same (Step 0). The axis is stored in the rolled spine's frame (not X
  there: the counter-probe storing the world axis fails with (0, −1, 0)) and turned back it is world X.
- **N5** Spot, walk phase 0, one 0.1 s frame walking: phase 0.7; FL swings 0.45 · sin(0.7 + π/2) = 0.344179 rad
  (19.720°), BL 0.45 · sin 0.7 = 0.289898, BR −0.289898, FR −0.344179; the body rises |sin 0.7| · 0.02 · 0.5 =
  0.00644218. A swing s about world X turns the paw's 0.25 m shank: paw = (x_hip, 0.3 + bob − 0.25 cos s,
  z_hip − 0.25 sin s) — FL (−0.1, 0.071104, 0.165644), BL (−0.1, 0.066874, −0.221464). Standing 0.5 s from idle phase 0:
  phase 0.8, hips at rest, bob 0.012 · sin 0.8 = 0.00860827, scale 1 + 0.006 · sin 0.4 = 1.00233651. Running 0.1 s
  from 0: phase 1.1, the diagonals BL/FR +0.45 · sin 1.1 = +0.401043 (22.978°), BR/FL −0.401043, bob |sin 1.1| · 0.01.
- **N6** the second poll moves Spot 2 m and Dot 10 m along +x; one 0.1 s NPC frame: Spot walks 1.5 · 0.1 = 0.15 m
  (≤ 6 m: no run; `WALK_SPEED` 1.5 m/s since 2026-12-17; 1.4 from 2026-12-10, 3.4 before), gait walk, phase 0.7 (the gait
  phase runs at a fixed 7 rad/s, not with the pace), Hip_FL 19.720°; Dot runs 3.5 · 0.1 = 0.35 m (`NpcWalk.RunSpeed`;
  1.4 · 1.8 · 0.1 = 0.252 before 2026-12-17), gait run, phase 1.1,
  Hip_FL 22.978°.

## Nav world (`nav/`, E2, `Check/NavCheck.cs`, `--check nav`)

The client navmesh of plan E2 (docs/superpowers/plans/2026-11-25-client-ausfuehrung-e2.md). Task 1 ships the scene
`nav/scene_loc-nav.json` (signature `"nav-house"`) and the Godot-free source `AnimaNative.Nav.NavSource`
(`tests/NavSourceTests.cs`). Task 3 adds the world around it — `worldmap.json` (only `loc-nav` at (100, 0), yaw 0, and
the avatar "Nia Nav" in `r-a` at (97, −1)), `locations.json`, `model3d.json` (`{"Nia Nav": null}`) and copies of
`walk/`'s `heightfield.json` (flat 0), `terrain.json` and `urls.json`; Task 6 adds `pos_answers.json` (scenarios `nav-up`,
`nav-up-rejected`, see the table).
The derivations below hold for all tasks.

Location `loc-nav` "Navhaus" at world (100, 0), yaw 0, flat height field 0 → datum 0,
`TileToWorld(lx, lz, ly) = (100 + lx, ly, lz)`. `storey_m` 3, `levels` 0 / 1 at `floor_y` 0 / 3, `boundary` x −6…6,
z −7…4 (a 3 m deep yard south of W1). Avatar "Nia Nav" in `r-a` at world (97, −1).

| Part | Tile data | World |
|---|---|---|
| Rooms | `r-a` (0, x −6…0), `r-b` (0, x 0…6), `r-up` (1, x 0…6); `floor_plan` for `r-a`, `r-b` | |
| Walls storey 0 (t 0.2, h 3) | W1a (−6,−4)→(−3.45,−4), W1b (−2.55,−4)→(6,−4), W2 (−6,4)→(6,4), W3 (−6,−4)→(−6,4), W4 (6,−4)→(6,4), W5 (0,−4)→(0,1.55), W6 (0,2.45)→(0,4) | |
| Door D0 (index 0) | `at_world` (0, 2), `along` (0, 1), width 0.9, rooms [r-a, r-b], inside | |
| Door D1 (index 1) | `at_world` (−3, −4), `along` (1, 0), width 0.9, rooms [r-a], outside (`OutwardNormal` (0, −1)) | centre (97, −4) |
| Room entry | `pos_answers.json` scenarios `nav-up` (`POST /play/enter-room` `{room_id: r-up}` → 200, response body after the pattern of `fixtures/embody/pos_answers.json` "enter-room") and `nav-up-rejected` (the same request → 409) | |
| Plate storey 1 | `r-up`, outline x 0…6, z −4…4, `top_y` 3.0, hole x 1.5…4.0, z −3.8…−2.8 | |
| Walls storey 1 (t 0.2, `base_y` 3, h 2.8) | (0,−4)→(6,−4), (6,−4)→(6,4), (0,4)→(6,4), (0,−4)→(0,4) | |
| Stairs id 1 | `at` (1.5, −3.3), `dir_deg` 90, run 2.5, rise 3, 10 steps, width 1, `foot` (1.0, 0.0, −3.3), `head` (4.5, 3.0, −3.3), footprint x 1.5…4.0, z −3.8…−2.8; a `stair_tread` extra with `stair: 1` | foot (101, 0, −3.3), head (104.5, 3, −3.3) |
| Lift | `elevator_pad` storey 0 centre (5.2, 0.0, 3.2) size (1, 0.1, 1); storey 1 centre (5.2, 3.0, 3.2); `elevator_shaft` | stops (105.2, 0.05, 3.2), (105.2, 3.05, 3.2) |
| Armchair (placeholder) | `r-a`, anchor (−3, −2), w 0.8 d 0.8 h 0.9, `bottom_y` 0 | box x 96.6…97.4, y 0…0.9, z −2.4…−1.6 |
| Bed (placeholder) | `r-b`, anchor (4, 1.5), w 1.4 d 2.0 h 0.5 | box x 103.3…104.7, y 0…0.5, z 0.5…2.5 |
| Rug (placeholder) | `r-a`, anchor (−3, 2), w 2 d 1.5 h 0.02 | box x 96…98, y 0…0.02, z 1.25…2.75 |

Model specs after the pattern of the placeholders in `fixtures/storeys/scene_loc-tower.json` (`role "prop"`, `placeholder_dims`,
`fix_euler` 0, `yaw_deg` 0, `measure "xyz"`, `max_m` = the largest side, `anchor`, `bottom_y`, `level`, `room_id`).

**Derived values (r = 0.25; the polygon bake is exact, the 0.05 cell grid hits every number):**

- Eroded rooms: `r-a` x 94.35…99.65 (W3 face −5.9 + r → −5.65; W5 face −0.1 − r → −0.35), z −3.65…3.65; `r-b` x
  100.35…105.65; loft x 100.35…105.65, z −3.65…3.65 without the hole zone x 101.25…104.25, z ≤ −2.55.
- Walkable area storey 0 (decision 7): `boundary` + 0.30 outwards = world x 93.7…106.3, z −7.3…4.3. Yard eroded:
  x 93.95…106.05 (−6.3 + r = −6.05, 6.3 − r = 6.05; review measurement 93.953…106.047), z −7.05 (−7.3 + r) … −4.35 (W1
  outer face −4.1 − r). The strips outside W2/W3/W4 (0.2 m between the wall face and the pushed-out edge) vanish in the
  erosion. Yard height: terrain 0 (`FollowGround`, flat).
- Thresholds are hourglasses (fix plan "Kollision im nativen Client", step 2): the NECK ± (w/2 − r) = ± 0.2 along the
  wall and ± t/2 = ± 0.1 across it, and on each side a FUNNEL, the trapezoid from the wall face (± 0.2 along) out to the
  storey edge t/2 + r = 0.35 off the wall line (± w/2 = ± 0.45 along); its slanted sides run at 45°.
- Seal D1: x 96.55…97.45, z −4.1…−3.9. Threshold T1: neck x 96.8…97.2, z −4.1…−3.9; funnels (96.55, −4.35) (97.45, −4.35)
  (97.2, −4.1) (96.8, −4.1) and (96.8, −3.9) (97.2, −3.9) (97.45, −3.65) (96.55, −3.65); outside, `OuterPoint` (97, −4.35)
  = centre + (0, −1)·0.35; welded to `r-a` (edge z −3.65) and the yard (edge z −4.35).
- Seal D0: x 99.9…100.1, z 1.55…2.45. Threshold T0: neck x 99.9…100.1, z 1.8…2.2; funnels (99.65, 1.55) (99.9, 1.8)
  (99.9, 2.2) (99.65, 2.45) in `r-a` and (100.1, 1.8) (100.35, 1.55) (100.35, 2.45) (100.1, 2.2) in `r-b`; y 0. The
  funnel stays inside what the wall collision allows (`Collide`: wall lines, free ends eased 0.12 → W5 ends at z 1.43,
  W6 starts at 2.57): its outer corner (99.65, 2.45) is √(0.35² + 0.12²) = 0.37 from (100, 2.57), the slanted side
  (99.65, 2.45)–(99.9, 2.2) 0.33 from it — both above r 0.25.
- Armchair eroded: x 96.35…97.65, z −2.65…−1.35 (corners rounded depending on the join — no path assumption touches
  them). Bed eroded: x 103.05…104.95, z 0.25…2.75. Rug: no obstacle (0.02 ≤ 0.25).
- Links: stairs owner 65536 = `(1 << 16) | 0`, start (101, 0, −3.3), end (104.5, 3, −3.3), both on the mesh (distance 0),
  costs enter 0 / travel 1. Lift owner 131200 = `(2 << 16) | 128`, start (105.2, 0.05, 3.2), end (105.2, 3.05, 3.2),
  `enter_cost` 20, `travel_cost` 10. In a path only the **entry point** carries the owner; path points lie on the mesh
  (lift bottom (105.2, 0.0, 3.2), top (105.2, 3.0, 3.2)).
- **P1** (97, 0, −1) → (103, 0, −1): through T0 over the neck corners (99.9, 0, 1.8) and (100.1, 0, 1.8); the line
  (97, −1) → (99.9, 1.8) passes the funnel corner (99.65, 1.55) at z −1 + 2.65·2.8/2.9 = 1.5586 > 1.55 (mirror image on
  the `r-b` side); length 2·√(2.9² + 2.8²) + 0.2 = 2·4.031129 + 0.2 = **8.262258** (measured 8.262; before the funnel
  8.410382 over the old threshold corners (99.65, 1.8) / (100.35, 1.8)).
- **P2** (97, 0, −1) → loft (104, 3, 2): (99.9, 1.8) [4.031129] → (100.1, 1.8) [0.2] → the `r-b` funnel corner
  (100.35, 1.55) [√(0.25² + 0.25²) = 0.353553; needed: the straight line (100.1, 1.8) → (101, −3.3) is at z 1.8 − 0.25·5.1/0.9
  … x 100.144 at z 1.55, inside the wall's erosion] → stair foot (101, −3.3) [√(0.65² + 4.85²) = 4.893363] → link
  [√(3.5² + 3²) = 4.609772] → (104, 2) [√(0.5² + 5.3²) = 5.323533; does not cross the hole zone: at z −2.55,
  x = 104.5 − 0.5·0.75/5.3 = 104.4292 > 104.25]; length **19.411350** (measured 19.412), exactly one point with owner ≠ 0,
  owner 65536. The way back (104, 3, 2) → (97, 0, −1) has the same length over the stairs.
- **P3** = P2 with the stairs disabled, over the lift: (97, −1) → (99.9, 1.8) [4.031129] → bed corner (103.05, 2.75)
  [√(3.15² + 0.95²) = 3.290137; at x 100.1, z = 1.8 + 0.2·0.95/3.15 = 1.8603 ∈ the neck 1.8…2.2, at x 100.35 z 1.9357
  inside the funnel's ± 0.45] → lift bottom (105.2, 0, 3.2) [√(2.15² + 0.45²) = 2.196588; at x 104.95, z = 3.148 > 2.75,
  clear of the bed] → link [3] → (104, 3, 2) [√(1.2² + 1.2²) = 1.697056]; length **14.214910** (measured 14.215). **Why P2
  still takes the stairs:** the cost over the lift ≥ (14.214910 − 3) + 3·10 = 41.21 (without `enter_cost`, which 4.7.2
  does not reliably count in the choice) > 19.41 over the stairs (travel 1). With only `enter_cost` 20, P2 forwards
  took the lift when measured (14.279, before the funnel).
- **Probes `MapGetClosestPoint`**: (100.05, 0, 0) in W5 → (100.35, 0, 0) (0.30 to `r-b` against 0.40 to `r-a`);
  (97, 0, −1.5) at the armchair's edge → (97, 0, −1.35); (97, 0, 2) on the rug → unchanged; (100, 0, 2) in the door →
  unchanged; (97, 0, −5.5) in the yard → unchanged; (97, 0, −7.2) beyond the yard → (97, 0, −7.05).
- **Armchair access** (server rule: box edge + `ACCESS_BODY_R_M` 0.15): (97, 0, −1.45) → gap to the mesh 0.10 ≤ 0.4; the
  straight last piece (97, −1.35)→(97, −1.45) crosses no wall.

**What `NavSource.Build` makes of it (Task 1, `tests/NavSourceTests.cs`, frame (100, 0, 0) yaw 0, the three boxes above):**

- Storey 0: 3 floors — the pushed-out boundary (bounds x 93.7…106.3, z −7.3…4.3), the two `floor_plan` rooms (also the
  two hulls) — at y 0, `FollowGround`. Storey 1: one floor (the plate) with its one hole x 101.5…104.0, z −3.8…−2.8 (no
  other plate covers it) at y 3.0 (the highest plate top), flat.
- Obstacles storey 0: 7 walls (W1a, W1b, W2–W6) + 2 seals + 2 props (armchair, bed; the rug's top 0.02 ≤ 0.25) = 11; a
  prop is passed through as its own outline (a 30° turned rectangle stays that rectangle, `PropOutlineIsPassedThrough`);
  storey 1: 4 walls. W5 = x 99.9…100.1, z −4…1.55, y 0…3 (half thickness 0.1, no end caps).
- A narrow door (D0 at 0.45 m, W5/W6 ending at z 1.775 / 2.225): w/2 − r = −0.025 ≤ 0 → seal x 99.9…100.1,
  z 1.775…2.225, no threshold, problem `door_too_narrow` 0. Without W5/W6, D0 has no adjacent wall → open floor.
- Turned by yaw π/2 (`TileToWorld(lx, lz) = (100 + lz, ·, −lx)`): T0's neck local x −0.1…0.1, z 1.8…2.2 → world
  x 101.8…102.2, z −0.1…0.1; the whole hourglass local x −0.35…0.35, z 1.55…2.45 → world x 101.55…102.45, z −0.35…0.35.
- `NavSource.StoreyFloorY`: storey 0 → 0, storey 1 → the plate top 3, + the frame's datum (y 0.5 → 3.5).
  `NavSource.IsObstacleSpec`: role `prop`, no door, not walkable, and no window — a `window:…` prop sits in a wall that
  already blocks.
- Boundary offset rule on the L (0,0)(6,0)(6,3)(3,3)(3,6)(0,6) by 0.3: (−0.3,−0.3)(6.3,−0.3)(6.3,3.3)(3.3,3.3)(3.3,6.3)
  (−0.3,6.3); the concave corner (3,3) → (3.3,3.3) is where z = 3.3 meets x = 3.3. A notch 0.4 wide (< 2·0.3): the
  moved notch walls x = 2.9 and x = 3.1 swap sides, the moved top edges overlap on x 2.9…3.1 → refused, the ring stays
  unshifted and `boundary_offset` is reported.

**`--check nav` (Task 3, `Check/NavCheck.cs`):** the source is built straight from `scene_loc-nav.json`, frame (100, 0, 0)
yaw 0, the three boxes of the table, `NavBakeParams.Current` (r 0.25, cells 0.05 / 0.05, edge connection margin 0.1,
link connection radius 0.6, `Version` 3), terrain `groundAt` = 0; baked by `World/NavBake.cs`, mapped by `LocationNav`
(`World/NavMaps.cs`). "Ready" = the map iteration has risen past the last effective change; the check waits for it physics
frame by physics frame, at most 120 (`AwaitReady`), after the creation and after every change in N6/N7. Tolerance 0.05 m
for positions, ±0.05 for lengths — a navmesh is never compared bit for bit.

- **N0** regions: 2 storeys (levels 0, 1), 2 thresholds (doorways 0, 1), 2 links (owners 65536, 131200); the active map
  count one above its value before the bake; `MapGetLinkConnectionRadius` 0.6; on the first Ready map
  `Closest((97, 0, −1))` = (97, 0, −1) (inside eroded `r-a`, x 94.35…99.65, z −3.65…3.65, clear of the armchair's
  z ≤ −1.35 — an empty map would answer (0, 0, 0)).
- **N1** T0's funnels end at x 99.65 / 100.35 (z 1.55…2.45) and meet eroded `r-a` at x 99.65 and `r-b` at x 100.35 → 2 edge connections; T1's at z −4.35 / −3.65 meet
  `r-a` at z −3.65 and the yard at z −4.35 → 2.
- **N2** the six probes of "Probes `MapGetClosestPoint`" above. Wall probes, each 0.05 m inside a wall face (in the wall
  body, on the room side, away from doors, corners, the armchair, the bed and the stair hole), land on the eroded edge
  0.25 m off that face, the other coordinate unchanged: W1a (95, 0, −3.95) and W1b (98.5, 0, −3.95) → z −3.65 (face −3.9;
  the yard edge −4.35 is 0.40 away against 0.30); W2 (95, 0, 3.95) → z 3.65 (face 3.9; the outer strip vanished); W3
  (94.05, 0, 0) → x 94.35 (face 94.1); W4 (105.95, 0, 0) → x 105.65 (face 105.9); W5 (99.95, 0, −1) → x 99.65 (face 99.9;
  `r-b` at 100.35 is 0.40 away); W6 (100.05, 0, 3.2) → x 100.35 (face 100.1); storey 1 at y 3: south (105, 3, −3.95) →
  z −3.65, east (105.95, 3, 0) → x 105.65, north (103, 3, 3.95) → z 3.65, west (100.05, 3, 0) → x 100.35. The largest
  |offset − 0.25| is logged as `[check-nav] edge_error max=<m>` and must stay ≤ 0.05.
- **N3** both ends of each link within 0.6 of their closest mesh point (stairs (101, 0, −3.3) / (104.5, 3, −3.3) lie on the
  mesh, distance 0; the lift stops (105.2, 0.05 | 3.05, 3.2) are 0.05 above their floors); a link farther off would be
  silently dead. Armchair access (97, 0, −1.45) → closest (97, 0, −1.35), gap 0.10 ≤ 0.4; the piece between them crosses no
  `Collide.WallSegments(scene, 0, (100, 0))` segment.
- **N4** P1 length 8.262258 ± 0.05 with the points (99.9, 0, 1.8) and (100.1, 0, 1.8), no link point.
- **N5** P2 length 19.411350 ± 0.05, exactly one point with owner ≠ 0, owner 65536, last point (104, 3, 2); the way back
  (104, 3, 2) → (97, 0, −1) is 19.411350 ± 0.05 over owner 65536 as well (the link choice holds in both directions).
- **N6** `SetLinkEnabled(65536, false)` (returns true) → Ready → P2's query takes the lift: length 14.214910 ± 0.05 (P3 above,
  path length, not cost), exactly one link point, owner 131200, at the entry (105.2, 0.0, 3.2); the stairs are switched on again.
- **N7** `ApplyLocks({r-b: ""}, "r-a")` → `Locks.DoorwayLock([r-a, r-b], …, "r-a")` = "" → T0 off; T1 ([r-a], the avatar's own
  room) stays on → Ready → P1 can no longer reach `r-b` (no other way in: W1b/W4 have no opening, the stair foot is in
  `r-b`) and ends ≥ 0.5 m before (103, 0, −1) (it stops at the closest reachable point, x ≤ 99.65). `ApplyLocks(null, "r-a")` →
  P1 again 8.262258. `ApplyLocks({r-b: ""}, "r-b")` → the avatar's own room is left out → T0 stays on, returns false. Lock and
  unlock in one frame → both return true, T0 ends on and P1 is 8.262258 (the server's getters still answer the old state
  within that frame — measured; `LocationNav` compares with the state it last wrote).
- **N7b** `ApplyLocks(null, "r-a")` twice → the second returns false, `ChangedAtIteration` unchanged, `Ready` stays true (no
  wait); `SetLinkEnabled(65536, true)` on the enabled stairs → false.
- **N8** `Free()` → after two physics frames (measured: in the same frame the server still counts the old map)
  `GetProcessInfo(ActiveMaps)` is back to its value before the bake.
- **N14** (final review E2, I-1; `NavCheck.SlopeAsync`, a map of its own, not the nav world) one quad x 0…10, z 0…10 with
  y = 0.1·x (corners y 0 at x 0, y 1 at x 10) — the shape a follow-ground storey gets when the 2D bake leaves few large
  polygons over uneven terrain. Avatar at (5, 1.0, 5), f = 0.5 above the plane: `ClosestOnVertical(p, 1.5)` =
  `MapGetClosestPointToSegment((5, 2.5, 5), (5, −0.5, 5))` pierces the quad at (5, 0.5, 5) (± 0.01); `MapGetClosestPoint`
  is the 3D foot point, x shifted by g·f/(1 + g²) = 0.1·0.5/1.01 = 0.0495 > `OnMeshTolM` 0.02 (measured 0.0495 — the old 3D
  rule saw the avatar off the mesh). `NavClamp.Step` (storey 3) passes the steps to (4.9, 5), (5.1, 5), (5, 4.9), (5, 5.1)
  unchanged; at y 3.0 (2.5 above the plane, outside the band ± 1.5) neither point is on the storey's mesh and the step to
  (4.9, 5) passes too (the clamp never holds an avatar that is off its storey's mesh).
- **N16** (user report 2026-12-19; `NavCheck.FarBakeSection`, no map, bakes only) — Godot's 2D baker works in float32,
  about 0.1 mm at x ≈ −1784; a location there (yaw 176.3°, a planter at the plot's edge) baked NO polygon ("convex
  partition failed"), and the avatar was held on the only regions left, the door thresholds. The same source bakes
  around the origin at every yaw, so `NavBake` bakes each storey around its floors' bounding-box centre rounded to whole
  metres (a whole number of 0.05 m cells) and moves the result back in double.
  - **N16a** floor [(−1790.4, −575.6) … (−1779.2, −566.1)]: centre (−1784.8, −570.85) → origin (−1785, −571).
  - **N16b** the nav world (frame (100, 0), the three boxes) and the same source moved by (−1900, −600) (frame
    (−1800, −600), boxes moved alike): the bake input around the rounded origin is the same, so every storey has the
    same polygon count and every vertex, moved back, lies within 2.5e-4 m (float32 at 1900 m: 1.2e-4 per step;
    measured 0).
  - **N16c** a box over [−1000, 1000]², 0…2.5 m covers storey 0 completely: floors but no polygon → the bake throws
    "storey level 0: the bake produced no walkable polygon" (`WorldBuilder` logs `[nav] bake loc=… failed: …` and the
    location stays without navigation — the avatar walks with the wall collision instead of being trapped).

**`--check nav`, world part (Task 4, `World/WorldBuilder.Nav.cs`):** the same scene as a world — `new FixtureSource(nav/)`,
`BuildAsync(world, "Navhaus")` — so the slot turns near on the real residency path (`UpResident`, right after
`slot.Ring = Ring.Near`), which is where the bake is requested; the check never requests a bake itself. After the bake
the map is PENDING; the navigation server's `MapChanged` arms it (the current locks applied) and swaps it in once it is
ready; `MapChanged` is subscribed only while a map is pending. Physics frames run until `NavFor(slot)` is set, at most 240.
The source fingerprint is the cache key (16 entries, memory only); every bake logs
`[nav] bake loc=<id> storeys=<n> thresholds=<t> links=<l> ms=<x> cache=<hit|miss>`.

- **N9** `NavFor(slot)` set; `NavProps(slot)` = the footprints of the placeholder boxes (`PropFootprint` of their
  `BoxMesh` triangles, band 0.25…1.8): exactly two rectangles, the armchair x 96.6…97.4, z −2.4…−1.6, y 0.25…0.9 and the
  bed x 103.3…104.7, z 0.5…2.5, y 0.25…0.5, each within 0.01 m (the box edges are the grid's own ends, no raster growth);
  the rug (top 0.02) has nothing in the band and gives none; the fingerprint equals `NavSource.Build(scene, frame (100, 0, 0)
  yaw 0, PlaceInventory.Compose(scene, frame), the same measured outlines, building)` — the exact outlines, since the
  fingerprint hashes the numbers in "R" form and a float measurement is not the decimal of the table; P1 over
  `NavFor(slot)` = 8.262258 ± 0.05. Every bake also logs `[nav] props loc=<id> yaw_deg=<frame yaw> props=<n>
  aabb_m2=<Σ world AABB areas> footprint_m2=<Σ footprint areas>` (fix plan step 0; here `props=3 aabb_m2=6.44
  footprint_m2=3.44`: 0.64 + 2.8 + 3 m² of AABBs, the rug's 3 m² gone).
- **N10** a second `DeriveStands(slot)` without a change → same fingerprint → nothing baked, nothing pending, the same
  `Map` rid three physics frames later. The armchair node moved +0.5 m in x → outline x 97.1…97.9 → a new fingerprint → a
  new map once synced; two physics frames after the swap `ActiveMaps` equals its value before the move (the old map freed).
- **N12** `SetLocks({r-b: ""} in loc-nav, avatar room r-a)` → in the same frame `NavFor(slot)` is the same object
  (review N-W4); once ready T0 is off. The armchair moved back (−0.5 m) + `DeriveStands` → the first fingerprint again
  (cache hit) → the pending map is armed with the lock (T0 off: a real change, so it waits for its next `MapChanged`) and
  swapped once ready: T0 of the NEW map off, T1 on, P1 ends ≥ 0.5 m before (103, 0, −1) (as N7). `SetLocks(None)` → T0 on,
  P1 8.262258 again.
- **N17** (furniture outlines once per model, `NavCheck.ModelOutlinesAsync`) the armchair's box is replaced by a real GLB
  (`broadleaf_low.glb` at 0.9 m), two more stand at x − 1.5 (yaw 90°) and z + 4.5 (yaw 37°): the same model, scale and
  band → ONE job for the worker, which the check holds back. The meshes' triangles came with the template, so only the two
  boxes left (bed, rug) were read from the engine. While the job is held nothing is baked and the old map stands; released, a
  new map comes. Each placed outline covers what `PropFootprint.Of` gives for the engine's own world triangles
  (`Mesh.GetFaces`), both ways to one raster cell (0.05), heights to 2 mm (the shared band's tolerance is 1 mm). The box
  put back → the first fingerprint again (cache hit), `ActiveMaps` as before.
- **N18** (`NavCheck.LateFacesAsync`) `broadleaf_low.glb` loaded without its triangles first, as a world prop or an item does,
  then asked for with them — once after the load, once while it runs: the same template, one load, and as many triangles
  as the file's indices / 3, read by a worker. With a reader that throws the model stays loaded (no failure counted) with
  one log line and no triangles.
- **N11** the way down is queued first (`SetOpen(false)`, a stream view without the avatar at (400, 0): 300 m from the
  location, beyond the 180 m near hysteresis and within 560 m → far; no pin holds it), then — still near in that frame —
  the armchair moves +0.25 m and `DeriveStands` starts a bake (cache miss). The driver's down step unmounts the detail
  before that bake's result arrives: the result is dropped (`NavBakesDropped` +1). After 60 physics frames
  `slot.Nav == null`, no bake running, `NavMapChangedSubscribed == false`, `ActiveMaps` = its value before the world.
- **N13** before the build `NavMapChangedSubscribed == false`; the first map (no lock) is swapped on its FIRST
  `MapChanged` (`ApplyLocks` changes nothing → ready at iteration 1 > 0; the handler's counter is 1 when `NavFor` is
  first set), and nothing is subscribed afterwards. Back near (the full map, stream point (97, −1)) the remount is a cache
  hit (pending); the armchair moved +0.35 m starts a bake; `StopResidency` in the same frame → unsubscribed, no
  navigation; 60 physics frames later the stopped bake's result is dropped (+1 again) and `ActiveMaps` is back to its
  value before the world.
- The Task 3 part takes its `ActiveMaps` baseline two physics frames after it starts: an earlier check's world frees its
  location maps when it leaves the tree, and the server counts a freed map until its next sync.

**`--check nav`, avatar part (Task 6, `NavCheck.AvatarAsync`):** the nav world again, built and opened (`SetOpen`, fade 1),
physics frames until `NavFor(slot)` is set; then a real `FigureManager` (`GroundYAt = FigureGroundY`), `PlayerSteering` in
`r-a`, a real `AvatarRoomsController` whose clock stays 0 (the walk-in hold of 1500 ms never falls due, so the only enter-room
request is the link ride's) and `manager.AvatarLinkRide = rooms.OrderLinkRide`. One frame = `Step(dt, keys, yaw 0)` +
`manager.Tick(dt)` + `rooms.Tick()`, dt 0.25 for the keys of A2 (a walking step is 1.5·0.25 = 0.375 m; 0.35 m at 1.4, 3.4·0.25 = 0.85 m before 2026-12-10) and 1/60 for the
click walks and A7. Plan E3 Task 10: a click walk on the navigation is the avatar's local `walk` order
(`FigureManager.StartClickWalk`) on the click planner's path (`ClickWalkPath`), played by its `OrderPlayer` at the avatar's
1.5 m/s = 0.025 m per frame (the order walk's clamp holds only steps well below 0.3 m, hence 1/60); it lands on every corner
and on its goal (no 0.2 m early arrival). `At(x, z)` snaps the avatar onto `PlayerFloorY`. The key `w` at yaw 0 walks
(−sin 0, −cos 0) = (0, −1), `s` walks (0, +1).

- **A0** the ground click through `Main.TryGroundWalk(builder, steering, avatar, o, d)` (the code `MainHud.PickAt` runs), ray
  o (98, 10, 5), d (0, −10, −6) of `tests/NavClickTests.cs`, avatar (97, −1). Storey view 0: plane y = datum 0 + `FloorY(0)` 0 →
  t 1 → (98, −1), inside the footprint → `WalkTo((98, −1), 0)` → on the mesh (planner case 1) → `Route` (98, −1) ± 0.01. Storey
  view 1: plane y 3 → t 0.7 → (98, 0.8), inside → `WalkTo(…, 1)`, target y 3 (storey 1 of the source): the nearest mesh point is
  the loft's eroded edge (100.35, 3, 0.8) (horizontal 2.35 < 3 to the floor below) → planner case 3 → the walk order's goal
  `steering.WalkGoal` (100.35, 3, 0.8) ± 0.05.
- **A1** `WalkTo((103, −1))` → a walk order whose plan is P1: length 8.262 ± 0.05, corners include the neck corners
  (99.9, 1.8) and (100.1, 1.8) (± 0.05; the polygon path also has edge points between them), `Route` = (103, −1) (the end goal, review W5).
  8.262 m at 1.5 m/s = 5.508 s: the frame that lands on the goal is ⌈5.508·60⌉ = ⌈330.48⌉ = **331** (± 6 frames = ± 0.1 s;
  355 at 1.4 m/s, 146 at 3.4 m/s before 2026-12-10; measured 331), within 0.05 of
  (103, 0, −1); the order then ends (`WalkOrderId` null). Crossing x 100: the door opening is z 1.55…2.45 (W5 ends at 1.55, W6
  starts at 2.45); the walk lands on every corner, so it crosses on the neck segment (99.9, 1.8) → (100.1, 1.8): z **1.8** ± 0.05.
  (E2's `NavRoute` reached a corner 0.2 m early, lowest crossing 1.70.)
- **A2** keys `w` from (97, −1), 8 frames of 0.25 s: frame 1 asks (97, −1.375), 0.025 inside the eroded armchair; its nearest
  mesh point is the near edge (97, −1.35) (0.025 against 1.275 to the far edge −2.65), so the avatar lands there. Frame 2 asks
  (97, −1.725), inside the chair; its nearest mesh point is the near edge (97, −1.35) (0.375 against 0.925), where the avatar
  already stands, so it stays; so does every later frame. (At 1.4 m/s frame 1 asked the edge −1.35 itself.) (At 3.4 m/s before 2026-12-10
  the 0.85 m steps asked (97, −1.85) and then (97, −2.2), whose nearest mesh point is the FAR edge (97, −2.65) (0.45 against
  0.85): a slide longer than the step is the far side of the obstacle, refused by `PlayerSteering.ClampToNav` — a case the
  0.35 m steps no longer reach.) z never < −1.36, end z −1.35 ± 0.02. **A2b** from
  (97, −1.8) (in the eroded chair, off the mesh by 0.45) keys `s`: (97, −0.95) is on the mesh → passes → z > −1.35.
- **A3** `WalkTo((97, −1.9))` from (97, −0.5): inside the box, off the mesh → planner case 3 → goal = the nearest edge point
  (97, −1.35) (0.55 away; x 96.35 / 97.65 are 0.65, z −2.65 is 0.75) ± 0.02, arrival within 0.05 (the order walk lands on its
  goal). The plan's (97, −2) is the box
  centre, 0.65 from all four eroded edges — a tie the map decides (measured (97.65, −2)), so the click moved 0.1 m north.
- **A4** `SetLocks({r-b: ""} in loc-nav, avatar room r-a)` → T0 off (N7) → after Ready `WalkTo((103, −1))` → the path ends ≥ 0.5 short
  → no plan, start and goal inside the footprint → false; four frames later the avatar has not moved (≤ 1e-4). `LockState.None`
  → after Ready → true.
- **A5** scenario `nav-up`; `WalkTo((104, 2), level: 1)` (target y 3) → a walk order whose plan is P2 over the stairs: length
  19.411 ± 0.05, exactly one link section, owner 65536 (kind `stairs`). At the foot (within 0.4 of (101, 0, −3.3)) the order walk
  begins the avatar's ride (`AvatarRoomsController.OrderLinkRide("stairs")`): flight 0, current storey 0 (room r-a) → the head
  (104.5, 3, −3.3) on storey 1, target room `NearestRoomAt(1, …)` = r-up → one `POST /play/enter-room {room_id: r-up}` (200),
  `RoomId` r-up BEFORE the ride moves the figure (`Requested` holds it at the foot), then the NPC stair ride up the flight inside
  the order (no `VerticalRide`), then (104.5, −3.3) → (104, 2). End: the order over, within 0.05 of (104, 2) horizontally and
  0.25 of (104, `PlayerFloorY(r-up)`, 2), `RoomId` r-up. Frames: 19.411 m less the flight's climb the ride does not walk
  (√(3.5² + 3²) − 3.5 = 1.110 m) = 18.30 m / 1.5 = 12.20 s ≈ 732 frames, plus the frames of the room answer (measured 733;
  784 / 786 at 1.4 m/s, 323 / 324 at 3.4 m/s before 2026-12-10).
- **A5b** scenario `nav-up-rejected` (same request → 409): back to (97, −1), room r-a, view 0; the same click walks to the foot,
  the ride is refused (`Refused` → `link_refused`, the order aborted) → the click walk ends where it stands: `WalkOrderId`,
  `Route` and `VerticalRide` null, no order player left, y < 0.1, within 0.05 of the foot (101, 0, −3.3), room r-a; exactly one
  request.
- **A5c** (review E3 Task 10, I-1) scenario `nav-up` with the fixture's `RoomGate` set (the enter-room answer waits): the A5
  click walks to the stair foot (within `LinkArriveM` 0.4 of (101, 0, −3.3)), where the order's ride is requested
  (`PlayerSteering.LinkRiding`, room still r-a, one request). Thirty frames of key `w` (ten at 3.4 m/s before 2026-12-10):
  the order goes on, the figure holds (≤ 1e-4), and `WalkTo((97, −1))` is refused. The gate opens; with `w` held while
  `LinkRiding` (released after the ride) the walk rides the flight and ends in the loft like A5: within 0.05 of (104, 2), room
  r-up, one request (measured 703 frames counted outside the 30 held ones, A5 733 — not derived by hand; 756 / 786 at 1.4 m/s,
  324 both at 3.4 m/s).
- **A5d** the same with the walk ended during the request (`CancelRoute()`, as a correction or the end of embodiment would):
  the answer (200) arrives after the ride was aborted → `EnterLinkRoomAsync` adopts nothing; room r-a, y < 0.1, no walk.
- **A6** `PropActionDriven` → `WalkTo((97, −2))` false and four frames move nothing (the prop action's own motion path, decision 12).
- **A7** keys `w` at 1/60 from (97, −3): the step lead max(1.5/60, `MinLead` 0.15) = 0.15 m < the erosion 0.25 m. The avatar passes
  T1 (x 96.8…97.2 at z −4: it walks x 97), the yard (z < −4.4) and the yard's eroded edge −7.05 / the boundary −7 (z < −7.1:
  `FootprintAt` null, no clamp outside); no frame without movement while the key is held: 4.1 m / (1.5/60) = 164
  frames (measured 164; 176 at 1.4 m/s, 73 at 3.4 m/s before 2026-12-10).
- **A8** (final review E2, I-2; review E3 Task 10, I-2) `WalkTo((97, 6))` from (97, −1): (97, 6) lies north of W2, outside the
  footprint → planner case 2: the navmesh path to T1's outer point (97, −4.35), then straight north to (97, 6). The click's walk
  order takes the navmesh part only: `DoorOf` picks the outer point nearest to the plan's corner before the click (within
  `UnreachableM` 0.5) → order goal (97, ground, −4.35), its `ClickWalkPath` restricted to that door; `Route` stays (97, 6),
  `WalkGoal` the door point. At the door (within `HandoffM` = 0.15 + 0.2 of the order goal, no failure) the order is let go
  and the next step hands the rest to the straight walk (`Route` (97, 6), marker on, no order player). Straight north from
  (97, −4.35) leads back through T1 into `r-a`, where the eroded armchair (x 96.35…97.65, z −2.65…−1.35) makes the navmesh
  clamp of every step hold → zero progress → the 20-frame stall ends the walk at (97, −2.65) ± 0.05, never near z 6. Frames:
  the order's navmesh path around the armchair to the door is not derived by hand (≥ the straight 3.35 m → ≥ 134 frames at
  1.5/60; measured 155, the check bounds it only by its 1800-frame budget); the straight walk 1.7 m less what the NPC walk stops
  short of the clamped lead (≤ `NpcWalk.MoveEpsM` 0.05, where it stands) ≈ 1.65…1.7 m at 1.5/60 m per frame = 66…68 frames
  + 20 stall frames ≈ 86…88 (measured 86, the first frame counted with the handoff; 91 / measured 90 at 1.4/60). The stall counts a lead within
  `MoveEpsM` of the figure as no step (`PlayerSteering`, 2026-12-10): without it the parked figure would walk on the spot
  forever. (At 3.4 m/s: 30 frames + 20 = 50, measured 49 — its steps landed on the edge.)

**O1 the F9 overlay (Task 7, `NavCheck.OverlayAsync`, run in the avatar world right after the first navigation is swapped in;
`loc-nav` is the open location).** `NavOverlayVisible = true` → one `NavOverlay` node, visible, one `ArrayMesh` of three
surfaces, every vertex 0.03 m above its source:

- surface 0 (triangles, #3a7bd5 α 0.35): every polygon of the two storey region meshes as a fan, a polygon with n corners gives
  n − 2 triangles → vertex count = 3 · Σ(n − 2), Σ counted from `LocationNav.StoreyMeshes` (the baker's polygon split is not
  derived by hand; the check requires Σ > 0; measured 24);
- surface 1 (triangles): T0 and T1 are three quads each (neck and two funnels, `NavBake.ThresholdMesh`, 4 corners each) →
  6 + 6 = 12 triangles, 36 vertices,
  T0 (doorway 0) first; T0's floor y 0 → vertex y 0.03; colour #3ad57b on, #d53a3a off;
- surface 2 (lines, #e0c040): two links (stairs, lift) → 2 lines, 4 vertices; the first starts at its link's start y + 0.03.

No lock → both thresholds green. `SetLocks({r-b: ""} in loc-nav, avatar room r-a)` → T0 off (N7) → T0 red, T1 green in the frame of
`SetLocks` (the overlay reads the state last written, `LocationNav.ThresholdEnabled`, not the server's getter, which answers the
old state until the next sync); `LockState.None` → both green; `NavOverlayVisible = false` → the node is invisible.

**`--check nav`, footprint and funnel part F1–F6 (fix plan "Kollision im nativen Client", `Check/NavFootprintCheck.cs`,
`Core/Nav/PropFootprint.cs`, `tests/PropFootprintTests.cs`).** Furniture used to enter the navmesh as the WORLD AABB of the
whole model (`ModelPlacement.Measure`), and a threshold was one rectangle W − 2r wide without a funnel. Now each model's
triangles (`MeshFaces`, read with the GLB; one outline per model, scale and band, `Core/Nav/PropOutlines.cs`, then placed) are clipped to the band storey floor + 0.25 … + 1.8 and rastered in the prop's OWN horizontal
frame (the x axis of its `Yaw` node in world, i.e. after prop and location yaw) on a 0.05 m grid that starts at the band
geometry's own minimum; a cell is filled when marked (an edge point or an inside projection) or between marked cells in
its row AND its column; equal runs of neighbouring rows merge into rectangles, the last row / column ends at the geometry's
own maximum. Windows (`window:` ids) are left out (`NavSource.IsObstacleSpec`).

Unit derivations (`PropFootprintTests`, band 0.25…1.8): a box 1.6 × 0.9 × 0.75 turned 0 / ±30 / 45° about (2, 3) → ONE
rectangle with exactly the box's turned corners (± 1e-9), y 0.25…0.75, area 1.44; the one-piece L sofa (bars
x −1.3…1.3, z −1…−0.1 and x −1.3…−0.4, z −1…1, h 0.85) at 0° / 45° → every L point covered, every point more than one cell
(0.05) inside the free corner x −0.4…1.3, z −0.1…1 uncovered, its centre (0.45, 0.45) uncovered, area 3.33 … 3.33 + 0.05·(1.7
+ 1.1); a rug (y 0…0.02) and a lamp (y 1.9…2.2) → no footprint; a table (top 0.72…0.75 over 1.2 × 0.8, four 5 cm legs)
→ one 1.2 × 0.8 rectangle, y 0.25…0.75; a cabinet of four upright sides only (0.6 × 0.4, y 0…2) → its inside filled, one
rectangle of 0.24 m², y 0.25…1.8.

On baked maps (an open scene: boundary and `floor_plan` x −8…8, z −8…8, no walls, frame (0, 0, 0)), r = 0.25:

- **F1** the 1.6 × 0.9 × 0.75 box turned 30° once as the prop (yaw 30°) and once as the location (frame yaw π/6): along the
  box's own outward normals, 7 samples per edge (1/8 … 7/8 of it), the first mesh point (probed in 2.5 mm steps, "on the
  mesh" = closest point within 1 mm) is r = 0.25 off the face; accepted 0.24 … 0.35 (the probe step below; + 0.05 raster +
  0.05 bake cell above). Measured 0.245 … 0.25 both ways; with the old AABB 0.32 … 0.96 (half extents 0.8·cos 30° +
  0.45·sin 30° = 0.918 and 0.8·sin 30° + 0.45·cos 30° = 0.790 instead of 0.8 / 0.45).
- **F2** the L sofa at 0° and 45°: the centre of the free inner corner (local (0.45, 0.45), 0.55 from the seat front z −0.1 and
  0.85 from x −0.4, so 0.30 / 0.60 beyond the erosion) lies on the mesh (≤ 0.02); the seat fronts facing it (z −0.1 at
  x 0.2 … 1.2, x −0.4 at z 0.3 … 0.75, all ≥ 0.6 from the inner corner) are ≤ 0.35 off the mesh along their normals.
  Measured: on the mesh, fronts ≤ 0.303; with the old AABB (2.6 × 2.0 / its 45° box) the centre was 0.80 / 0.465 off the mesh.
- **F3** two 1 × 1 boxes (local x −1.35…−0.35 and 0.35…1.35, z −0.5…0.5) turned 30°: the gap 0.7 − 2r = 0.2 stays
  open; keys along its centre line (local x 0, from z −1.5, the `KeyWalk` below, 120 frames) reach local z ≥ 1.0 (measured
  1.5 = −1.5 + 120 · 1.5/60, the end of the 120 frames; 1.3 at 1.4 m/s); with the old AABBs (overlapping) the walk stopped at local z −0.54.
- **F4** the nav world's T0 (no furniture), `KeyWalk`: per 60 Hz frame the lead max(1.5/60, `MinLead` 0.15) along +x, then
  `Collide.ClampAgainstWalls` (r 0.25, the eased wall lines), then `PlayerSteering.ClampToNav`, then 1.5/60 m towards
  the result; start (99.0, 2 + o) for o = −0.45 … 0.45 in 0.05 steps (19 runs, 300 frames); through = x > 100.6. Off centre
  a walk now meets a funnel's 45° side and slides along it into the neck; the run is through for every |o| ≤ 0.40 — at least
  17 of 19 (measured 19 since 2026-12-10, also at 1.5 m/s since 2026-12-17; 17 at 3.4 m/s; ± 0.45 is the jamb line itself). Before: 9 of 19 (|o| ≥ 0.25 stopped at the storey edge x 99.65).
  The funnel alone is not enough: a 0.15 m lead from inside the funnel (e.g. from (99.79, 2.274)) reaches the neck's depth
  (x 99.94), whose nearest mesh point (99.94, 2.2) is 0.167 away — longer than the step, refused as "the far side of an
  obstacle"; so `ClampToNav` tries the half and the quarter step last: (99.865, 2.274) slides to (99.846, 2.255) on the
  slanted side, 0.059 ≤ 0.075. At 1.4 m/s the small steps park a walk on the funnel side right below the neck corner,
  0.021…0.028 m off the neck line (e.g. (99.9054, 1.7766), 0.0203 off the mesh — more than `OnMeshTolM` 0.02): every +x
  lead (full, half, quarter) lands about 0.023 off the neck line z 1.8, deeper than the figure (0.0234 > 0.0203 + 1e-4), and
  with dFrom > `OnMeshTolM` `NavClamp.Step`'s off-mesh branch holds it, so the walk would stop (11 of 19 before the fix; a
  figure ON the mesh there would have each lead slid onto the neck line and refused by the length guard, √(s² + d²) > s). Last, `ClampToNav` therefore takes the mesh point nearest the full step, (100.0554, 1.8), in its own direction from the
  figure, cut to the step's length 0.15 (×0.15/0.1518): (100.0536, 1.7997), 0.0003 off the mesh (≤ `OnMeshTolM` 0.02) ⇒ taken; a far-side
  point cut to the step lies inside the obstacle and is refused again (A2's case, F6b). The fallback is taken only for a
  nearest point AHEAD of the figure, (near − from)·(to − from) > 0 (review I1, F6a).
- **F5** the rug and the lamp of the unit tests have no footprint on this path either.
- **F6** `ClampToNav` (tol 0.02, eps 1e-4, length guard 1e-9) on `BandNav`, a level floor x 90…110, z −5…5 minus one
  axis-aligned band, closest point exact (no bake); a w key leads 0.15 along −z:
  - **F6a** (review I1) band x 96…98, z −3…−1.35 (an armchair's eroded band, near edge z −1.35); from (97, −1.55), 0.2 inside
    it; to (97, −1.70): full dTo 0.35 > 0.2 + eps, dFrom > tol → held; the axis parts are the step itself (dx 0); half
    (97, −1.625) dTo 0.275, quarter (97, −1.5875) dTo 0.2375 → held; last: near(to) = (97, −1.35), (near − from)·(to − from)
    = (0, 0.2)·(0, −0.15) = −0.03 ≤ 0 → not taken ⇒ **(97, −1.55)**. Without the sign rule the cut slide (97, −1.40) has
    dTo 0.05 ≤ 0.2 and was accepted — the figure walked backwards, away from the key.
  - **F6b** band x 96…98, z −1.60…−1.35; from (97, −1.35) on its near edge (dFrom 0); to (97, −1.50): full dTo
    min(0.15, 0.10) = 0.10, closest (97, −1.60) on the far side, 0.25 > 0.15 → refused; half (97, −1.425) and quarter
    (97, −1.3875) slide to (97, −1.35) = from; last: near(to) = (97, −1.60) is ahead (0.0375 > 0), cut ×0.15/0.25 →
    (97, −1.50) = to, refused again ⇒ **(97, −1.35)**.

**Embody checks on the navmesh (Task 6, review N-W3).** `EmbodyWalkCheck`, `EmbodyPositionCheck`, `EmbodyOffersCheck` and
`EmbodyRoomsCheck` now wait (physics frames, ≤ 240) until the hall's navigation is swapped in, right after the build, so every
section walks on the navmesh whatever the bake timing. Re-derived (fixture `embody/scene_loc-hall.json`: walls t 0.2, r 0.25 →
eroded edges 0.35 from a wall line):

- **W2** (5.7, 1) in r-b is off the mesh (east wall face 5.9 → edge 5.65); keys `d` at yaw π/4 push east (wall collision keeps
  x ≤ 5.75) and north. The clamp holds a step that goes deeper, then tries its axis parts (larger first, like `SlideBlocked`):
  the z part keeps x and is not deeper → the avatar slides north as before (x ≤ 5.75; the z part −1.5·dt/√2 per frame slides
  1.06 m in 1 s to z ≈ −0.06, the check asks z < 0.4; 0.99 m at 1.4 m/s; at 3.4 m/s 2.40 m against z < −0.5).
- **W6** a click behind the hall from (−3, −3.75) is now a walk order on the navmesh (plan E3 Task 10: the avatar's local walk
  order, `WalkOrderId` set) out through the outside door (planner case 2), `Route` (−3, −8). The hall's only outside door is
  the south one, outer point (3, 3.65) (`NavOutsideDoors`): the order's goal is exactly that point (review E3 Task 10, I-2);
  there the straight walk takes the rest (`Route` (−3, −8), no order player), straight back across the hall, where its gates
  hold it at the north wall's eroded edge (z −3.65, wall line −4, edge 0.35) until the 20-frame stall ends it (route and marker
  gone, z within −3.7…−3.5; it never passes the wall). The straight walk's 20-frame stall is also checked where no navigation applies: from (−3, −4.25), outside every footprint,
  the click (−3, 8) lies on the far side; the hall's north wall (wall line z = −4) now collides from outside too, and with
  body radius `Collide.BodyRadiusM` = 0.25 the centre is held at z = −4 − 0.25 = −4.25, i.e. exactly the start, so every
  frame's clamped target is the start (zero progress < `ClickMove.StallStepM` 0.01): frame 19 keeps the route, frame 20 drops
  it and the marker. (Starting at −4.1 would be pushed out 0.15 m in frame 1, which counts as progress.)
- **W "upper-floor object approach"** (−2.01, 0) at y 3.01 in r-up: on the loft mesh → case 1 → `Route` = the click, X −2.01 unchanged.
- **R5** `UseVertical` on the stairs → `WalkTo` the foot (0, −2), which lies in the party wall (x −0.1…0.1): eroded edges
  x −0.35 (r-a) and 0.35 (r-b), both 0.35 away — case 3 goal (±0.35, −2) ± 0.02 (measured (−0.352, −2), the tie's r-a side).
- **P2** (`EmbodyPositionCheck`) and **O8** (`EmbodyOffersCheck` (−2, 2)): unchanged — the refusal disc runs in `Blocked` before
  any navmesh plan, and (−2, 2) lies on the r-a mesh (case 1, goal = the click).

**`--check navcompare` (Task 5, `NavCheck.RunCompareAsync`; never part of the full `--check`):** the measurement of
decision 9. Task 5 ran it with both bake modes (docs/superpowers/measurements/2026-11-25-client-ausfuehrung-e2-navmesh.md):
the polygon bake passed N4–N7b with a largest N2 wall-probe edge error of 0.0016 m; the voxel (Recast) bake failed N4
(its door corners at (99.625, 0.1, 1.8) / (100.375, 0.1, 1.8): one cell height above the floor and 0.025 off) with an edge
error of 0.05 m. Polygon won on rule (a) alone, and on (b) by 0.048 m (≫ the 0.01 tie band); the voxel bake, its
parameters (cells 0.1 / 0.1, margin 0.25) and `NavBakeMode` are gone, `NavBakeParams.Version` was 2 (3 since the prop footprints and door funnels). The tolerances
above (N2/N4/N5/N9: 0.05) stay, since the winner's measured edge deviation (0.0016) is far inside them. What stays is the
measurement of the winner, one line per fixture:
`[navcompare] fixture=<f> mode=polygon ms=<median of 5 synchronous bakes> polys=<n> edge_err=<m|-> paths=<ok|fail|-> thresholds_welded=<n>`.

- Fixtures: `nav` (frame (100, 0, 0), the three boxes; edge error and N4–N7b), `walk` and `embody`
  (`scene_loc-hall.json`) and `storeys` (`scene_loc-tower.json`), each at (0, 0, 0), yaw 0, no boxes, no terrain —
  time and polygon probes only.
- `thresholds_welded` = `RegionGetConnectionsCount` of the lowest-index threshold: nav 2 (N1); embody 2 (its D0 sits in
  the wall x 0 like nav's); walk 0 — its only wall is the south wall, so D0 has no adjacent wall and the rooms are open
  floor, no threshold; storeys 0 — the tower's doors sit in continuous walls without a gap, decision 2 finds no adjacent
  gap, no threshold.
- No expected times: the check only requires every fixture to bake and its map to become ready; the times are recorded
  in the measurement document (all four below 0.1 ms on the reference machine, against the 300 ms disk-cache threshold
  of spec 8).

## Orders world (`orders/`, E3, `Check/OrderCheck.cs`, `--check orders`)

Plan E3 Task 5: NPC furniture approaches played from motion orders (§ A11b) on the real navigation. The world is the
nav world (`heightfield.json`, `locations.json`, `terrain.json`, `urls.json` copied from `nav/`) with the scene
signature `orders-house` and one more model: the **stool** of Task 1 O1 (`id stool`, room r-b, tile-local anchor
(1.5, −1) → world (101.5, −1), 0.5 × 0.5 × 0.45). Every figure is a portrait (`model3d.json` answers null), so every
phase runs on its nominal seconds. `animation_clips.json` = the fallback library plus the server's pose rules
(`@seat → standing: get-up-chair`, `walking → @lie: lie-down`; groups sitting → seat, laying → lie).

| File | What it is |
| --- | --- |
| `worldmap.json` | root `motion_now` 100, `order_seq` 1, `game_rate` 1; **Ona Order** (r-b, row pos (101.5, −1), 168 cm, sitting) with order **O1**; **Uli Up** (r-a, (97, −1), 180 cm, no order) |
| `worldmap_poll2.json` | the same O1 (same id, revision 1) with other position fields: row pos (102.6, 0.4), actor start (101.6, −0.8) yaw 0, access (103.0, 1.2) yaw 80 |
| `orders.json` | `GET /play/orders`: `{orders: [O1], seq: 1, motion_now: 100}` |

**O1** (`ord-o1`, prop_action, seq 1): issued 100, eta 103.696489, flip 106.096489, deadline 113.696489, approaching,
walk at 1.4 m/s, target the bed (r-b, slot 0). Actor Ona: start (101.9, 0, −1) yaw 90, access (103.15, 0, 1.5) yaw 90,
anchor (104, 0.5, 1.5) yaw 90, entry_mode bridge; sequence exit (seat/sitting, 1.2 s), walk, entry (lie/laying, 2.4 s),
loop (lie/laying).

**The client path of Ona.** The start (101.9, −1) lies in the stool's erosion (x 101.0 … 102.0); the walk goes onto the
mesh at (102.0, −1): **0.10**. Then (102, −1) → Closest(access) = (103.05, 1.5) (the bed's erosion edge, 0.10 before the
access): √(1.05² + 2.5²) = √(1.1025 + 6.25) = **2.711549** (the navmesh path's bend (102.299, −0.286) lies on that line).
The final piece to the access: **0.10**. Total **2.911549 m** (measured 2.906, inside 0.05: the mesh's own corner sits
at 103.0469). Chain with nominal durations: exit 1.2 + walk 2.911549 / 1.4 = 2.079678 + entry 2.4 = **5.679678 s**
(measured 5.683 at frame step 1/60). Server flip − issued = 6.096489 → deviation **0.416811 s ≤ 1.5**.
Client walk rule this pins (`OrderWalk`): the walk starts at the path's corner 0 (the piece from an off-mesh start is
walked, not jumped), and a step is pushed back onto the mesh only when it lies further off the mesh than the figure
already stood (plus 1 mm edge noise) — before that the start piece was skipped and an edge push 0.15 m before the
access ended the walk early (chain 5.483, 0.196 s short).

Cases (frames of 1/60 s, a real `FigureManager` fed through `Apply`; position 0.05 m, length ± 0.05, time ± 0.1 s):

- **R1** O1 from t = 0, `worldmap_poll2.json` polled at t = 1.0 / 3.0 / 5.0 (same id + revision = no-op): Exit → Walk →
  Entry → Loop, each once; Exit from the first frame; Loop at 5.679678 ± 0.1; |5.68 − 6.096489| ≤ 1.5; Ona on the bed slot
  (104, 1.5) at the anchor height **0.5**, on the surface **lie** (the row names no place marker, so the group is the
  order's loop pose kind lie — not the ground's height correction); a poll after the loop moves nothing (≤ 0.1 mm).
- **R1b** the row without order (`order_seq` 0), the `orders` topic pulled twice: `since` 0, then 1 (the answer's seq);
  the same order twice starts nothing again.
- **R3** `motion_now` 102.5 (lag 2.5 > 2): the first frame is Walk at (2.5 − 1.2) · 1.4 = **1.82 m** walked.
- **R3b** status active: Loop on the slot (104, 1.5) at once, height 0.5, surface lie.
- **R4** revision 2 at t = 2.0 (+30 s on every time, `motion_now` 102): states stay Exit → Walk, IssuedLocal unchanged.
  At t = 3.0 the new id `ord-cancel` (kind cancel): Abort at 3.0 (± 2 frames), then Idle.
- **R5** awaits reaction, no flip: WaitAccess at the access (103.15, 1.5) (reached at 5.68 − 2.4 = 3.28 < 4); the revision
  without awaits at t = 4.0 starts the entry at 4.0 (± 2 frames). `OrderArrivedAtAccess` fires exactly once, for `ord-o1`,
  at exit 1.2 + 2.911549 / 1.4 = **3.279678 s** (± 0.1).
- **R9** the three fixture orders: every access ≤ 0.4 m from the mesh (Ona's: 0.103),
  the final piece Closest(access) → access crosses no wall of storey 0, every link end within the map's connection radius.
- **R10** Ona + Uli in one active order (Uli's slot (104, 0.5, 1.0)), kind `pair` naming its run (`target.execution_id`
  `s-pair-1`: the server publishes a furniture pair as kind `pair` since plan E5 Task 7 — R14/R26, R15 and R18–R22 build
  on this order), with the furniture pair's blocks (plan E5): `scene`
  clip_s 2.5 @ clip_at_motion_s 100 = `motion_now` (start value 2.5 + (100 − 100) · 1 = **2.5** at the accept, t 0) and
  `pair` `pair-1` on the bed; the rows' `interaction` is the play state only. Both Loop, both play `pair-1` on the
  order's ONE clock (the same object), at t 0.5 it reads 2.5 + 0.5 = **3.0** (± 0.1: the clock runs on the client clock,
  portraits included); both on their slots; a poll with other row positions moves neither (≤ 0.1 mm).
- **R11** active (revision 1, solo scene `laying` from motion 100) then revision 2 at t 0.5 with a `phase` step
  (seat/sitting), the row's activity sitting and the scene's clip key `sitting` from motion 120: still the one Loop,
  PhasePoseKind seat, figure activity sitting, surface seat, IssuedLocal unchanged, on the slot; the new clip key restarts
  the held clock at the revision: at t 1.0 it reads **0.5** (± 0.1).
- **R12** the same phase-2 order entered late (`motion_now` 130): Loop at once with the phase-2 pose; the held clock starts
  at clip_s 0 + (130 − 120) · 1 = **10**, one frame later 10 + 1/60.
- **R13** active O1, then a row without order: with `order_seq` 0 (< 1, **R13b**) nothing ends; with `order_seq` 1 the order
  ends and the figure blends in 0.3 s from the slot (104, 1.5) to the row's rest (103.6, 1.5): the first frame still at
  x 104 ± 0.05, from t + 0.3 on at (103.6, 1.5).
- **R13c** a local order `local:1` walks Uli (97, −1) → (99, 0): √(2² + 1²) = 2.236 m, 1.597 s; a row without order
  (`order_seq` 9) at t = 0.5 does not end it; arrival at (99, 0).
- **R7** (plan E3 Task 9) a server `walk` `ord-r7` for Uli r-a (97, −1) → r-up (104, 3, 2), issued 100, flip = eta =
  100 + 24.0573666 / 1.4 + 0.5 = **117.683833** (the server's room-chain estimate, Task 1 O2), delivered by the second poll
  at t = 0.5 together with the new room. The client walks its own navmesh path: in this world the bed narrows r-b, so
  the path bends there — corners (97, 0, −1) (99.9, 0, 1.8) (100.1, 0, 1.8) (T0's neck) (100.35, 0, 1.55) (the `r-b`
  funnel's outer corner: the straight line from the neck to (102, −0.5) is at z 1.497 < 1.55 at x 100.35)
  (102, 0, −0.5) (102, 0, −1.5) (101, 0, −3.3), the flight (101, 0, −3.3) → (104.5, 3, −3.3) √(3.5² + 3²) = 4.610,
  then (104, 3, 2): 4.031 + 0.2 + 0.354 + √(1.65² + 2.05²) 2.632 + 1 + 2.059 + 4.610 + 5.324 = **20.209 m** (measured
  20.2087; 20.379 before the door funnel; the nav world's P2 19.411 has no bed in its way); it crosses x = 100 at z 1.8
  (in T0), exactly ONE link section (owner 65536); horizontally 20.209 − (4.610 − 3.5) = 19.099 m at 1.4 m/s (the NPC
  ride keeps the pace) → the loop on the goal at 0.5 + 13.64 ≈ **14.14 s**, long before flip + 5 = 22.68 s; no `healed` event.
- **R7b** the same room change as a row WITHOUT order (poll 2 at t = 0.5: room r-up, pos (104, 2)) → a client-local
  `walk` (`local:<n>`) over the same mesh: path length **20.209 ± 0.05**, every walk point on the mesh (≤ 0.05 m from
  `Closest`); at the goal it blends into the row's point (104, 3, 2) and the rows place the figure again.
- **R14 / R26** the furniture pair's end (decision 10), polled at t 1.0 (`motion_now` 101): Ona's row carries her cancel
  `ord-end` (seq 3, exit lie/laying 1.0 s, stand (103.05, 1.5)), Uli's row the pair order's revision 2 `ended` (eta =
  flip = 101) as the server sends them (smoke [S1b]: the cancel first, seq 3; the ended revision after it, **seq 4**,
  `order_seq` 4) and his follow pose `sitting`. Both halves are gone after that poll, and no frame up to t 3.0 shows one
  half alone; no exit for Uli, exactly one for Ona; Uli plays `sitting` with no live order. Run twice: Ona's row first
  and Uli's row first. The ended revision names Ona too, with the higher seq: it reaches no actor whose own row carries
  another order (`AdoptOrders`), and a server order a figure left never comes back (`AcceptOrder`, `_leftOrders`).
- **R15** the world freeze (`game_rate` 0). The R10 pair accepted frozen: both shown Frozen, yet the chain's own state is
  the loop, so the row's branches run — both on their slots (Ona at height 0.5) with the order's `pair-1`; its clock
  holds the start value **2.5** (± 1e-9). **R15b** O1 from t = 0, a poll with `game_rate` 0 at t = 2.0 (in the walk: 2.0 − 1.2 = 0.8 s
  of it) and one with `game_rate` 1 at t = 3.0: the figure stands still from 2.0 to 3.0 (≤ 0.1 mm); states Exit → Walk →
  Frozen → Walk → Entry → Loop; the frozen 1.0 s delays the chain end to 5.679678 + 1.0 = **6.679678 s** (± 0.1); on the
  bed slot.
- **R18** the joint start (plan E5 decision 4). The R10 pair `approaching` with clip_s 0; Uli's row and start stand at
  his access (103.15, 1.0), his sequence exit seat/sitting **4.5 s**, walk, entry lie/laying **1.0 s**, loop. Ona arrives
  at 1.2 + 2.911549 / 1.4 = **3.279678 s**. Uli's walk: off the mesh by 0.10 (the bed's erosion edge x 103.05, as Ona's
  access) onto it and the final piece back = **0.20 m** = 0.142857 s, so he arrives at 4.5 + 0.142857 = **4.642857 s**,
  1.363 s after Ona (the brief's "≥ 1.0 s apart"; the gap comes from the exit, not from two walk lengths — the fixture has
  no second hand-derivable path in r-b). Ona waits (WaitAccess from 3.28), both `entry_started` in one frame (± 1/60) at
  4.642857 (± 0.1); the clip clock starts after the longest entry, 4.642857 + 2.4 = 7.042857, and reads **1.0** one second
  later (± 0.1), on one clock for both halves.
- **R18b** the same with `awaits: reaction`, status waiting, no flip: by t 10.0 (past eta + 5 = 8.696489) both wait at
  their accesses, no entry. The revision 2 without awaits (seq 2, `motion_now` 110, flip 112) at t 10.0: both enter at
  **10.0** (± 2 frames) in one frame; the clip clock at 10.0 + 2.4 + 1.0 reads **1.0**.
- **R19** the R18 order with Uli's access at (140, 60) (off every map: `no_path`) and no exit: at eta + grace =
  3.696489 + 5.0 = **8.696489 s** (± 0.1) Uli is `healed` and both enter in one frame.
- **R19b** the R18 order frozen (`game_rate` 0) from t 1.0 to t 11.0: every chain stands 10 s, so Uli arrives at
  4.642857 + 10 = **14.642857 s** and the grace deadline moves with the freeze to 8.696489 + 10 = 18.696489 — he arrives
  first: no `healed`, both enter in one frame at 14.642857 (± 0.1), the clip clock reads **1.0** at 14.642857 + 2.4 + 1.0
  (the freeze is not counted on it). The old local eta without the frozen seconds healed Uli at the thaw (11.0).
- **R20** the R10 pair with clip_s 0; at t 2.0 revision 2 with tempo 0.5: at t 4.0 the clock reads 2.0 + 0.5 · 2.0 =
  **3.0** (± 0.1); one `loop_started`, the states only Loop.
- **R21** the R10 pair with clip_s 0; at t 1.0 revision 2 with `finales.Ona` (`fin-21`, 2.0 s, tempo 1, started 101 =
  `motion_now`): the finale starts at T 0 and is marked seen; the same revision again at t 1.5 keeps it (no restart). A
  client accepting it at `motion_now` 104 (age 3.0 ≥ 2.0): no finale, the id seen.
- **R22** the R10 pair; at t 0.5 revision 2 with `actors[Uli].alt = "wave"`: Uli plays `pair-pose__b~wave` (base
  `pair-pose__b`), Ona `pair-pose__a`, on the same clock object; at t 1.0 it reads 2.5 + 1.0 = **3.5** (± 0.1).
- **R25** a solo scene (replaces the unit test of the row's place clock): O1 with `scene` tempo 0.5 accepted approaching —
  no held clock before the loop; from the local loop start t_L (5.68): ClipT(t_L + 2.0) = 0.5 · 2.0 = **1.0** (± 1/60); a
  poll with `game_rate` 0 holds it until t_L + 3.0 (± 1e-9). A second client accepts O1 `active` with clip_s 2.0 @ 100:
  **2.0** at the accept, 2.0 + 0.5 · t after; a poll with clip_s 3.0 (same clip key) at t 1.0 changes nothing.
- **R8** (plan E3 Task 11, avoidance) two server `walk` orders head-on through r-a, both issued 100 at `motion_now` 100:
  `ord-r8u` Uli (95, 0) → (99, 0) and `ord-r8o` Ona (99, 0) → (95, 0), 1.4 m/s; the line z = 0 lies inside the eroded r-a
  (x 94.35…99.65) and clear of the armchair (z ≤ −1.35) and the rug (no obstacle), so each path is the straight 4 m:
  4 / 1.4 = 2.857 s, flip = issued + 2.857143 + 0.5 = **103.357143** (relative 3.357). The ticks wait for a real physics
  frame each (the navigation server answers the agents' velocities there; RVO is not deterministic). Expected: the
  smallest centre distance during the meeting **≥ 0.3 m** (ideal 0.25 + 0.25 = 0.5; 0.3 separates "avoided" from "walked
  through" — without avoidance the two meet at x 97 with a gap of one frame step, measured 0.013), both on the loop before
  flip + 5 = **8.357 s** and on their goals (± 0.05), both agents of the location's map while walking and in the loop
  (static, velocity 0). The earlier runs' figures leave the map first (`ReleaseAvoidance`), else R13c's Uli would stand
  as an agent on (99, 0). Measured on the reference machine: gap 0.5, both arrivals 3.033 s.
- **R8b** (review Task 11 I2, frame-rate parity) the same meeting (`ord-R8bu` / `ord-R8bo`, seq 8/9) with **two ticks of
  1/120 s per physics frame** — a client drawing at twice the physics rate. The navigation server still answers once per
  physics frame; the answer is held (`HeldAvoidance`, at most 2 physics frames old) and applied by both ticks with their
  own dt, so the sideways velocity per second is the same as in R8. Expected: the R8 bounds (gap ≥ 0.3, arrivals before
  8.357 s, on the goals) and a gap within **0.03 m** of R8's (RVO varies by ≤ 0.005 m run to run). Measured before the
  hold (answer used once): gap 0.444 against R8's 0.498, arrivals 3.192 / 3.325 s; with the hold: 0.499 against 0.499,
  arrivals 3.042 / 3.033 s.

- **R23** (plan E5 Task 6) a free pair of two NPCs approaching, order `ord-R23` kind `pair` (issued 100 at
  `motion_now` 100), on the line x = **95.5** in r-a (x = 97 runs into the armchair at world (97, −2): the navmesh's
  closest point there is z −2.648). Ona stays on (95.5, −3) with the sequence `[loop]` (no walk step: she counts as
  arrived at the accept and waits in WaitAccess facing the anchor (95.5, −2.6), yaw −π/2); Uli walks from (95.5, 3) to
  his access 0.8 m from her, (95.5, −2.2): **5.2 m**, nominal arrival 5.2 / 1.4 = **3.714 s**, eta = flip =
  100 + 3.714 + 0.5 = **104.214**. Measured **3.867 s** (± 0.1 checked around 3.714 + 0.1): Uli brakes beside the static
  agent Ona (RVO), the 0.15 s are the avoidance's, not the path's. T0 = Uli's arrival (± 1 frame): both `loop_started` in
  one frame, walked 5.2 m, one pair clock with ClipT ≈ clock − T0 (± 1 frame); the active revision polled at 4.214 starts
  nothing again (two `loop_started` in all, `IssuedLocal` and the clip clock unchanged). Runs before R1 so no earlier
  figure stands on the map.

**The avatar's orders (plan E3 Task 6, `Check/OrderCheck.Avatar.cs`).** R2–R2c run on the propactions world through the
real offers controller (`fixture-avatar` at (−3, −2); bench-56: slot (2, 0.129, 0), the actor's access (2, −1); no
navigation → the straight walk; the local order's speed 1.5 m/s, `LocalOrders.DefaultSpeedMS` = `NpcWalk.WalkSpeed`
since 2026-12-17 (1.4 before); frames of 1/60 s):

- **R2** a click, the refusal `no_free_slot` at t = 0.8 s: 0.8 × 1.5 = 1.2 m along (5, 1)/√26 →
  (−3 + 1.2·0.980581, −2 + 1.2·0.196116) = **(−1.823303, −1.764661)**; states Walk → Abort (the hand-back lets go of the
  aborted order, so no Idle frame and no further phase); the avatar is the player's again and faces away from the slot:
  atan2(−1.823303 − 2, −1.764661 − 0) = **−114.776°** (± 1°).
- **R2b** the answer held back 30 frames: the first frame moves 1.5/60 = **0.025 m**; after 30 frames 0.75 m →
  **(−2.264564, −1.852913)**; after the answer the access (2, −1) at √26/1.5 = **3.399346 s**, waiting there (WaitAccess).
- **R2c** a second bench B (`bench-57`: slot (−1, 2), access (−1, 1)) clicked after 10 frames while A's request runs. A's
  answer (approaching `run-a`) comes after the switch to `local:2`: the calls are exactly request A, cancel run-a,
  request B (409 `request_in_progress`), request B (retry, approaching `run-b`); no toast; reserved = {run-b}; by 8 s the
  avatar waits at **(−1, 1)**.
- **R2d** on the orders world: Nia Nav walks a local walk order from (97, −1) to the loft point (100.35, 3, 0.8) (NavCheck
  A0) over stairs 1 (foot (101, 0, −3.3), head (104.5, 3, −3.3)). The ride asks `/play/enter-room` r-up
  (`pos_answers.json`, copied from the nav world): `nav-up-rejected` (409) → `link_refused`, the figure at the stair
  foot **(101, −3.3)** on storey 0, the room stays r-a, one request; `nav-up` (200) → the room is r-up while the figure is
  still below y 3 − 0.05 (before the ride ends), the walk ends on **(100.35, 3, 0.8)**.
- **R6 / R6x / R6b** (plan E3 Task 7) on the propactions world: the request's answer carries the run's order `run-r6`
  (`PropActionsCheck.OwnOrder`: fixture-avatar `reports_arrival`, access (2, −1), entry `seat` nominal 2 s), adopted
  in place of the local order. The avatar reaches the access at √26/1.4 = **3.642157 s** and sends
  `/play/order/arrived` **once** (`run-r6`, r-props, at (2, −1) ± 0.05) while its entry starts in the same frame —
  no WaitAccess. R6: the answer `{"ok": true}` → states Walk → Entry (**3.642 s**) → Loop by 7 s. R6b (plan E4): from the
  click to `arrived_access` exactly one `action` (at the click, before the local order) and one `tick` (2.0 s later;
  the start (−3, −2) and the whole way lie in r-props, the next tick would be due at ≥ 4.0 s > 3.642 s); the count at
  `arrived_access` equals the one at `loop_started` (none in between). The source answers every report
  `{"ok": true, "location_id": "loc-props", "room_id": "r-props"}`. R6x: the answer is a
  409 `arrive_too_far` → states Walk → Entry → Abort at **3.642 s** (the faulted answer is read in the same frame),
  the avatar stands at the access (2, −1), the run is cancelled (`cancel:run-r6`), the HUD gets the code
  `arrive_too_far` and the avatar is the player's again.
- **R24 / R24b** (plan E5 Task 6, orders world, R23's line) a free pair beside the **held** avatar: Nia Nav stays on
  (95.5, −3) (`held: true`, sequence `[loop]`), Uli walks from (95.5, 3) to (95.5, −2.2) as in R23 (`ord r24`,
  approaching, revision 1). Through 1.0 s Nia has no live order and `AvatarOrderWalking` is null; the key `d` held from
  0.5 to 0.75 s moves her (> 0.1 m; she ends ~0.9 m east, measured 0.907), still no order played; `ResumeRowOrder`
  (a refused furniture click) plays none either. At 5.0 s Uli waits in WaitAccess without `loop_started` (his arrival
  ≈ 3.7 s is not T0: the held avatar starts nothing before the active revision). The active revision (revision 2) is
  laid around where Nia stands NOW (p): anchor p + (0, 0.4), Uli's access p + (0, 0.8). At its accept t_A Uli's
  `loop_started` and Nia's pair half come in one frame (≤ 1/60 after t_A), the clip clock at t_A reads **0**, one clock
  for both halves; after the end blend + 0.5 s Uli stands on the revision's access p + (0, 0.8) and Nia on p. This needed
  one client change: the joint start of the held avatar's accept puts Uli in the loop before his own row's revision is
  read in the same poll, so `OrderPlayer.Revise` moves an anchorless figure already in the loop onto the revision's new
  access (> 0.15 m away). Without it Uli stayed on the old access (95.5, −2.2), 0.907 m off.
- **R27 / R27b** the **walking** avatar: Nia walks from (95.5, 3) to (95.5, −2.2) (`reports_arrival: true`), Uli stays on
  (95.5, −3). At 1.0 s Nia plays the order's Walk and `AvatarOrderWalking` is true (she stands in r-a). By 6.0 s the
  source saw **one** `/play/order/arrived` (`r27`, r-a), answered ok, she reached her access once at (95.5, −2.2), and
  the joint start is her arrival 5.2 / 1.4 = **3.714 s** (± 2 frames; measured 3.733 — nothing stands in her way, the
  static agent Uli is behind her access); from the loop on `AvatarOrderWalking` is false (no reports). R27b: the active
  revision → she has a live order and the pair `pair-r27`; the revision `ended` (rows: Nia held on her access
  (95.5, −2.2)) releases her and Uli in the next frame (`EndedSceneOrder` lets a FREE pair's avatar go too — review
  Task 6 I1; no own-pair end hold, a free pair has no furniture run), after the end blend (0.3 s) she stands on
  (95.5, −2.2) with no pair half, `AvatarOrderWalking` null, and the key `d` for 0.25 s moves her (> 0.1 m); the
  later retire (rows without the order, `order_seq` 4) plays nothing again.
- **R27c** a walk key before her arrival gives the approach up (review Task 6 I2, the E4 rule): at 1.0 s (walking) the key
  `d` for one frame → exactly one `POST /play/interact/cancel` with `{"order_id": "r27c"}`, the event `aborted`, no live
  order; the key walks her on (> 0.1 m in 0.5 s). The server's answer (revision 2 `ended`, rows at her point) plays
  nothing for her (released by id), lets Uli go, and no arrival was ever reported.
- **R27d** the server ends the approach while she walks (revision 2 `ended` at 1.0 s, her row at her drawn point): the
  next frame neither she nor Uli (waiting at his access) has an order player; after the end blend she stands where
  she was walking; no arrival reported.

## Position reports, plan E4 (`embody/pos_answers.json`)

Plan E4 Task 2 replaced the 330 ms clock by event reports (`PositionChannel` + `ReportRule`): a `tick` at the
earliest 2.0 s after the last send while the point moved ≥ 0.01 m, a `stop` 300 ms after the avatar fell below
0.1 m/s, a `location` at once when the footprint under the figure changes (with its boundary point), `action` /
`room` / `stop` on request; two sends ≥ 250 ms apart. Every request carries `reason`; `FixtureSource` throws on a
missing or unknown one. The scenarios, derived from the checks that drive them:

| Scenario | Driven by | Request(s) | Derivation |
| --- | --- | --- | --- |
| `accepted`, `stale`, `party-follower` | `PositionChannelCheck` | (−3, 0), seq 1, t_ms 500, `action` | the table rows are one action report at 500; `stale` is driven by a channel seeded at (−3, 0) at t 0 whose `ReportNowAsync(Action)` at 500 is the first send (seq 1) — the stale answer drops it, a sample at 800 standing at the reported point sends nothing |
| `refusal-snap` | `PositionChannelCheck` | (10, 2), seq 1, t_ms 500, `action` | table row |
| `throttled-retry` | `EmbodyPositionCheck` P3 | (−3, 0) seq 1 t_ms 500 `action`; (−3, 0) seq 2 t_ms 800 `action` | seeded at (−3, 0) at t 330, the action at 500 is throttled and stays due; samples every 100 ms: 600 and 700 lie inside the 250 ms spacing, 800 is the first ≥ 750 — the retry takes a new seq and the sample's time, the point is unchanged (the avatar stands) |
| `refusal-too-far` | `EmbodyPositionCheck` E4-P3 | (1, 2), seq 1, t_ms 330, `action` | the check reports the avatar's point explicitly at 330, the first send of the channel; the 409's pos (−3, 2) is snapped onto at once (plan E4 decision 5a) |
| `entry-crossing` | `EmbodyOffersCheck` O3 | (3, 4), seq 1, t_ms 100, `location` | the walk-in from (3, 5) towards (3, 3.5) steps 1.5/60 = 0.025 m per frame (1.4/60 from 2026-12-10, then 3.996667 after 43 steps; 3.4/60 before, then 3.98 after 18 steps): z = 4.025 after 39 steps, 4.0 (float: just below) after 40, the first inside loc-hall (z < 4) → `location` at once with that boundary point, **4.00** on the wire's 1 cm grid; the check's clock stands at 100 during the walk, so neither a tick nor a stop falls due, and at 330 (standing, still 230 ms < 300) nothing more goes |

`PositionChannelCheck` cadence: 60 Hz samples, seeded at (0, 0), a 10 s walk at 1 m/s from frame 1 → ticks on frames
120, 240, 360, 480, 600 (t 2000 … 10000), the halt at x = 10 (frame 601) → one `stop` 300 ms later (offset 0.017 m):
**5 ticks + 1 stop** where the 330 ms clock sent ~30 reports.

## Hard walk blockers, overlays and navmesh boxes (B6b)

Server-authored `blockers` (`WalkBlockers.FigureRadiusM` = **0.3 m**, distinct from `Collide.BodyRadiusM` = 0.25 m),
overlay terrain kinds (`meta.overlay: true`), blocking `along` scatter rows (`blocks: true` → `PlantAll = true`) and
storey-0 `BlockBox` obstacles in location navmeshes.

### 1. Embodiment walking (`embody/terrain_blockers.json`, `--check embody` → `EmbodyWalkCheck` B1–B7)

Loaded onto the flat (`Y = 0`) wilderness and `loc-free` (`pos = (24, 0)`, `boundary = [-4..4]²` → world `[20..28] × [-4..4]`,
unfenced, `GroundScope.Open`) via `GroundSurfaces.LoadAsync` + `WorldBuilder.ReplaceGround`:

- **Catalog**: `grass` (`passable: true`, `speed_factor: 1.0`), `rock` (`passable: false`, `speed_factor: 1.0`),
  `tape` (`passable: false`, `speed_factor: 0.4`, `meta: {"overlay": true}`).
- **Shapes**:
  - `b-front`: prop box at `(18, -10)`, `yaw_deg = 0`, `half_w = 1.5`, `half_d = 1.0` → world `[16.5, 19.5] × [-11.0, -9.0]`
    (south face `z = -9.0`, north face `z = -11.0`, west face `x = 16.5`, east face `x = 19.5`).
  - `b-guard`: prop box at `(18, -11.7)`, `yaw_deg = 0`, `half_w = 1.5`, `half_d = 0.35` → world `[16.5, 19.5] × [-12.05, -11.35]`
    (south face `z = -11.35`, `0.35 m` north of `b-front`'s north face `z = -11.0`, leaving a `0.05 m` walkable strip at
    `z = -11.35 + 0.30 = -11.05`).
  - `tape-thin`: barrier `[16, 24] × [8.0, 8.3]` (exact width **0.3 m**, `inside_places: false`).
  - `tape-outside`: barrier `[18, 23] × [-3, -1]` (`inside_places: false`), straddling `loc-free`'s west edge `x = 20`
    (`x ∈ [18, 20)` outside, `x ∈ [20, 23]` inside `loc-free`), with a painted `tape` overlay area on the same polygon.
  - `tape-inside`: barrier `[18, 23] × [1, 3]` (`inside_places: true`), likewise straddling `x = 20`.
  - `tape-exit`: barrier `[22, 26] × [-4.7, -4.4]` (width **0.3 m**, `inside_places: false`), `0.40 m` outside `loc-free`'s
    north edge `z = -4.0` (south clamp line `-4.4 + 0.3 = -4.1`, `0.10 m` outside `loc-free`).
  - `walk_bounds`: `[-15, 47] × [-15, 15]` (1 m inside the `[-16, 48] × [-16, 16]` heightfield).

Hand derivations (`NpcWalk.WalkSpeed` = 1.5 m/s → **0.025 m/frame** at `dt = 1/60 s`, `MinLead` = 0.15 m;
`NpcWalk.RunSpeed` = 3.5 m/s → **7/120 ≈ 0.05833 m/frame** at 60 Hz, **0.875 m/frame** at `dt = 0.25 s`):

- **B1 (box straight ahead)**: start `(18, -8)`, `w` = `(0, -1)` at yaw `0`. South face is `z = -9.0`; the 0.3 m wall
  clamp stops `target.Z` at `-9.0 + 0.3 = -8.7` (`fig.Target.Z = -8.7 ± 1e-3`), and `NpcWalk` (`MoveEpsM = 0.05`) parks the
  figure once `distToGoal ≤ 0.05` (after 26–27 steps of `0.025 m`, at `z = -8.65 … -8.675`). Across all 60 frames (1.5 m
  attempted) `z ≥ -8.7 - 1e-3` and `z ≤ -8.7 + 0.05 + 1e-3`.
- **B2 / B2b (diagonal key & click slide + corner chord clamp)**:
  - **B2**: start `(17.2, -8.3)`, key `d` at yaw `π/4` → direction `(+1/√2, -1/√2)`. Z reaches `-8.7` after
    `0.4 / (0.025/√2) ≈ 22.6` frames and stays held (`fig.Target.Z = -8.7 ± 1e-3`, `BoxDist ≥ 0.3 - 1e-3` on every frame,
    `z ≤ -8.7 + 0.05 + 1e-3`), while the
    eastward component slides unimpeded for 45 frames: `17.2 + 45 · 0.025 / √2 ≈ 17.9955 > 17.8` (still `< 19.5`).
  - **B2b**: straight click walk from `(17.2, -8.3)` to `(20.2, -9.8)` (`dx = +3.0, dz = -1.5`, east of `b-front`):
    `WalkTo` accepts (`(20.2, -9.8)` is outside `[16.5, 19.5] × [-11, -9]`), slides east along `z = -8.7` (`along ≈ 0.134 m`
    per frame `> MoveEpsM` 0.05 m, so no stall). At the southeast corner `(19.5, -9.0)`, pushing only the lead endpoint onto
    the `r = 0.3 m` circle would create a secant chord of length `~0.13 m` whose midpoint dips to
    `√(0.3² − 0.065²) ≈ 0.2929 m` (`~0.2956 m` after one `0.025 m` step); `Collide.ClampStepAgainstWalls` deflects the step
    onto the tangent cone of the `r = 0.3 m` corner disk (`sin α = r / d_from`), producing a circumscribed path with
    `BoxDist ≥ 0.3` along the entire chord (`≥ 0.3 - 1e-3` on every frame) and arriving within `GoalArriveM` (0.2 m) in
    `< 240` frames (~168 frames for ~4.2 m).
- **B3 (0.3 m barrier under sprint & true `dt = 0.25 s` tunnel attempt)**: start `(20, 7)`, `s + shift` = `(0, +1)` towards
  `tape-thin` (`z ∈ [8.0, 8.3]`). Clamped north line is `8.0 - 0.3 = 7.7`. After 60 frames at `1/60 s` (`lead = 0.15 m`) the
  avatar stands parked at `z = 7.65 … 7.70` (`≤ 7.7 + 1e-3`). From that clamped stance (and explicitly from `z = 7.70`),
  `dt = 0.25 s` gives `lead = 3.5 · 0.25 = 0.875 m > 0.60 m`, placing the raw un-clamped target at
  `z = 7.65 … 7.70 + 0.875 = 8.525 … 8.575 > 8.30` — **0.225 … 0.275 m behind the far edge `z = 8.30`** in free terrain
  (`PointBlocked == ""`, so `SlideBlocked` does not catch it). `BlockerWalls` fetches `(16, 8) → (24, 8)` within
  `reach = 0.3 + 0.875 = 1.175 m`, and `FirstCrossed` clamps the step back to **z ≤ 7.7 + 1e-3**.
- **B4 (`walk_bounds`)**: start `(-14, -10)`, key `a` = `(-1, 0)` towards west edge `x = -15`. Clamped inner target is
  `-15 + 0.3 = -14.7` (`fig.Target.X = -14.7 ± 1e-3`); across 60 frames `x ≥ -14.7 - 1e-3` and `NpcWalk` parks within
  `MoveEpsM` (`x ≤ -14.7 + 0.05 + 1e-3`).
- **B5 (click probes)**: `PlayerBlocked` checks `PointBlocked(x, z, inPlace, radius: 0)`:
  `(18, -10)` inside `b-front` → `"prop"` → `WalkTo == false`; `(15.5, -10)` (1 m west of `16.5`) → `""` → `true`;
  `(-15.2, -10)` outside `x = -15` → `"bounds"` → `false`; `(-14, -8)` inside bounds (2 m away) → `""` → `true`.
- **B6 / B6b / B6c (`inside_places`, overlay speed inside an open place & place-exit clamp)**:
  - `tape-outside` (`inside_places: false`, `[18..23] × [-3..-1]`):
    - Outside `loc-free` from `(17, -2)`: click `(19, -2)` (`inPlace = false`) → `"barrier"` → `false`; 60 frames east (`d`)
      stop at `18 - 0.3 =` **17.7** (`≤ 17.701`).
    - Inside `loc-free` from `(20.5, -2)`: `TileAt` returns `loc-free` (`inPlace = true`), so `PointBlocked` and `Segments`
      skip `tape-outside`; click `(22, -2)` → `true`. Walking 40 frames east (`d`) across `[20.5, 21.5]` inside the painted
      `tape` overlay (`speed_factor: 0.4`) reads single-pass `TerrainPayload.TypeAt(x, z, inPlace: true)` = `grass`'s **1.0**
      (not the overlay's 0.4, which in `GroundScope.Open` would give `TerrainPace = 0.4` and advance only
      `40 · 0.025 · 0.4 = 0.4 m` to `20.9`), advancing the full `40 · 0.025 = 1.0 m` to **x = 21.5** (± 0.01).
  - `tape-inside` (`inside_places: true`, `[18..23] × [1..3]`):
    - Outside from `(17, 2)`: click `(19, 2)` → `false`; 60 frames east held at **x ≤ 17.701**.
    - Inside `loc-free` from `(24, 2)`: click `(21.5, 2)` (`inPlace = true`, `InsidePlaces = true`) → `"barrier"` → `false`;
      60 frames west (`a`) held at `23 + 0.3 =` **23.3** (`x ≥ 23.299`).
  - **B6c** (`tape-exit`, `inside_places: false`, `[22..26] × [-4.7..-4.4]` just north of `loc-free`'s `z = -4.0` edge):
    from `(24, -3.95)` (`TileAt == loc-free`, `inPlace = true`), both a `dt = 0.25 s` sprint north (`lead = 0.875 m`, raw
    target `z = -4.825 < -4.70` outside `loc-free` and past `tape-exit`) and 60 frames of `w` leave `loc-free`
    (`FootprintAt(target) != here`), triggering the secondary `inPlace: false` blocker clamp and holding
    **z ≥ −4.4 + 0.3 − 1e-3 = −4.101**.
- **B7 / B7b (avatar loaded inside `b-front` & selective exclusion)**: `WalkBlockers.Segments(..., excludeContaining: from)`
  omits **only** the specific blockers containing `from` at radius 0, and `WalkBlockers.Escapes` permits steps that enter no
  fresh blocker and either exit all containing blockers or strictly reduce `WalkBlockers.BlockerDepth`:
  - **B7**: start `(18, -9.01)` (`0.01 m` inside south edge `z = -9.0`, depth `0.01`): `w` (north to `-9.16`, depth
    `0.16 > 0.01`) is held at **z = −9.01**; one `s` frame (`+0.025 m` south) steps to **z = −8.985 > −9.0**
    (`PointInBlocker == false`). Start `(18, -10)` (box centre, depth `1.0`): frame 1 of `s` moves outward (`z = -9.975`);
    60 more frames clear past `z = -8.7` (`-8.475`); 20 frames of `w` back north are held outside at **z ≥ −8.701**.
  - **B7b**: start `(18, -10.98)` (`0.02 m` inside `b-front`'s north edge `z = -11.0`), sprint north `dt = 0.25 s`
    (`lead = 0.875 m`, raw target `-11.855` inside neighbour `b-guard` `[-12.05, -11.35]`). The real flow of
    `PlayerSteering.Step` (fix round 2):
    1. `from` lies raw inside `b-front`, so the step is FIRST clamped against the other blockers
       (`WalkBlockers.Segments(..., excludeContaining: from)` drops `b-front`, `b-guard` stays) by
       `BlockerStep.ClampInLeads`: the 0.875 m step is walked in `ceil(0.875 / 0.15) = 6` equal parts of
       `0.875 / 6 = 0.14583 m` (`0.15 m` = the 60 Hz lead `MinLead`).
       - Part 1 ends at `z = -10.98 - 0.14583 = -11.1258`, `0.224 m < 0.3` from `b-guard`'s face `z = -11.35`, and is pushed
         out to the radius line `-11.35 + 0.30 =` **−11.05**.
       - Part 2 starts on the radius line heading into `b-guard` and is held (`next == cur`), so the chain stops at −11.05.
    2. Only then the point probe and `Walk.SlideBlocked` run on the clamped target `-11.05`: it is outside `b-front`
       (`-11.05 < -11.0`) and exactly 0.3 m from `b-guard`, i.e. free, so the step is taken (`0.07 m > MoveEpsM 0.05 m`
       ahead of `-10.98`), followed by the end check (`PointInBlocker == false`, `≥ 0.3 - 1e-3` clear of `b-guard`).
    Why one clamp of the whole step is not enough (the round-1 failure): the raw step `-10.98 → -11.855` meets
    `b-guard`'s radius line head-on (along `-z`, the wall runs along `x`); sliding along the wall gives `dx = 0`, so the clamp
    and `SlideBlocked` both return `from` and the avatar never moves. A part that ends SHORT of the radius line instead is
    pushed out to it — hence the parts.

### 2. Scatter blocking rows and overlays (`--check scatter` → `ScatterCheck.CheckBlockingRowsAndOverlays`)

- **Blocking vs non-blocking `along` row under an occluder**:
  - Area `wall-line` (`grass`, `[0..30] × [-2..2]`), stroke `[(0, 0), (30, 0)]` (`L = 30 m`), `spacing_m = 6`,
    `offset_m = 0` → default `start = 6 / 2 = 3 m`, candidate stations `s = 3 + 6k ≤ 30` for `k = 0..4`:
    **5 stations** at `(3, 0), (9, 0), (15, 0), (21, 0), (27, 0)`.
  - Non-overlay area `road-cross` (`dirt`, `[12..24] × [-5..5]`) painted above `wall-line` covers `x = 15` and `x = 21`:
    - `blocks: true` → `SampleRow` sets `PlantAll = true` → all **5** stations `[3, 9, 15, 21, 27]` are planted.
    - `blocks: false` → `x = 15, 21` are rejected by `Occluders` → **3** stations `[3, 9, 27]` remain.
- **Overlay non-occlusion & own `along` row**:
  - `meadow` (`grass`, `undergrowth: 0.02`, `[0..40]²`, perimeter `4 · 40 = 160 m`, inside cell `(0, 0)` `[0..64]²`):
    edge row (`min_spacing_m = 10`, `offset_m = 1`, `start = 5`) places `s = 5, 15, …, 155` → **16** edge tufts
    (4 per side, 1 m inward); spread row (`density_per_100m2 = 2.5`) and undergrowth (`UgCellCount(0.02) = 66` candidates
    over `[0..64]²`) produce non-empty deterministic sets.
  - Painting `barrier` (`kind: "tape"`, `meta: {"overlay": true, "undergrowth": 0.5}`, `[-5..45]²` covering all of `meadow`)
    above `meadow`: excluded from `ScatterField` occluders and `UndergrowthField.AreasOf` (`AreasOf.Count == 1`), so
    `meadow`'s **16** edge tufts, spread tufts and undergrowth tufts remain instance-for-instance identical.
  - An overlay `barrier-fence` with stroke `[(0, 20), (20, 20)]` (`L = 20 m`), `spacing_m = 10`, `offset_m = 0`,
    `blocks: true` keeps its own `along` row (`start = 5` → `s = 5, 15` = **2** stations at `(5, 20)` and `(15, 20)`).
  - Replacing the overlay with non-overlay `paved` (`dirt`, `[-5..45]²`) occludes all of `meadow` → **0** scatter and
    **0** undergrowth instances.

### 3. Blocker boxes in location navmeshes (`nav/terrain_blockers.json`, `--check nav` → `NavCheck` N15)

`loc-nav` sits at `(100, 0, 0)`, yaw `0`, `storey_m = 3`, `floor_y(0) = 0`, `boundary = [[-6, -7], [6, -7], [6, 4], [-6, 4]]`
→ world outline AABB **`[94, 106] × [-7, 4]`**, with **2** furniture `NavProp`s (armchair, bed; rug excluded).

`nav/terrain_blockers.json` adds two `BlockBox`es, two barriers and a `walk_bounds` ring:
- `yard-crate`: `(97, -5.5)`, `yaw_deg = 0`, `half_w = 0.5`, `half_d = 0.5` → world corners
  `(96.5, -6), (97.5, -6), (97.5, -5), (96.5, -5)`, overlapping `[94, 106] × [-7, 4]`.
- `far-crate`: `(80, 0)`, `yaw_deg = 0`, `half_w = 1.0`, `half_d = 1.0` → `[79, 81] × [-1, 1]`, disjoint from `[94, 106]`.
- `yard-tape-in` (`inside_places: true`): polygon `[101.5, 102.5] × [-6, -5]`.
- `yard-tape-out` (`inside_places: false`): polygon `[103.5, 104.5] × [-6, -5]`.
- `walk_bounds`: `[(60, -6.5), (140, -6.5), (140, 40), (60, 40)]` (counter-clockwise), i.e. `x ∈ [60, 140]`,
  `z ∈ [-6.5, 40]` — its south edge cuts through the yard of `loc-nav`.

`WorldBuilder.ReplaceGround` triggers `RequestNavBake(slot)` for the near slot `loc-nav`:
- `NavProps(slot)` grows from 2 to **5** (all on `Level = 0`, `BottomY = 0`, `TopY = 3`):
  - `yard-crate` with world corners `[96.5..97.5] × [-6..-5]` (`far-crate` excluded: its box does not touch the outline
    AABB);
  - **N15b** `yard-tape-in` as its raw polygon (grown by 0 — the navmesh's own agent radius 0.25 m does the rest);
    `yard-tape-out` is NO NavProp (without `inside_places` a barrier does not apply inside a place);
  - **N15c** one band for `walk_bounds`: the outline AABB grown by `FloorMarginM = 4 · (0.25 + 0.05) = 1.2 m` is
    `[92.8, 107.2] × [-8.2, 5.2]`; of the four ring edges only the south edge `z = -6.5` meets it (`x = 60`, `x = 140` and
    `z = 40` do not). Band width `W` = the grown AABB's diagonal `hypot(14.4, 13.4) = 19.67 m`; both ring corners of that
    edge are convex, so the band is lengthened by `W` at each end: `x ∈ [40.33, 159.67]`, on the outer side (normal
    `(0, -1)`) `z ∈ [-26.17, -6.5]` — top edge `z = -6.5`, reaching below `-8.2` and past `[92.8, 107.2]`.
- `NavSource.Fingerprint` hashes storey 0's new `"prop"` obstacle, triggering a rebake. On the swapped map, `(97, 0, -5.5)`
  (previously on the yard mesh in N2) is eroded by `half + AgentRadius = 0.5 + 0.25 =` **0.75 m** (± 0.05) to the hole rim
  `[96.25, 97.75] × [-6.25, -4.75]`. Likewise `(102, 0, -5.5)` in `yard-tape-in` is pushed **0.75 m** (`0.5 + 0.25`) to its
  hole rim, while `(104, 0, -5.5)` in `yard-tape-out` stays on the mesh (push **0**). `(99, 0, -7.0)` beyond `walk_bounds` is
  pulled to **`(99, 0, -6.25)`** (edge `-6.5` + agent radius `0.25`). Restoring `nav/terrain.json` hits `_navCache` with the
  original fingerprint and 2 props.

### 4. Click paths across blockers on a stale navmesh (`--check embody` → `EmbodyWalkCheck` B6d)

A click walk inside a place follows that place's navmesh. Until the rebake that `ReplaceGround` requests is swapped in,
the mesh does not yet carry a new `inside_places` barrier, so `PlayerSteering.WalkTo` also checks every path piece with
`WorldBuilder.PathCrossesBlocker` → `WalkBlockers.SegmentCrosses` and refuses a path that crosses an effective blocker.
B6d runs before any physics frame after `ReplaceGround`, so `loc-free`'s map is still the pre-blocker one (`Ready`):
- From `(21.5, 0)` (inside `loc-free` `[20..28] × [-4..4]`) the click `(21.5, 3.6)` gives the straight path
  `(21.5, 0) → (21.5, 3.6)`, which crosses `tape-inside` (`inside_places: true`, `[18..23] × [1..3]`) at `z = 1` and
  `z = 3` → **`WalkTo == false`**.
- The click `(24, 0.5)` beside it: the path stays at `x ≥ 21.5`, `z ≤ 0.5 < 1` and crosses nothing → **`WalkTo == true`**.

## Blocks (`--check blocks`)

`blocks/` is written by `tools/blocks_fixture.py` with the server's own building writers: house A 12 × 10 m, 6 storeys, and
house B 10 × 10 m, 4 storeys, tiers full / low / far, one wall texture (4 × 4 px) in both. `worldmap.json` places A at x 0,
12, 24 and B at x 35; `terrain.json` holds their blocker boxes and an L-shaped barrier (16 × 12 m less an 8 × 4 m notch).
The numbers of the check follow from these sizes and are derived in `Check/BlockCheck.cs`.

## Cloth motion (`cloth/tube.glb`, `--check cloth`)

`cloth/tube.glb` is written by `tools/cloth_glb.py`: three joints Hips `(0, 1, 0)`, Spine `(0, 1.3, 0)`, Neck
`(0, 1.6, 0)`; a body cylinder of radius 0.15 m from y 0.9 to 1.7 (24 sides, 408 vertices) whose faces between y 1.05 and
1.5 are hidden under the garment and served as the undrawn mesh `body_under` (336 drawn / 432 hidden faces, the same
accessors); a garment tube of radius 0.165 m from y 1.0 to 1.5 (264 vertices), node `garment_clothing_tube` with
`extras.garment.cloth` = silk (`bend 0.15, friction 0.2, drag 1.2, settle 25, reach 0.03, body_reach 0.03, sleeve_reach 0.03,
opening_band 0, seam 0`, `app/core/cloth_fabrics.py`).
`Check/ClothCheck.cs` K1–K9 (solved synchronously) follow from these sizes:
- the garment hangs 1.5 cm off the skin, inside the solver's gap range, so at rest relative gravity is zero and nothing
  moves (K4 ≤ 1 mm, the uploaded buffer equals the solver's output to 1e-6);
- no shoulder, neck or arm carries the tube, so its upper edge (within 2 cm of the top per 15° slice) is held: the top
  ring stays on the skin while the hem trails behind a walk (K5: hem mean x more than 3 mm behind, the radius never
  below 0.149 m), and settles back within 3 mm median 3 s after the stop (K6);
- a 3 m jump exceeds `JumpM` 1.5 m and restarts the cloth on the skin (K7); a frozen world steps nothing (K8); the low
  tier and a camera past `NearM` 12 m swap the template back and hide `body_under` (K9).
K10 is information only: `ANIMA_CLOTH_FIGURE=<a served figure GLB>` runs that figure asynchronously at 60 fps and prints
the main-thread, solve and late-frame numbers. The solver itself is pinned by `shared/test-vectors/cloth_motion.json`.

## Pose shapes (`poseshapes/figure.glb`, `--check poseshapes`)

`poseshapes/figure.glb` is written by `tools/pose_shapes_glb.py` (its docstring has every size): eleven joints without a
right arm, the hips bound 90° about Y; a body cylinder with the morph `mouth_open` (position and normal); a skirt tube
with the morphs `other` and `sit` (z + 0.2 (1 − y)) and a payload whose third target `kneel` the mesh lacks; a top with
`arms_down_l` / `arms_down_r`, the right group naming missing joints. The skirt also carries `extras.garment.cloth`
(the same silk block as `cloth/tube.glb`; the client takes a block with a missing number for no cloth at all).
`Check/PoseShapeCheck.cs` P1–P10 (listed in its summary) follow from these sizes and from G = exp(−π²), A = exp(−π²/1.21):
- sitting gives the skirt w = 1 / (1 + G + G²) = 0.999948, so its hem (y 0.5) moves 0.1 m forward before the skin leans it
  (P4, every vertex to 1e-5 m); the arm down gives the top 1 / (1 + A) = 0.999713 (P5);
- simulated, the skirt wears a copy without blend shapes and hangs on its drape (P8 ≤ 1 mm); switched off, its weights
  are back in the same frame.
P11 is information only: `ANIMA_POSE_FIGURE=<a served figure GLB>` prints that figure's weights in one bent pose and the
time per frame. The same file goes through three's GLTFLoader in `node scripts/smoke_pose_shapes.mjs` [10].
