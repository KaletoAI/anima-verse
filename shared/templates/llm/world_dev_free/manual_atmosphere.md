# Manual: atmosphere (how the world looks)

Two world settings shape the LOOK of the 3D world: the atmosphere (light, sky, fog, bloom) and the far
backdrop at the horizon. Both are pure optics — nothing here moves the game clock, changes who can walk
where or what an NPC knows. Every write has undo. `world_overview` shows both. An area can have
an atmosphere of its own: see Zones.

## set_atmosphere

`set_atmosphere{preset?, visual_hour?, daylight_max?, sky?, ambient?, fog?, bloom?, tonemap?, light_budget?, weather?}`

- `preset` first: `default` (today's look), `neon_night`, `rain_night`, `overcast`, `dusk`. Naming a preset STARTS
  OVER from it: every single value stored before is dropped, then the groups of the same call are laid on
  top. `preset: null` = no preset (the defaults).
- Without `preset` a call patches: a group you send is merged key by key into the stored one (nested
  objects too); a key you leave out keeps its value. A group sent as `null` goes back to the
  preset/default as a whole.
- Out-of-range values are refused, never clamped. Colours are `"#rrggbb"`.
- Nothing set (or only `preset: "default"`) = the world looks exactly as before.

| Group | Keys and ranges |
|---|---|
| `visual_hour` | `"follow"` (the clock), a fixed hour 0…24, or a range `[from, to]`: the whole game day is drawn as the span from → to, forward past midnight when to < from (`[20, 4]` = an eight-hour night that never ends) |
| `daylight_max` | 0…1 — the most daylight the sun may give (1 = today; 0.15 = smog, noon at most dusk). Lamps that switch on at night follow it |
| `sky` | `horizon_day`, `horizon_night` (colours), `zenith_day`, `zenith_night` (colour or `null` = the horizon darkened as today), `stars`, `moon` (true/false), `horizon_glow` `{color, strength 0…2}` or `null` — the light dome of a city above the horizon |
| `ambient` | `day` and `night`, each `{sky, ground, intensity 0…4}` — the hemisphere light from above (sky) and below (ground); defaults day 1.55, night 0.35 |
| `fog` | `color` (`null` = the horizon colour), `start_m` / `end_m` 5…600 (start below end), `density` 0…1 (the most fog can cover; 1 = solid), `height` `{height_m −50…300, falloff_m 1…300}` or `null` — ground fog: full below `height_m`, thinning over `falloff_m` above |
| `bloom` | `enabled`, `intensity` 0…4, `threshold` 0…4 (brightness where shining starts), `softness` 0…1 (how wide the halo spreads) |
| `tonemap` | `mapper` `linear` (today) · `filmic` · `aces` · `agx`, `exposure` 0.25…4 |
| `light_budget` | whole number 6…32 — how many real lights a client draws at once (`null` = unset, today's six nearest); see manual `lights` |
| `weather` | `{mode off·fixed·season, rain 0…1, wetness 0…1 or null, wind_deg 0…360, wind 0…1}` — rain, wet ground and puddles; see manual `weather` |

Presets at a glance:
- `neon_night`: fixed 23:00, light budget 16, daylight max 0.15, violet smog sky (no stars, no moon) with a petrol city
  glow, fog #2a1638 15–140 m density 0.92, bloom on (0.9 / threshold 0.9 / softness 0.6), AgX × 1.15.
- `overcast`: the clock runs, daylight max 0.6, grey sky, no stars or moon, fog 60–360 m, filmic.
- `dusk`: fixed 17:36, warm horizon glow, fog 120–450 m, soft bloom, filmic.
- `rain_night`: `neon_night` plus steady rain — weather fixed, rain 0.5, wind 0.25 toward 90° (east).

### How the values act

- The fog distance counts from the point the camera looks at (the avatar when walking), not from the
  lens: zooming out does not drown the scene, and `start_m` is "clear sight around the focus".
- Inside a room (not the open ground) the outdoor fog is replaced by today's far haze; the room's own
  `ambience` (daylight, tint) still applies on top of the atmosphere.
- Keep `fog.color` close to the horizon colour of the hour you show: the far ground fades into the fog
  colour and meets the sky at the horizon — a different colour draws a visible line there. `null`
  (the default) always matches.
- `density` below 1 lets far things show through a little — lit windows and signs stay readable.
- Height fog needs the full-screen fog pass; it costs a little more than plain distance fog.
- `visual_hour` only changes what is DRAWN: the game clock, schedules, NPC plans and every prompt keep
  the real time. A shop that opens at 9 opens at 9 in a world drawn at 23:00 forever.

### Bloom, tone map and emission (neon)

Without bloom every colour above 1 is cut to white at its own edge. With bloom on and `agx`, `aces`
or `filmic` a bright surface shines past its outline and keeps its colour.
- Prop GLBs: emission strength (emissive × `KHR_materials_emissive_strength`) **1** = a lit sign
  without halo, **2–3** = a clear neon halo, **4–5** = strong; above about 6 even AgX washes the core
  towards white. With `threshold` 0.9 a surface starts to shine at about emission 1.
- Glow ground (surface class `glow`, strength 0…5): 1.5–2.5 for neon strips and lit paving, 3+ for
  lava or reactor light.
- Lower `threshold` (0.6–0.8) makes lamps and bright windows shine too; raise it (1.2–2) when only the
  strongest emitters should. `intensity` 0.6–1.2 is the useful range, `softness` 0.5–0.8 for smog.
- `exposure` brightens everything before the tone map: 1.1–1.3 for a dark night world so it does not
  sink into black; keep 1 with `linear`.

## Zones: set_atmosphere_zone / delete_atmosphere_zone

A zone is an area with its own look and weather, laid over the world's. One world can hold a rainy neon
quarter and a normal daytime countryside.

`set_atmosphere_zone{id?, label?, polygon | from_area, blend_m?, priority?, preset?, …groups}`

- Without `id` a new zone: `label` (1…80 characters, only admins see it) and ONE outline are needed. With `id`
  only what you send changes. `world_overview` and `map_region` show the ids. At most 32 zones.
- `polygon`: 3…64 points `[x, z]` in world metres, in order around the area, without the closing point. It may
  be concave, but must not cross itself.
- `from_area`: a terrain area id or a list of ids (no height areas). The outline is COPIED: moving the area later
  does not move the zone. One area keeps its shape, several become the convex hull around all of them. More than 64
  points are simplified.
- `blend_m` 0…300 (default 80): the look fades to the world's over this distance OUTSIDE the outline. 60…150
  suits a walk, 0 is a hard edge.
- `priority` whole number −100…100 (default 0): where zones overlap, the higher one lies on top. Equal ones mix.
- Look: the same groups, ranges and `null` rule as `set_atmosphere`. What a zone does not set it INHERITS from
  the world; a group sent as `null` inherits again. Naming a preset starts the zone's own values over;
  `preset: null` = no preset, all inherited.
- `preset: "default"` in a zone = today's look with nothing inherited: a normal island in a neon world.
- A change of the world's atmosphere that would break a zone (its inherited fog end falls below its own start) is
  refused and names the zone. Give the zone its own `start_m` and `end_m`, or change it first.

`delete_atmosphere_zone{id}` removes one; its area has the world's look again.

Recipe "two worlds in one", a neon quarter in a normal country:
1. The world stays on the clock: `set_atmosphere{preset: null, weather: {mode: "season"}}`.
2. The quarter becomes ONE zone: `set_atmosphere_zone{label: "Neon quarter", from_area: [<its terrain areas>],
   preset: "rain_night", blend_m: 120}`.
3. `map_region` of the quarter: check the zone line and its weather.

## set_backdrop

`set_backdrop{style, section?, arcs?, height_m?, tower_min_m?, density?, seed?, palette?, air_traffic?, air_traffic_density?}` — the
silhouette at the horizon (no collision, never reachable, it rides with the camera). The horizon can be split into
SECTIONS, each with its own directions, style and dials.

- `style`: `mountains` (a ridge ring), `skyline` (city towers) or `off`. `off` alone switches the whole backdrop
  off and keeps every dial for later; `off` with `section` REMOVES that section. It takes no other key.
- `arcs` — compass words `N, NE, E, SE, S, SW, W, NW` (each 45°, neighbours join), `[]` = all around (only for
  the only section). A direction belongs to one section; directions without one stay empty.
- `section` — which one you mean: its number (`world_overview` shows it), a direction it holds (`"N"`), or `"new"`.
  - No or one section: leave it out; the call sets up or changes that one. Send `section: "new"` to put a second
    one beside it.
  - Several: `section` is needed to change one. Without it, `arcs` with only free directions make a new one.
  - Taking a direction from another section is refused: change that section's `arcs` first.
  - After a removal the numbers move up.
- `height_m` 20…300 — the ridge height, for a skyline the TALLEST tower (default 120).
- `tower_min_m` 10…290 — skyline only, the lowest tower; at least 10 m below `height_m` (default 30).
- `density` 0.05…1 — skyline only, the share of the horizon built up (1 = a closed wall; default 0.6).
- `seed` 0…4294967295 — which silhouette; the same seed draws the same one on every client.
- `palette` — skyline only, 1–6 colours of the lit sign panels; `null` = pink, cyan, amber, green.
- `air_traffic` 0…6 — skyline only, lanes of flying cars over and between the towers, chains of lights at
  night (default 0 = none; 2–3 look busy). `air_traffic_density` 0.05…1 — how full a lane is (default 0.4).
- Any key `null` = back to its default; a key you leave out keeps its value.

Where two sections touch they overlap a little, so the horizon has no gap; mountains stand in front of a skyline.
Next to an empty direction a silhouette sinks to the ground.

Recipe "mountains in the north, city in the south":
1. `set_backdrop{style: "mountains", arcs: ["N", "NE", "NW"], height_m: 200}`.
2. `set_backdrop{section: "new", style: "skyline", arcs: ["S", "SE", "SW"], height_m: 150, tower_min_m: 40}`.
3. `world_overview` — one line per section. East and west stay empty; add `E` and `W` to one of them to close the ring:
   `set_backdrop{section: "N", style: "mountains", arcs: ["W", "NW", "N", "NE", "E"]}`.

The skyline is drawn behind the scene fog with its own haze: a short fog (15–140 m) does not hide it.
At night its windows light up at random and a few towers carry a coloured sign panel — they shine with
bloom on. Mountains are fogged like the ground; with a short fog they fade out — use the skyline or a
longer fog for a visible ridge.

## Checklist for a mood

1. `set_atmosphere{preset}` closest to the mood.
2. Adjust the two or three values that matter (usually `fog.end_m`, `daylight_max`, a sky colour).
3. `set_backdrop{style}` if the horizon should show something.
4. `world_overview` — check the atmosphere and backdrop lines.
