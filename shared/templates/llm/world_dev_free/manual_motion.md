# Manual: motion (screens, holograms, effects, moving props, viaducts and trains)

Everything here but the viaduct is an ordinary LIBRARY PROP, built at once without media: place it with
`place_world_prop` / `place_room_prop`, move, light and undo it like any prop. The game client moves it from the
world's clock, so everyone sees the same picture at the same moment, a frozen world stands still, and low graphics
shows the first picture. Signs, screens, holograms and effects share one limit of 24 new ones per run; the same one may be
placed as often as you like.

## create_screen

`{"name": "Noodle board", "size_m": [3, 1.7], "mode": "slideshow", "interval_s": 6, "transition": "fade",
"frames": [{"text": "RAMEN\n24 H", "colors": ["#ff2fa8"]}, {"glyphs": ["bowl"], "colors": ["#ffd23f"], "back_color": "#200818"}]}`

- `size_m` [width, height] of the picture, 0.3…20 m each. `mount`: `wall` (default), `floor` or `roof` — the last two
  stand on two legs, so the prop is a little higher than `size_m`.
- `frames`: 1…8 pictures, each ONE of
  - `{text?, glyphs?, colors?, back_color?, style?}` — letters and glyphs as in `create_sign` (read_manual signs), up to
    24 characters; always works;
  - `{image: {location_id, file}}` — a picture from a place's gallery, cut to the screen's shape and copied into it;
  - `{prompt}` — a picture made from your description; only with media on. Until it is there the screen shows an empty
    frame. Pictures cannot spell: put words into a text frame.
- `mode`:
  - `slideshow` — one picture after the other, `transition` `cut` (default) or `fade`;
  - `scroll` — the picture runs, `scroll: {dir: left|right|up|down, speed_mps: 0.05…3}`; several frames still change;
  - `ticker` — like slideshow, with a running line of text at the lower edge: `ticker: {text, color?, back_color?,
    speed_mps?}`, one line of up to 120 characters;
  - `flicker` — breathes and drops out now and then, like a tired tube.
- `interval_s` 1…120: how long one picture stays (default 6).
- `glitch` `none` (default) | `rare` | `often`: lines jump and colours split for a moment.
- `light`: as in `create_sign`; without it the screen lights its surroundings in the colour of the picture it shows. One
  screen is one light of the light budget.

A wall screen hangs like a sign: `attach_sign` puts it on a building's outer wall.

`update_screen{prop_id, …}` changes only the keys you send; `frames` replaces the whole list. Every placement of the
screen shows the change. To swap the pictures of a screen that already hangs, use this and nothing else.

## create_hologram

`{"name": "Koi hologram", "source": {"glyph": "fish"}, "size_m": [2, 2], "color": "#38e8ff", "mode": "turn"}`

- `source`: ONE of `{glyph}` (a glyph of read_manual signs), `{text}` (up to 24 characters) or `{prop_id}` — the shape of a
  library prop that has a model (no building, screen or hologram).
- `size_m` [width, height], 0.3…20 m. The shape keeps its proportions and stands on the lower edge.
- `mode`: `turn` (once around in `period_s`), `bob` (up and down) or `still`; `period_s` 2…120 (default 12).
- `flicker` (default true): the projection collapses for a blink now and then. `scanlines` (default true).
- It is see-through and stops nobody. If it stands on a plinth, place the plinth as a prop of its own
  (`set_prop_blocking`) and lift the hologram with `offset_y`.

`update_hologram{prop_id, …}` changes only the keys you send.

## set_prop_motion — a prop that moves

`{"prop_id": "…", "kind": "spin", "rpm": 90}` moves every placement of a library prop; `placement_id` (a world prop of
`map_region` or a room prop of `list_room_props`) moves one. A placement's own motion wins over its prop's: `kind: none` keeps
one placement still, `kind: inherit` lets it follow its prop again; `kind: none` with a `prop_id` stops the prop.

- `spin` — fans, ventilators: `axis` x | y | z (default y), `rpm` 1…300 (60), `reverse`.
- `sway` — lamps, cables, signs in the wind: `pivot` top (hangs, default) | bottom (stands), `axis` x (swings to front and
  back, default) | z (to the sides), `amplitude_deg` 0.5…30 (6), `period_s` 0.5…20 (3). The wind of `set_atmosphere` drives it:
  a fifth of the swing in still air and indoors, all of it plus a lean in a storm.
- `steam` — food stalls, vents: `at` [x, y, z] in metres of the prop before it is turned (x right, y up, z front, from the
  middle of its footprint on the ground; default its top), `size_m` 0.1…5 wide (0.5), `height_m` 0.3…15 (2), `amount`
  light | medium | heavy, `color`. Rain thickens it.
- `blink` — warning lights, traffic lights: `pattern` blink | double, `period_s` 0.4…20 (2), `on_share` 0.05…0.95 (0.5),
  `phase` 0…1 (two lights that take turns: 0 and 0.5); or `pattern: sequence` with `parts` and `seconds`, one part after the
  other: `{"kind": "blink", "pattern": "sequence", "parts": ["red", "green"], "seconds": [20, 15]}`. The light of the prop
  (`set_prop_light`) blinks along; a prop with neither a glowing part nor a light is refused.

`parts` (spin, sway, blink): material names of the model, so only the blades turn and not the housing. They turn about the middle
of those parts. A wrong name is answered with the names there are; without `parts` the whole prop moves.
Screens, holograms and effects move by their own tools. A moving prop blocks walkers where it stands, not where it swings.

