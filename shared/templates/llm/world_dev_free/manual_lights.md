# Manual: lights (lamps, lights without a model, lit windows, the light budget)

Light in the 3D world comes from four sources: a LIBRARY PROP that carries a light (a lantern, a neon
sign — every placement of it shines), a LIGHT WITHOUT A MODEL on the world plane or in a room (coloured
fill, the cone out of a doorway, the spill of a sign whose mesh is elsewhere), the LIT WINDOWS of a hull
at night, and the atmosphere (sun, sky, ambient — manual `atmosphere`). Every write here has undo;
values out of range are refused, never clamped.

## The light object

Every light tool takes the same object:

| Key | Values |
|---|---|
| `color` | `"#rrggbb"` — required |
| `intensity` | 0.05…100 (default 1.5) — the light on the GROUND falls with the square of the height: for a clearly lit patch below, intensity ≈ 1.25 × height² (2.5 m → 8, 4 m → 20, 6 m → 45); a sign or lamp that mainly shows itself (halo, a soft wash on the wall behind) 3–6 |
| `range_m` | 0.5…40 m (default 4) — where the light has faded out |
| `kind` | `omni` (default, shines all around) or `spot` (a cone) |
| `dir_deg` | spot only: compass bearing of the cone, 0 = south (+z), 90 = east (+x), 180 = north, 270 = west; on a prop it turns WITH the placement (relative to the prop's front), on a room light with the room |
| `pitch_deg` | spot only: −90 (straight down, default) … 0 (level) … 90 (straight up) |
| `cone_deg` | spot only: full opening angle 10…120 (default 60) |
| `flicker` | `none` · `candle` (soft) · `fire` (lively) · `neon` (steady with a faint hum and rare short outages) · `pulse` (slow breathing, about 3 s) · `buzz` (a failing tube, stutters all the time) |
| `when` | `always` or `night` (off by day, follows the night factor of the atmosphere) |
| `glow_m` | 0…2 m — the visible halo around the source (default: 0.1 on a prop, 0 on a light without a model) |

Spot keys on an omni light are refused. Colour words, units in strings and other keys are refused.

## set_prop_light — the light of a library prop

`set_prop_light{prop_id, variant?, light|null}` — stored on ONE variant of the prop (default: the
primary one; `find_props` shows the light of every variant). A placement without a pinned `variant`
picks one of the active variants by its id — so set the light on EVERY variant a placement may show,
or pin `variant` in `place_world_prop`; `map_region` shows the light each placed prop really has. Every placement of that variant shines, in every room and
on the world plane. `null` removes the light. Two keys only props take:

- `points`: 1…24 points `[u, v, w]` — fractions of the prop's box (u = width, v = height, w = depth;
  0…1 inside, −0.5…2 allowed). The light shines from their centre; the halo is drawn on each point.
  A lantern: `[[0.5, 0.9, 0.5]]`. A neon band along the top edge: 6–10 points on `v 0.95`.
- `lamps`: 1…3 — splits the points into that many separate lights along their longest spread (a 4 m
  band with `lamps 2` = its left and right half). Each lamp gets `intensity / lamps`. Use 2–3 for long
  signs and light bars; a single small lamp stays 1. Needs at least as many points as lamps.

A prop light changes the LIBRARY: every world that places the prop sees it. For a one-off light at one
spot use `place_light` instead.

## place_light / update_light / delete_light — lights without a model

On the world plane: `place_light{light, x, z, height_m?, label?}` — world metres, `height_m` above
the ground (−5…60, default 2.5). The id starts with `wl_`; `map_region` lists them.

