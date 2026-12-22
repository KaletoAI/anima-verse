# Manual: buildings

Backdrop buildings fill a city: street fronts, skylines, container slums. Nobody can enter them,
they have no rooms, no figures and no chat — only an outside. Use them for every house the story
does not go into, and a real place (`create_location` + `set_room_layout` + `build_hull`) only for
the few that are entered. A backdrop building costs one step; a place costs many.

## `place_building`

```json
{"x": 20, "z": -14, "yaw": 0, "footprint": [12, 10], "storeys": 14, "style": "beton_neon",
 "party_edges": [1, 3], "shopfront": true, "window_glow": {"fraction": 0.4}}
```

- `x`, `z` — the MIDDLE of the building in world metres. `yaw` turns it: at 0 the front looks
  south (+z), 90 east, 180 north, 270 west. Turn the front to the street.
- `footprint` `[width, depth]`, each 3…60 m. The numbers are the outer faces of the walls: two
  12 m wide houses at x 0 and x 12 touch exactly.
- or `polygon` — 3…24 `[x, z]` points in metres AROUND x/z (not world coordinates), for corner
  houses. Edge `i` runs from point `i` to point `i+1`.
- `storeys` 1…30, each 3 m high. Vary the heights along a street (8, 14, 11, 18 …).
- `style` — from `list_catalog hull_styles`; `roof_form` one of the style's.
- `party_edges` — walls shared with a neighbour: no windows, no door. On a rectangle at yaw 0 edge 0
  is the back (north), 1 east, 2 the front (south), 3 west.
- `shopfront` — shop windows along the street on the ground floor.
- `balconies` `{"storeys": [1, 2, 3]}` as in `build_hull`.
- `signs` — neon signs on its walls or roof, a list of `{prop_id, edge, at, storey, offset_m?}` as
  in `attach_sign`; make them first with `create_sign` (read_manual signs). The hull keeps its air
  conditioners and stairs clear of them. The result line lists the edges with their direction.
- `window_glow` — which share of the windows is lit at night (read_manual lights).
- `blocks` — default true: walkers and routes go around it. A row of buildings whose walls touch
  closes a street like a wall, `check_enclosure` counts it.
- `seed` — picks another look of the same style. Leave it out: neighbours then differ by themselves.

## `place_stack`

```json
{"x": 40, "z": 5, "yaw": 90, "module": "container20", "columns": 3, "rows": 2, "levels": 3,
 "walkways": true, "stairs": true}
```

A stack of living boxes. `module`: `container20` 6.06 × 2.44 m and 2.59 m high, `container40`
12.19 m long, `capsule` 2 m wide, 4 m deep, 2 m high. `columns` 1…8 stand side by side along the
width, `rows` 1…4 behind each other, `levels` 1…8 on top. `gap_m` 0…3 between them (default 0.1).
`walkways` hangs a 1 m grating along the front (and the back with two or more rows) on every level
above the ground; `stairs` adds flights to it, or a ladder on the end without walkways. `colors` is a
list of up to 6 `#rrggbb`. Nobody walks on the gratings; the boxes block, the gratings do not.
The result and `map_region` also give the box WITH them (flights stand 1.72 m in front, a ladder 0.2 m
off the right end): keep signs and doors of a neighbour out of it.
`signs`, `window_glow`, `blocks`, `seed` as above; a sign's `storey` is the level.

## Change, remove, promote

- `map_region` lists every building with id, style, storeys, outline and its signs.
- `update_building{id, patch}` — the same keys; only what you send changes. `signs` replaces the
  whole list. A new size or style may leave a sign without its wall: then send `signs` again.
- `delete_building{id}`.
- `promote_building{building_id, name}` turns it into a real place on the same spot with the same
  look, also the same lit windows, and ONE ground floor room behind the door; the ground floor's front follows
  the new floor plan. Then divide it with `set_room_layout`, furnish it
  and describe it. Stacks cannot be promoted. The storeys above stay facade until the plan has them.

## With and without media

A building stands at once as a plain box in the colour of its walls with a grid of windows that light
up at night. With media on, Blender builds the full hull in the background (some seconds each): real
windows, balconies, fire escapes, roof tanks. Without media the box stays; `world_overview` counts
the boxes left and the admin builds them with one button in Game-Admin → Map → Buildings. Stacks and
signs are always complete at once.

Equal buildings (same style, size, storeys, options) share one model and cost the client almost
nothing. For a big quarter reuse a few sizes instead of inventing sixty.

Limits: 500 world props and buildings together; about 60 buildings per quarter keep it fluent.
