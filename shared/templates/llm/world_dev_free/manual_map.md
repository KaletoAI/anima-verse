# Manual: map (terrain and height)

The world is one flat plane in metres: `x` east, `z` south, a point is `[x, z]`.
`world_overview{}` names the built extent (`extent:`), this run's build box (`build bounds:`) and
the terrain kinds that exist, each as
`<kind> "<name>"` plus the flags that differ from plain ground: `impassable` (nobody can walk
there), `water`, `speed ×<f>` (walking pace), `overlay` (changes only who may walk there) and
`inside places` (an overlay that also counts inside places). `map_region{min_x, min_z, max_x, max_z}` shows
what already lies in a box (add `"polygons": true` for outlines): a terrain line ends
`· scatter <n>` / `· along <n>` / `· slots <n>` when the area grows props, has rows of props
along its stroke or NPC slots; a place line ends `· outline (x0,z0)-(x1,z1) · on <kind>`, plus
`(walk: <kind>)` when an overlay over the pin decides the walking (`on grass (walk: barrier)`).
An outline too long for that list reads `polygon: <n> points — get_area{"id": …}`:
`get_area{id, points?, offset?, limit?}` returns one terrain or height area whole — for an area
drawn as a stroke first the centre line and width to send back in an update, then its full
polygon. A list too long for that result ends `,…]` with a `[cut — …]` line that names the call
reading on (`get_area{"id": …, "points": "stroke" | "polygon", "offset": <n>}`, `limit` caps the
points of one page): each page reads `<part> points <a>…<b> of <n>: […]` and, while points
follow, ends with `[more — …]` naming the next call. Never send a cut list back — join the pages
into the whole list first.

## Terrain areas — the painted ground

`add_terrain_area{kind, polygon | stroke, label?, z_order?, scatter?, npc_slots?, water?,
relief_amplitude_m?, relief_wave_m?, relief_octaves?, applies_inside_places?}`,
`update_terrain_area{id, kind?, polygon? | stroke?, label?, z_order?, scatter?, npc_slots?, water?,
relief_amplitude_m?, relief_wave_m?, relief_octaves?, applies_inside_places?}` (existing areas too — reshaping a wood to make room for a
lake is an edit; everything not sent is kept, including the rows of props along a stroke —
`along: <n> rows` in `get_area`). A new `stroke`
replaces the whole stroke: send `style`, `spacing_m` and `amplitude_m` again or they fall back
to their defaults. A `polygon` sent for an area drawn as a stroke drops the stroke and its
`along` rows.

