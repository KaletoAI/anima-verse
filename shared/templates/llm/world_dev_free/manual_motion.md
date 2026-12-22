# Manual: motion (screens and holograms)

Everything here is an ordinary LIBRARY PROP, built at once without media: place it with
`place_world_prop` / `place_room_prop`, move, light and undo it like any prop. The game client moves it from the
world's clock, so everyone sees the same picture at the same moment, a frozen world stands still, and low graphics
shows the first picture. Signs, screens and holograms share one limit of 24 new ones per run; the same one may be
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

## With taste

One large screen per square, two or three small ones in a side street. Slow changes (6–12 s) read as advertising,
fast ones as an alarm. `glitch: often` belongs to a broken board. Neighbouring screens get different `interval_s`, so
they do not change in step.
