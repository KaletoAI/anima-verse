# Manual: weather (rain, wet streets, puddles, shelters)

Rain is part of the world's look: `set_atmosphere{weather}`. It is drawn by the 3D client (drops, a veil in
the light of lamps and signs, wet dark ground, standing puddles that mirror the neon, the sound of rain).
Nothing set = no rain, dry ground, silence — exactly as before. Every write has undo.

## set_atmosphere{weather}

`weather: {mode, rain?, wetness?, wind_deg?, wind?}` — sent keys are merged into the stored weather,
`weather: null` switches it back off. Out-of-range values are refused, never clamped.

| Key | Values |
|---|---|
| `mode` | `off` (default: nothing drawn) · `fixed` (always this state) · `season` (rains only while the season's weather is "rain"; snow is drawn dry for now) |
| `rain` | 0…1 — drizzle (0.1–0.2), steady rain (0.4–0.6), downpour (0.9–1). Drives the number of drops, the veil, the sound and how full the puddles get. Default 0.5 |
| `wetness` | 0…1 or `null` — how wet ground, walls and props look. `null` (default) = as wet as it rains. May be set with `rain: 0` — "after the rain" |
| `wind_deg` | 0…360 — the direction the drops drift TOWARD: 0 = south (+z), 90 = east (+x), 180 = north, 270 = west |
| `wind` | 0…1 — how slanted the drops fall (0 = straight down, 1 = a storm). Default 0.2 |

ONE TRUTH: with `mode: fixed` the weather every character and prompt sees is "rain" while `rain` > 0 —
figures talk about the rain they stand in. `rain: 0` with wetness reads "dry — wet streets after the rain".
With `season` (and `off`) the prompt weather stays the season's.

Atmosphere zones have a weather of their own (`set_atmosphere_zone{weather}`, manual `atmosphere`, Zones): figures
talk about the weather of the zone they stand in, outside every zone about the world's. Where it should not always
rain, use `season` instead of `off`: with `off` a figure can talk about the season's rain while none is drawn;
`season` keeps talk and picture in step.

Changes fade in over about 10 seconds on the client.

## Puddles per ground: add_terrain_type / update_terrain_type{puddles}

`puddles` 0…1 = the share of that ground which holds standing water once the world is wet (`null` or 0 =
none). The client lays a fixed noise pattern in world coordinates, so the puddles stay where they are.
Guide values: asphalt / street 0.5–0.7, cobbles 0.3–0.4, packed earth 0.2–0.3, grass 0.1, a metal grating,
sand or water 0. The puddles fill with `wetness` and ripple while it rains.

## Shelters: set_prop_shelter / shelter on world props

- `set_prop_shelter{prop_id, shelter}` — a LIBRARY prop that keeps the rain off (awning, canopy, bus
  stop roof, bridge, viaduct): under its footprint no drops fall and the ground stays drier. Every placement
  follows it, in places and on open ground.
- `place_world_prop{…, shelter}` / `update_world_prop{id, patch:{shelter}}` — true/false overrides the
  library's flag for that one placement, `null` follows the library again.
- Rooms with a roof never see rain: a camera or avatar inside a building hears the rain only muffled.
- `find_props` marks shelters "rain shelter", `map_region` marks placed ones "shelter".

## Recipes

1. A city where it always rains (the neon quarter):
   `set_atmosphere{preset: "rain_night"}` (or `weather: {mode: "fixed", rain: 0.6, wind_deg: 90, wind: 0.3}`
   on your own look), then `update_terrain_type{kind: <street kind>, puddles: 0.6}`, gratings stay 0,
   awnings and canopies `set_prop_shelter{prop_id, shelter: true}`.
2. After the rain: `weather: {mode: "fixed", rain: 0, wetness: 0.7}` — no drops, no sound, the streets
   still shine and the puddles stand.
3. Rain only in autumn: give the autumn season the weather "rain" in the calendar (Setup → Calendar), then
   `weather: {mode: "season", rain: 0.4}` — the other seasons stay dry.
4. Rain in one quarter only: the world on `weather: {mode: "season"}`, the quarter a zone with `preset: "rain_night"`
   (manual `atmosphere`, Zones).
5. Switch it off: `set_atmosphere{weather: null}`.

Check: `world_overview` (atmosphere line, weather part; terrain kinds show "puddles"), `map_region` (a
"weather:" first line for the world, the weather of each zone, puddles on areas, shelters on world props).
