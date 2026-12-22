# Manual: borders (what stops a walker)

The hard borders of the world: blocking props and rows, barrier areas, the world edge, and the check
whether an area is closed. Every write here has undo. Coordinates as in `map`: `x` east, `z` south,
metres.

## Blocking props and rows

`set_prop_blocking{prop_id, blocks, block_pad_m?}` switches a LIBRARY prop: every world prop
placement of it that does not say otherwise follows. An along row is different — it blocks only
with its own `blocks: true`, whatever the library says. `block_pad_m` −0.2 … 0.5 grows (or
shrinks) the footprint on every side, for placements and for blocking along rows of the prop.
`place_world_prop{…, blocks: true}` and `update_world_prop{id, patch:{blocks}}` set it on one
placement (`null` = follow the library). `map_region` marks a blocking placement `· blocks <w>×<d> m`.

## Barrier kinds

- `overlay` — `true` for a kind that only changes who may walk there (a fence line, a slow zone):
  the ground beneath keeps its kind, texture and scatter. An overlay has no `water` and no
  `surface`. `applies_inside_places` `true` (overlay only) makes an impassable one block inside
  places too.
The shipped overlay kind `barrier` is impassable; `add_terrain_type{…, overlay: true}` makes others.

## Means, edge and check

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

A place's outline closes too, unless it is `open_ground` (`read_manual{locations}`); the answer
names the closing places by id.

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