- `kind` — EXACTLY one of the world's terrain kinds (see `world_overview`); anything else is
  refused. The overview also says which kinds are impassable. An impassable area painted under
  a place's pin is stored, and the result names the place (`place <id> "<name>" now stands on
  <kind>, which nobody can walk on`) — reshape the area or move the place. The same warning
  follows `update_terrain_area` and a `delete_created` of an area that bares such ground.
- `label` — a short name shown in the map editor ("Eastern woods").
- `polygon` — the outline `[[x, z], …]`, 3 to 24 points (more is allowed but almost never
  needed: a wood is a shape, not a tracing). Do not repeat the first point; the ring closes
  itself; it must not cross itself.
- `stroke` — INSTEAD of a polygon for anything long and thin (river, road, forest edge, beach):
  `{"points": [[x, z], …], "width_m": 14, "style": "wavy", "spacing_m": 40, "amplitude_m": 8}`
  - `points` — the centre line, 2 to 40 points.
  - `width_m` — footpath 2–3, road 5–8, river 10–40.
  - `style` — `"straight"` (default), `"jagged"` (cliff edges, rough coast) or `"wavy"`
    (rivers, natural borders). `spacing_m` (2–100) and `amplitude_m` (0.5–30) shape the bends.
- `z_order` — which area is painted on top where two overlap; higher wins. Default 0; water and
  roads get a higher number than the ground they cross.

## What grows and lives on an area

Every value below is stored exactly as sent or the call is refused (`'<key>' would be stored as
<value> — send that value or leave it out`); read an area back with `get_area`, which ends with
`scatter: <n> entries (<prop id> d=<density> s=<spacing> …; …)`, `along: <n> rows (…)`,
`slots: <roles>`, `water: <key>=<value> …` and `relief: …` lines for what it has — resend the
entries you keep from there when you change one. The scatter and along lines are never cut: every
entry is on them, and every stored key of an entry is on that line
(`d` = `density_per_100m2`, `s` = `min_spacing_m`, `yaw` = `yaw_mode`, `spacing` / `offset` =
`spacing_m` / `offset_m`; any other key, e.g. `variant`, `reshuffle_min`, `start_m`,
`spacing_jitter_m`, under its own name) — resend those too, or the entry loses them.

- `scatter` — props spread over the area, at most 8 entries, e.g.
  `[{"model": "/assets/props/<id>/model", "density_per_100m2": 2, "min_spacing_m": 3}]`.
  `model` is the model URL of an existing prop exactly as `find_props` prints it (no model = a
  grass tuft). `density_per_100m2` = instances per 100 m², above 0 (required unless `place` is
  `"edge"` or `"center"`, which ignore it); `min_spacing_m` above 0 up to 100 (leave it out
  for none). Optional:
  `place` `"edge"` (an even row along the outline, with `offset_m` inside it; it needs
  `min_spacing_m` above 0, the distance between its props) or `"center"`
  (one instance), `yaw_mode` `"aligned"` with `yaw_deg`, `sides` `"longest"` / `"opposite"`.
  The list sent replaces the stored one; `[]` removes it.
- `stroke.along` — rows of props along a stroke's centre line (lamps along a road, trees along a
  river), at most 8: `[{"model": "/assets/props/<id>/model", "spacing_m": 25, "offset_m": 4,
  "side": "both"}]`. `model` is required; `spacing_m` 1–500 (default 20), `offset_m` 0–100 from
  the line (default 0), `side` `"left"` / `"both"` / `"alternate"` (absent = right). `"blocks": true`
  makes every prop of the row a wall walkers go around ("Hard borders" below). A stroke sent
  without `along` keeps the stored rows; `"along": []` removes them.
- `npc_slots` — who should be found here (`read_manual locations`, "NPC slots"): the same
  slot objects as a place's (`role`, `count_min`, `count_max`, `when`, `character`,
  `template`, `briefing`) but without `room` and `radius_m` — both are refused, the area
  itself is the home. An area with slots needs a `label` (it is what the NPCs are told they
  stand in). Slots fill on their own when the player's avatar comes near; there is no fill tool. `[]`
  removes them.
- `water` — only on a water kind (`world_overview` flags them): `{water_level, water_level_up,
  water_level_down, flow_dir_deg, flow_along, flow_speed_m_s, water_depth_m, shore_ramp_m,
  bed_kind}`. A water area drawn as a stroke flows along its line by default (`flow_along
  "forward"` = drawing order; the result says `flows forward`) — send `"flow_along": ""` for
  still water or `"reverse"`. `flow_along` only acts on a stroke and is refused on a polygon:
  a polygon lake stands still unless it gets `flow_dir_deg`. A stroke redrawn as a polygon
  loses its `flow_along` — and, when no `flow_dir_deg` is left, its `water_level_up` /
  `water_level_down` too (it settles as still water on `water_level`).
  `flow_speed_m_s` 0–2; `water_depth_m` 0.2–20 (how deep the bed lies under the surface);
  `shore_ramp_m` 0–20 (how far inside the rim that depth is reached); `bed_kind` is a terrain
  kind painted under the water. The levels are
  derived from the landscape when left out — set them only when the task asks. `""` removes a
  key — also on an area that is no longer a water kind, to clear what it kept.
- `relief_amplitude_m` (0.05–2), `relief_wave_m` (4–200) and `relief_octaves` (1–4) — small
  random hills of this area: how high, how wide one swell is, and how many finer layers of
  bumps (each half as wide and half as high) lie on top — 1 = one smooth swell, 3–4 = rough,
  natural-looking ground. Wave and octaves need an amplitude. `0` removes a value (`1` the
  octaves).

## Props — the library and single props on open ground

`find_props{query?, category?, tag?, mount?}` searches the prop library, one line per prop:
`<id> "<name>" <category> <w>×<d>×<h> m mount <mount> tags <…> model /assets/props/<id>/model`
(`· no mesh yet` when its 3D model is still missing — it is stored, but shows only once the mesh
exists; `· blocks, footprint <w>×<d> m` when the prop stops walkers). The `model` URL is what `scatter` and `stroke.along` take; `query` matches id, name,
description and tags, `mount` is `floor`, `wall`, `ceiling` or `surface`.

`create_prop{name, category, width_m, depth_m, height_m, mount, description, prompt?, tags?}` adds
a NEW library prop and queues its source-image → 3D-mesh generation. Use it ONLY after `find_props`
found nothing suitable — search with 2–3 synonyms first before creating one. `name` ≤ 60 characters;
`category` free text ≤ 40 characters; `width_m`, `depth_m` and `height_m` are real-world metres
(0.05–20 m each); `mount` is `floor`, `wall`, `ceiling` or `surface`; `description` (required, in
English) describes one isolated object — material, style and colour, with no scene or background —
because it drives the source image (`prompt` optionally overrides the image prompt). At most 6 props
may be created per run (beyond that, reuse existing library pieces from `find_props`). The new prop
is usable at once in `place_room_prop`, `place_world_prop`, `scatter` and `stroke.along` (it shows
once its mesh exists). `delete_created{kind: "prop", id}` removes one created in the same turn
(refused while its mesh generation is still running).
When the mesh lands, the prop is scaled UNIFORMLY to fit inside the asked box with the mesh's own
proportions, so an edge can come out smaller than asked (a fence section generated squarer than asked
ends up shorter). `check_run` then lists `mesh fitted to W×D×H m (asked …)`: match `stroke.along`
spacing and placements to the fitted size. Image models follow shape words better than numbers, so
say the proportions in the description too ("a long, low fence section, about three times as wide as
tall").

`place_world_prop{prop_id, x, z, yaw?, offset_y?, variant?, blocks?}` stands ONE prop at one point of the
open world — a well in a village square, a signpost at a crossing, a lone rock. Use it for single,
deliberate landmarks; a wood or a field of stones is `scatter` on an area, a row of lamps is
`along` on a road. `yaw` 0 up to (not including) 360 degrees, `offset_y` −50 … 50 m (lift or
sink it), `variant` a whole variant index of the prop (leave it out and the placement picks one; an index past
the prop's variant count wraps around to the first again).
`x`/`z` keep two decimals. Values outside these are refused, never rewritten. A world prop is
decoration unless it blocks (`blocks` true/false on the placement; left out = the library prop's
own setting) — then walkers go around it. The result warns when it stands on impassable ground or inside
a room of a place — furniture of a room goes into that room (`place_room_prop`, `furnish_rooms`).
A place's open ground (inside its plot, outside its rooms — a village square) takes world props. A world
holds a limited number of them (the call is refused when it is full). `map_region` lists them as `prop <id> <prop_id> (x,z)`
(`· blocks <w>×<d> m` when it stops walkers).
`delete_world_prop{id}` removes ANY world prop placement (`wp_…`), also one that existed before
the run (the discard brings it back); one placed in THIS turn is refused there — use
`delete_created{kind: "world_prop", id}` for it.
`update_world_prop{id, patch:{x?, z?, yaw?, offset_y?, variant?, blocks?}}` moves, turns or
re-flags one (also one placed before the run); `variant` / `blocks` null goes back to the default.
`set_prop_blocking{prop_id, blocks, block_pad_m?}` switches a LIBRARY prop: every world prop
placement of it that does not say otherwise follows. An along row is different — it blocks only
with its own `blocks: true`, whatever the library says. `block_pad_m` −0.2 … 0.5 grows (or
shrinks) the footprint on every side, for placements and for blocking along rows of the prop.
Every terrain area painted later (`z_order`, then paint order) hides any `scatter` and
`stroke.along` instances of earlier areas whose point lies inside its polygon, so give an area with
`along` rows a `z_order` at least as high as overlapping ground.

For props inside rooms of a place: `list_room_props{location_id, room_id?}` lists every placement
with its `<place_id>`, `<prop_id>`, `(x, z)`, `yaw`, size and optional `label`;
`move_room_prop{location_id, room_id, place_id, x?, z?, yaw?, to_room?}` moves or turns an existing
placement (or transfers it to `to_room` with new `x` and `z`);
`remove_room_prop{location_id, room_id, place_id}` removes one placement (also one that existed
before the run).

## Terrain kinds — new ground

`add_terrain_type{kind, name, color, passable?, speed_factor?, water?, surface?, undergrowth?,
undergrowth_style?, overlay?, applies_inside_places?}` adds a NEW kind
to this world when none of the existing ones fits (cobblestone, salt flat, peat bog). Use it only
then: the shipped kinds cover most ground. An existing kind — shipped or the world's own — is
never changed here (that changes every area of it world-wide; the terrain editor does it), so
naming one is refused.
- `kind` — the id: lower-case letters, digits, `_` or `-`, at most 40 characters
  (`demo_cobble`); anything else is refused.
- `name` — what the map shows ("Cobblestone"), at most 60 characters. `color` — `#rrggbb` on the
  schematic map.