In a room or on a place's open ground: `place_light{light, location_id, room_id, at:[x,z], height_m?,
label?}` — `at` in metres from the room's min corner (inside its w×d), on the ground (`room_id
"__ground__"`) in the place's own frame like ground props. `height_m` counts from that room's floor
(upper storeys included). At most 40 per room. `get_location` lists them per room with their ids.

`update_light{id, location_id?, patch:{…}}` — a world light by id; a room light with its location_id.
`patch.light` changes only the light keys it names (`{"intensity": 3}` keeps the colour); switching
`kind` to `omni` drops the spot angles. Position: `x/z` for a world light, `at` for a room light.
`delete_light{id, location_id?}` removes one (also one from before the run; the discard restores it).

## Lit windows at night (window_glow)

A hull's windows can light up at night — emission in the glass, no real light, no cost per window.

- `build_hull{location_id, style, window_glow?}` or `update_location{id, patch:{map3d:{window_glow}}}`
- `window_glow` = `{fraction 0…1, palette?, strength?, seed?}`: `fraction` = share of windows lit
  (0.4 = 40 %), `palette` `warm` · `cold` · `colorful` or a list of 1…8 `"#rrggbb"`, `strength`
  0…8 (default 1.5; 1 = a quiet glow, 3+ shines with bloom), `seed` = which windows (default: from
  the place id, so two towers differ).
- A hull style may bring its own `window_glow`; the place's value overrides it key by key;
  `window_glow {}` removes the place's override (back to the style).
- Only at night (the same night factor that switches `when: night` lamps). By day every window stays
  dark. Hulls built before this feature carry no window cells: `build_hull` the place again once.

## The light budget — real lights, halos and light pools

A client can afford only a limited number of REAL lights at once (lights that brighten the ground,
walls and figures). The world setting `set_atmosphere{light_budget: 6…32}` sets how many; the player's
graphics option can lower it (low 6, medium 16, high 32).

- Unset (the default): the client keeps today's choice — the six nearest lamps, nothing else changes.
- Set (even to 6): the client ranks every light by its EFFECT at the camera and the avatar — brighter
  and wider lights first, nearer ones first, lights in view before lights behind — and fades lights in
  and out softly. A light beyond the budget keeps its halo and gets a cheap light pool on the ground
  under it (a soft coloured disc), so a busy street still reads as lit.
- A dense neon street wants `light_budget 16–24`; a village with a few lanterns needs none.

`check_lights{min_x, min_z, max_x, max_z, budget?}` (read-only, box sides up to 1000 m) counts every
light that reaches each 10 m cell and names the cells with more lights than the budget, with the lights
that are drawn only as halo + pool there (ranked from the cell centre like the client does). Try another
`budget` without writing it. Fix an overloaded cell by fewer or weaker lights, `lamps 1`, a `when:
night` light that need not burn by day, or a higher `light_budget`.

## Recipes

- Lantern on a post: `set_prop_light{prop_id, light:{color:"#ffb060", intensity:2, range_m:6,
  flicker:"candle", when:"night", points:[[0.5,0.92,0.5]]}}` (a 2.5 m post; raise `intensity` to 8 for a lit circle on the ground)
- Neon sign, two tubes: `light:{color:"#ff2fa8", intensity:4, range_m:7, flicker:"neon", glow_m:0.15,
  points:[[0.1,0.6,0.5],[0.3,0.6,0.5],[0.7,0.6,0.5],[0.9,0.6,0.5]], lamps:2}`
- Street lamp cone: `light:{color:"#e8f0ff", kind:"spot", pitch_deg:-90, cone_deg:70, intensity:45,
  range_m:12}` on a 6 m mast (4 m: intensity 20, range 8)
- Door spill into an alley (world light at the door, cone outwards): `place_light{x, z, height_m:2.2,
  light:{color:"#ffcf80", kind:"spot", dir_deg:<bearing out of the door>, pitch_deg:-35, cone_deg:80,
  intensity:3, range_m:8}}`
- Coloured fill of a courtyard: `place_light{location_id, room_id:"__ground__", at:[x,z],
  height_m:6, light:{color:"#3050ff", intensity:1.5, range_m:18, flicker:"pulse"}}`

## Checklist

1. Lamps that belong to a prop: `set_prop_light` once on the library prop.
2. Light without a model only where no prop fits (fill, spill, cones).
3. A tall building with windows: `window_glow` on `build_hull`.
4. A dense street: `check_lights` over its box; set `light_budget` or thin the lights.