## create_effect — steam and strings without a model

`{"name": "Manhole steam", "effect": "steam", "size_m": 0.8, "height_m": 3, "amount": "medium"}` — place it at the spot it rises
from; keys as in `steam` above, without `at`.

`{"name": "Lantern string", "effect": "lanterns", "length_m": 9, "sag_m": 0.6, "colors": ["#ff4a2a", "#ffb03a"]}`

- `effect`: `cable`, `lanterns` (they glow, and light the ground at night), `bunting`, `laundry`.
- `length_m` 1…30 along the prop's x axis (turn it with yaw), `sag_m` 0…5 and at most a third of the length, `colors` 1…6 in turn
  (not for a cable), `amplitude_deg` / `period_s` as in `sway`, `light` (lanterns only) as in `create_sign`.
- It hangs from its top edge: `offset_y` = height of the hooks minus the height the tool answers with.

`update_effect{prop_id, …}` changes only the keys you send; another `effect` is a new prop.

## place_viaduct, add_train_line — an elevated railway

`{"path": [[-60, -19], [60, -19]], "deck_height_m": 14, "width_m": 6, "pillar_spacing_m": 24, "pillar_size_m": 1.6,
"run_out_m": 300}` — no prop: it stands in the world by itself, at once.

- `path` 2…32 points [x, z] in world metres, at least 5 m apart, no turn over 90°; the corners are rounded.
- `deck_height_m` 4…60: the rails over the HIGHEST ground under the path; the deck is level. Houses under it must stay lower than the
  underside (1.2 m below the rails): a storey of a backdrop building is 3 m. The answer names what the deck cuts through.
- `width_m` 4.5…20; `track_count` 1 or 2 (two need 8 m).
- `pillar_spacing_m` 6…60, `pillar_size_m` 0.5…5, `pillar_offset_m` = where the first one stands behind the first point (default half
  a spacing). Pillars block walkers. The answer lists them all: shift them when one stands in a doorway, a gate or a house.
- `run_out_m` 0…600 carries both ends straight on, beyond the world's edge, until the haze swallows them. Without it the
  viaduct ends in the open and the trains come out of nothing: let it end behind houses instead.
- `style` concrete (default) | steel | brick.

`{"viaduct_id": "via_…", "interval_s": 180, "length_cars": 4, "speed_mps": 16}` lets a train pass every 3 minutes.

- `interval_s` 20…3600, `offset_s` (below the interval) shifts the beat, `length_cars` 1…12 of 18 m, `speed_mps` 2…60.
- `track` 1 or 2 and `direction` forward | back along the path: one line per track, so two tracks carry two lines.
- `lights` (default true): lit windows, and ONE light of the budget while it passes. `sound` (default true).
- `shake_lights` (default false): lamps under the deck tremble while the train is above them. `color` of the cars.

`update_viaduct` / `update_train_line` `{id, …}` change only the keys you send. `delete_scenery{id}` removes one, a viaduct after its
train lines. `map_region` and `world_overview` list them.

## add_flight_path — drones, flying cars, a blimp

`{"kind": "police_drone", "orbit": {"center": [0, -60], "radius": 22, "height": 16}, "count": 2, "speed_mps": 5, "searchlight": true}`:
two police drones circle opposite each other. `{"kind": "drone", "points": [[-40, 6, 12], [40, 6, 12]], "speed_mps": 4}` patrols a street.

- `kind` drone (1 m) | police_drone (red and blue flashes) | air_car (4.8 m) | blimp (40 m, belongs 60 m up or more).
- Either `points` `[[x, y, z], …]` (2…32) or `orbit` `{center: [x, z], radius, height}`. `y` and `height` are metres ABOVE THE
  GROUND, 1.5…400. Corners are rounded.
- `route`: `back_and_forth` (drones only, their default: they turn on the spot), `through` (the default of cars and blimps: they
  appear at the first point, vanish at the last), `loop` (three points or more, the last leads back to the first). An orbit loops.
- `count` 1…12, evenly spread; `speed_mps` 0.5…80 (drone 3–8, air_car 12–30, blimp 2–5).
- `lights` (default true): position lights, no light of the budget. `sound`: default true for drones, false for the others.
- `searchlight`: `true` or `{sweep_m 0…40, period_s 4…60, cone_deg 8…40, brightness 0.2…3, color}` — a beam that wanders
  `sweep_m` around the point below the vehicle. Each vehicle takes ONE light of the budget at night.
- `screen` (blimp only): the prop id of a `create_screen` board, shown on both flanks. `color` of the hull.

The result names houses the way goes through. `update_flight_path{id, …}` changes only the keys you send (`points` replace an
orbit), `delete_scenery{id}` removes it. Nobody collides with a vehicle. Air traffic far away over the towers is
`set_backdrop{style: "skyline", air_traffic: 3}` (read_manual{atmosphere}).

## With taste

One large screen per square, two or three small ones in a side street. Slow changes (6–12 s) read as advertising,
fast ones as an alarm. `glitch: often` belongs to a broken board. Neighbouring screens get different `interval_s`, so
they do not change in step. Steam belongs to three or four places people walk past, not to every
door. One string of lanterns over an alley does more than five.
A train every two to four minutes is an event, one every thirty seconds is noise.
Two searchlights over a barrier tell of a watched place; ten of them are a fair. Cars belong above the roofs.