- `passable` — `false` for ground nobody can walk on (default `true`). `speed_factor` — walking
  pace 0 … 2 with two decimals (1 = normal, 0.5 = half speed; default 1).
- `water` — makes the kind a water surface: `{}`, or `{"water_depth_m": 2, "shore_ramp_m": 4}`
  for how deep its bed lies and how wide the shore ramp is (the defaults every area of it inherits).
- `surface` — the ground texture, a kind of `list_catalog{name: "surface_kinds"}`; leave it out
  for the default ground.
- `undergrowth` — how much grows on this ground by itself, without any scatter: 0 … 1 with two
  decimals (0.3 a lawn, 0.6 a wood floor, 1 the densest; leave it out for bare ground).
  `undergrowth_style` — WHAT grows there: `grass` (the default), `meadow` (grass with flowers
  and tall grass), `forest` (ferns, leaf litter, mushrooms), `scrub` (dry grass, low bushes),
  `rocky` (pebbles and small stones), `reeds` (reeds and sedge for shores and marshes). It
  shows only where `undergrowth` is set. Trees and props are still `scatter` on an area.
- `overlay` — `true` for a kind that only changes who may walk there (a fence line, a slow zone):
  the ground beneath keeps its kind, texture and scatter. An overlay has no `water` and no
  `surface`. `applies_inside_places` `true` (overlay only) makes an impassable one block inside
  places too.
