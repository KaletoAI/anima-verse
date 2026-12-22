# Manual: signs (neon signs from a description)

`create_sign` builds a neon sign as an ordinary LIBRARY PROP: real glass tubes in the shape of the
letters, a case, its own light. The server builds it at once, without any image model — it also works
when media are off. Afterwards it is a prop like any other: `place_world_prop`, `place_room_prop`,
`set_prop_light`, undo. At most 24 signs per run; the same sign may be placed as often as you like.
Values that do not fit are refused, never clamped.

## create_sign

| Key | Values |
|---|---|
| `name` | the library name, e.g. `"Ramen sign"` — required |
| `text` | up to 24 characters, `\n` = a new line: A–Z, ÄÖÜß, 0–9, `. , : ! ? - _ / + = ' " * # % ( ) & € $`. Lower case is drawn as capitals. |
| `glyphs` | up to 6 drawings, alone or after the text: `arrow_right` `arrow_left` `arrow_up` `arrow_down` `heart` `star` `circle` `bolt` `cup` `glass` `pill` `cross` `eye` `hand` `moon` `note` `fish` `diamond` `flame` `key` `bowl` `square` `triangle`; one frame around the whole sign: `frame_rect` `frame_round` `frame_double` |
| `form` | `band` flat on the wall (default) · `blade` sticks out from the wall, readable from both sides · `box` lit case with printed letters · `vertical` tall and narrow, one letter per row · `roof` free-standing letters on a frame |
| `size_m` | `[width, height]`, 0.2…12 m each — required. A blade's width is how far it sticks out. |
| `colors` | 1…3 tube colours `"#rrggbb"` — required. Line 1 takes the first, line 2 the second …, glyphs the second, a frame the last. A box: panel colour first, then the letters. |
| `mount` | `wall` (default) · `floor` · `roof` — floor and roof stand on two legs (the lowest fifth of the height); form `roof` never hangs on a wall |
| `backplate` | `none` · `sheet` · `box` · `grid` (default: sheet for a band, box for blade and vertical, none for roof); `back_color` its colour |
| `style` | `tube` round letters (default) · `block` angular letters |
| `flicker` | `none` · `neon` (hum, a rare short outage) · `pulse` (slow breathing) · `buzz` (a failing tube, dropouts all the time) |
| `broken` | positions that stay dark: `[3]`; or `{"index": 3, "mode": "flicker"}` for one that buzzes. Counted from 0 over the text without line breaks (spaces count), then the glyphs. "HOTEL" with `[3]` reads HOT L. Not for a box. |
| `light` | normally leave it out: points along the tubes, colour, strength and range follow from the sign. An object overrides single keys (`{"intensity": 3}`, manual `lights`), `null` = no light |
| `variants` | `[{"colors": […], "back_color"?}]` — the same sign in more colours, as variants of ONE prop; pin one with `variant` when you place it |

Letters under 4 cm are refused: use a larger sign or a shorter text. Good sizes: a shop band 3 × 0.8 m,
a blade 0.9 × 2.4 m, a vertical hotel sign 0.8 × 4 m, roof letters 6 × 2 m.

## Hanging it

The front looks to +z at `yaw` 0 (south; 90 = east). `offset_y` is the height of the LOWER edge.
The result line names the distance of the origin from the wall: half the depth — band 0.06 m, vertical
0.08 m, box 0.11 m, blade half its width. So a band on a wall that faces south at z = 10 stands at
`z 10.06, yaw 0, offset_y 3`; the 0.9 m blade at `z 10.45, yaw 0`, its faces looking east and west.
In a room use `place_room_prop`.

## On a building: attach_sign

For a place with a floor plan do not work out coordinates — name the wall:
`attach_sign{location_id, prop_id, edge, at, storey, offset_m?, variant?}`

- `edge` — the outline edge of the building; `build_hull`, `attach_sign` and `get_location` list them:
  `edges: 0 N 12 m, 1 E 9 m, 2 S 12 m, 3 W 9 m`. `at` 0…1 along it (the whole sign must fit).
- `storey` — 0 = ground floor (the sign hangs under the storey's ceiling, over the door), 1… = centred in
  that storey, `"roof"` = standing on the edge of a flat roof (the only place for mount `roof`/`floor`).
- `offset_m` — metres up or down from there.

The sign belongs to the building: it moves, turns and is rebuilt with it, keeps clear of the
building's own air conditioners and pipes, and is no obstacle. `build_hull{signs: […]}` hangs a whole list
at once. Change one with `attach_sign{location_id, id, …}`, take it off with `detach_sign{location_id, id}`;
`map_region` lists the hung signs under their place. Up to 24 per building; two may not overlap. A
sign above the storeys of the floor plan hangs in the air until the hull is built (media on).

## update_sign

`update_sign{prop_id, …}` changes only the keys you send and rebuilds at once; every placement shows it.
With several colour variants, text and form go to all of them, colours need `variant`. A light you set
with `set_prop_light` stays, unless you send `light`. `find_props{"tag": "sign"}` lists every sign with
its text, form and colours; `map_region` shows them where they hang.

## A street of signs

Every sign carries a light, but only the strongest near ones are real lights — the others keep their
glowing tubes, halo and a soft pool on the ground. For a dense street set
`set_atmosphere{"light_budget": 16}` and look with `check_lights`. Mix forms and heights: bands above the
doors, blades between them, one tall vertical, roof letters far up; two or three colours per street;
one or two broken signs, not all.