Every value is stored exactly as sent or refused. The kind is usable at once in
`add_terrain_area`, `water.bed_kind` and a place's `terrain`. `delete_created{kind:
"terrain_type", id: <kind>}` removes one this run added — refused while an area (also as its water
bed) or a place still uses it.

## Height areas — hills and hollows

`add_height_area{polygon, height_m, falloff_m?, label?, shape?, roughness?, ridge_wave_m?}`,
`update_height_area{id, polygon?, height_m?, falloff_m?, label?, shape?, roughness?, ridge_wave_m?}`.
`height_m` −300 … 300 (negative = hollow); `falloff_m` = over how many metres the ground climbs
there (gentle hill 30–80, plateau edge 5–10, 0 = a vertical wall). Only when the task asks for
relief.
`shape`: `plateau` (default — straight ramp, flat top), `hill` (a soft dome: the ramp eases in
and out) or `mountain` (a rugged massif with ridges and gullies, never higher than `height_m`).
For a mountain give a wide `falloff_m` (about the polygon's half width, so it rises to a summit),
`roughness` 0–1 (default 0.6; how deep the gullies cut) and `ridge_wave_m` 16–800 (default 160;
the spacing of the largest ridges — smaller = more, narrower ridges). A negative `height_m`
mountain is a canyon land. Mountain flanks are steeper than walkers climb: keep paths and
places off them. `shape: "plateau"` removes the shape.

## Hard borders — what stops a walker

Three means and one rule, all with undo:
- A blocking prop: `place_world_prop{…, blocks: true}` (or `set_prop_blocking` on the library
  prop), and a blocking row: `stroke.along` `[{model, spacing_m, yaw_deg?, blocks: true}]`.
  The footprint is the shown variant's width × depth plus `block_pad_m` on every side — no rim
  is added. Gaps between the stations stay open: for a wall, `spacing_m` is at most the prop's
  length along the line; `yaw_deg 90` lays a prop's width along the line. A blocking row cannot
  have `reshuffle_min`.
- The overlay kind `barrier`: a stroke at least 0.3 m wide (a fence line) or a polygon. It
  changes only who may walk there.
- Inside a place, impassable ground does not stop anyone; blocking props and the world edge do,
  a barrier only with `applies_inside_places: true` (on the area, or as the kind's default).
- `set_walk_bounds{polygon}` — the world's edge: outside it nobody walks, no route leads and no
  click lands. `null` removes it; the result counts places / areas / props left outside (a point
  on the edge counts as inside). Send the ring without repeating the first point at the end.

Gaps: NPC routes pass gaps from 1.6 m on, the player from 0.6 m. Every write that adds a
blocker warns when it blocks a doorway (2 m in front of a door), a gate or a standing figure
(`it blocks the doorway of <id> "<name>" at (x,z)`, `… the gate of …`, `character "<name>"
stands in it …`) — move or shorten it.

Work in this order: build the borders → `check_enclosure{from: [x, z]}` from inside → close
every `leak at (x,z) width <w> m` → check again until `sealed: yes`. `bounds` limits the search
box, `walk_bounds: false` leaves the world edge out (to see what the walls alone hold).
The answer is `sealed: yes — <A> m² reachable from (x,z); closed by prop <n>, barrier <n>,
bounds <n>, place <n>, terrain <n>` (how many wall cells of the 0.25 m search grid each kind of
border supplies: blocking props and rows, barrier areas, the world edge, the hulls of fenced
plots and buildings, impassable ground) or `sealed: no — <k> leaks; …` with one `leak at` line each. `sealed: no — 0
leaks` with `the reached ground runs out to the search box` means there is no single gap to name:
the ground is open on a whole side — build that side, or pass smaller `bounds` around the yard.
`start point is not walkable: <kind>` means `from` stands in a wall (prop, barrier, place,
terrain) or outside the edge (`bounds`) — start a step further inside.
Read-back: `map_region` marks areas `· blocks <n>` (blocking along rows) and `· barrier` and
lists `walk bounds <n> points bbox (x0,z0)-(x1,z1)` (with `"polygons": true` also the ring
when it is short; a long ring is only readable as that box — send the whole ring again to change
it); `get_area` shows `barrier: applies_inside_places=<true|false> (area|kind default)` (for a
passable overlay `overlay: …`) and `blocks=true` on an along row; `world_overview` names the
walk bounds and counts blocking world props.

## Composition

- In an empty world call `set_build_bounds{min_x, min_z, max_x, max_z}` first (as build area for
  a small village: e.g. -100 … 100 on both axes is fine — the village itself is 80–120 m across;
  each side 50 … 20 000 m); every later write warns
  when it leaves that box (`… lie outside the build bounds`) — a warning, never a refusal. In a
  built world the extent is shown and the box is optional. Calling it again replaces the box and
  counts what already lies outside; it is not world data — neither the discard nor a rolled-back
  turn resets it (`world_overview` shows the current box).
- Every entrance (house door) gets a path (`add_terrain_area` kind `"path"`, a stroke 2–3 m wide)
  leading to the village lane or square — `check_run` checks for a path within 10 m of every
  entrance using terrain kind `"path"` (and `"road"` when the world's terrain catalog defines it).
  Open ground between houses gets `scatter` (trees, bushes) or `along` rows (fences, lamps).
- Compose, do not tile: a handful of large, well-placed shapes reads better than fifty small ones.
- Use water, rock or a dense forest belt as the world's edge.
- A meadow is terrain, not a location — create a place only where the task asks for one.
- `delete_created{kind: "terrain" | "height", id}` removes an area this run created, in this turn
  or an earlier one.
- `delete_area{kind: "terrain" | "height", id}` removes ANY area, also one that existed before
  the run (a wood that has to give way to a lake); the discard of the run brings it back
  exactly. An area created in THIS turn is refused there — use `delete_created` for it.

## Which tool for which map change

| what the task asks for | tool |
|---|---|
| a terrain area (kind, label, polygon or stroke, z_order) | `add_terrain_area` — a water `stroke` flows forward unless it sends `"water": {"flow_along": ""}` (still water) |
| a hill, mountain, plateau or hollow (polygon, height_m, falloff_m, shape, label) | `add_height_area` |
| move or turn an existing location | `place_location{id, x, z, yaw}` |
| a new place on the map | `create_location{data: {name, description, indoor, danger_level}, x, z, yaw, boundary}` (`read_manual locations`) |
| painted ground that has to give way | `delete_area` per area that has to go — never a blanket wipe |
| move, turn or (un)block one world prop | `update_world_prop{id, patch}` |
| make a library prop stop walkers everywhere | `set_prop_blocking{prop_id, blocks, block_pad_m?}` |
| the world's edge | `set_walk_bounds{polygon}` (`null` removes it) |
| is an area closed for walkers, where are the gaps | `check_enclosure{from, bounds?, walk_bounds?}` |
