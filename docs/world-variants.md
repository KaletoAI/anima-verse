# Build export of a world

A build export is a copy of what somebody **built** in a world: places, rooms, terrain, props, items, rules, quests and
world settings, with their files. It lies in one self-contained folder and holds no play progress, no users and no
passwords. A second world will be able to follow this export later.

Code: `app/core/world_partition.py` (which side everything is on), `app/core/build_state.py` (what goes in),
`app/core/build_names.py` (characters named in build records), `app/core/build_files.py` (JSON files that name a character or
a room that stays behind), `app/core/build_export.py` (writing, reading and the
automatic), `app/core/variant_age.py` (the age rule), `app/core/play_origin.py` (what play created),
`app/core/variant.py` (whether this world is a variant),
`app/core/engine_stamp.py` (which code wrote the records). A new boot migration that lives in one of the big shared modules
has to be registered there in `ENGINE_PARTS`; `scripts/smoke_build_export.py` finds one that is missing.

## The four sides

`app/core/world_partition.py` is the one table that assigns every table of `world.db`, every `world_kv` key and every
entry of the storage folder to a side:

| Side | Meaning | In the export |
|---|---|---|
| `build` | what somebody built | yes |
| `character` | who a character is: profile, outfits, media | no, only the list described under "The age rule" |
| `play` | what happened in this world: chats, memories, inventories, users, queues, logs | no |
| `derived` | recomputed from the rest: grids, caches, the export folder itself | no |

**Something new needs a side.** Without one it is left out of the export, the server logs that once, and
`scripts/smoke_world_partition.py` fails. Where to assign it:

- a core table: `TABLES`. A build table comes after the tables its rows refer to. If only some of its rows are build
  state, add a condition to `ROW_FILTERS`; fields that change without the build changing go into `IGNORED_FIELDS`.
- a table of a skill package: the manifest key `world_tables` ([`docs/plugins.md`](plugins.md)).
- a `world_kv` key: `KV_KEYS`, or `KV_PREFIXES` for a family of keys.
- a file or folder directly below the storage folder: `STORAGE_ENTRIES`.
- the done-marker of a new one-time migration: `KV_KEYS` or a prefix, as above, and `BUILD_MARKERS` too when the migration
  writes build data. A database made from an export has no markers of its own, so without this one the migration would run
  again on data that is current. A migration that changes characters or play only is listed with its reason in
  `scripts/smoke_variant_identity.py`, which reports a marker that is on neither list.

Code that creates an item, a library prop, a placement or a room **during play** marks it with `origin="play"`
(`app/core/play_origin.py`), because it lands in the same tables as the build. Pieces of an item that play lays into a room
are counted instead, in `play_quantity` on the room's entry: an admin's pieces may lie in the same entry.
`scripts/smoke_play_origin.py` lists every call of a skill or skill package to a writer of build records with the reason why
the export is right about it, and fails on a new one.

## The folder

```
<world>/build_export/
  world.json                    {id, enabled}: the id of this world; enabled=false stops the automatic exports
  exports/<number>/manifest.json  the records and the file list of one export
  blobs/<sha256>                every file once, always a copy and never a link
  current.json                  {number, signature}: the valid export, replaced last
  hashes.json                   a cache, so that an unchanged file is not read again (JSON files always are)
```

The last three exports stay, with the blobs they need. A reader calls `build_export.read_current(world_dir)` and finds the
bytes of a file under its `sha256`. The call returns `None` when the world has no export, and raises `ValueError` for a
format it does not know, also for an older one: then the world has to write a new export. The automatic does that by
itself. An export that is interrupted leaves the previous one valid.

Keys of `manifest.json`:

| Key | Content |
|---|---|
| `format`, `world_id`, `number`, `created_at` | format version, id of the world, running number, system time |
| `engine` | schema version and a fingerprint of schema, side table and boot migrations |
| `signature` | hash of the compared content and of `engine`; see "What counts as a change" |
| `tables` | the rows of every build table, without what "What is left out" names |
| `config`, `world_setup` | the world part of `config.json` without secrets, and `world_setup.json` |
| `walk_bounds`, `settings` | the `world_kv` keys on the build side |
| `files` | path below the world folder → `{size, sha256}` |
| `characters` | `{name, refusal}` of every character except temporary NPCs |
| `held_items`, `held_rules`, `held_quests` | id → the accepted characters this record belongs to or names |
| `held_props` | id of a library prop → the accepted characters whose pictures it shows |
| `dropped_conditions` | `{location_id, conditions}`: how many entry conditions a place or terrain area lost; `location_id` is the id of either |
| `markers` | `{world_kv, schema_meta}`: the done-markers of the one-time migrations these records have behind them (`BUILD_MARKERS`). `null` = the marker is set, but its value may name a character and has to be computed by the reader (`COMPUTED_MARKERS`) |
| `dropped_rules` | how many rules were left out because they name a refused character or a temporary NPC |

All records come from one read transaction. If a file changes while the export is read or copied, it starts over. After
three attempts in all it fails, and the previous export stays valid. Writers are never blocked.

### What counts as a change

The automatic compares signatures. Two things follow from what the signature covers:

- **Some changes are not noticed.** The number and the position of the pieces of an item lying in a room (`quantity`,
  `anchors`) are in the export but not in the signature, because play moves them too. The same holds for the fields in
  `IGNORED_FIELDS`: time stamps, and the "prompt was edited" flag of a place or room. An item that is added to a room or
  removed from it does count. The done-markers (`markers`) are not in the signature either.
- **An export can come without a change of the build.** The signature includes `engine`, so a server update that touches
  the schema, the side table or a boot migration leads to a new export.

## What is left out, and why

- **Play state**, users, sessions and `secrets.json`: they belong to this world alone.
- **What play created**: quest objects, clothing a character made for itself, documents with an owner whose pages a skill
  package supplies (a diary), and rules of random events. A quest template that was generated automatically is left out until
  an admin keeps it.
- **Rooms a character created**, with their placements, item entries, gallery pictures and models. In the rest of the place
  the doors into such a room go too, a window only forgets it, and the entry room, an NPC slot and the background pictures no
  longer point to it.
- **Items that hang on refused characters or temporary NPCs alone**, with their files. An item that also lies in a room
  is exported like any other.
- **Rules, quests and prompt filters that name a refused character or a temporary NPC** in a structured field. Other
  records only lose the reference: the NPC of a slot; the owner, the tracked character and the revealed secret of an item;
  a stat rate; an entry condition of a place or terrain area. A place that lost a condition may be open in the export
  although it is locked here; `dropped_conditions` counts them, and `dropped_rules` the rules, which may have locked a place too.
- **Pictures of such a character on a prop.** A picture variant stores the address of the picture it shows
  (`slot_values`), and its name repeats the file name. The address is taken out of the exported `sidecar.json`; the name is
  derived from the pictures that remain. The variant stays, with an empty frame: its model never contains the picture. The
  same goes for an address of a character's media in any other JSON file of the build folders; none of their writers stores
  one today. The exported file has its own hash and size, the world's own file is not touched.
- **Files without an exported record**, temporary files, and the untouched originals in `raw/`.

## The age rule

A character is accepted only when its age is a plain number of 18 or more. "16-17", "18+", "ca. 20", an empty field and an
unreadable profile are refused. A linked body counts with the age of its leader, unless its own stored profile states a
refused age: then it is refused, whatever the leader's age is. The export lists a refused character with
its name and the reason and nothing else. There is no switch and no parameter for this. Temporary NPCs are not listed at
all. Accepted characters are listed by name only too; the export holds no profile and no media of anybody.

**In a variant nobody without such an age is active** (`app/core/variant_gate.py`; animals and temporary NPCs included). A write
that gives a refused age, or takes an accepted one away, is refused (422). A character without an accepted age has the status
`retired`: it stands nowhere, is in no roster, cannot be taken over, does not speak, runs no scheduled job, and nothing is
rendered or meshed for it (409); the result of a job that was running is dropped. Chats, memories and inventory stay, and the
Game-Admin lists the character with the reason. With an accepted age it gets back the status it had before (kept as
`retired_from` in the meta of `character_state`), not its place. Every writer of the table `characters` settles this in its own
transaction, and the server settles all of them at boot. Linking is no way back: neither side may be refused, and a refused body
that is unlinked does not get its leader's age. Who is retired while a model writes or an image renders says, does and leaves
nothing; no render takes a file out of a retired character's folder; a retired character gets no role in a new quest run or
import (a run that is open goes on). A world that is no variant has none of this.

## When it is written

- **By hand:** Game-Admin → Setup → **Build export** → "Write build export".
- **By itself, once a first export exists.** Once a minute the server compares the build with the current export. When it
  differs and looks the same one minute later, a new export is written. After an accepted World Dev run the next check
  writes at once. This also works in a frozen world.
- **Not** while a World Dev run is open.
- **Never in a variant.** A world with a `variant.json` follows the export of its base and writes none.

"Write build export" compares the whole content and writes on any difference, also a changed number or position of items in a
room, or a time stamp; the automatic does not notice such a change (see "What counts as a change"). Neither writes anything
when the current export already says the same.

A world whose admin never wrote an export has no `build_export/` folder, and nothing is compared.

The page shows the last export (number, time, files, size), the refused characters with the reason, the places that lost
an entry condition, how many rules were left out, and items that look like a quest made them although nothing proves it.
Ticking such an item and "Mark as made in play" leaves it out of the next export; the page cannot take the mark back, and
no other item can be marked. When the state cannot be loaded, the page says so and keeps what it last knew.

## Measured

On 2026-12-23, on a copy of a world of about 16 places (69 rooms) and 160 placed props (125 props in the library), with
28 CPU threads and the files already in the disk cache:

| Step | Seconds | CPU seconds | New blobs |
|---|---|---|---|
| First export: 1,240 files, 763 MB, 1,231 different ones | 1.6–3.0 | 1.2–2.2 | 1,231 |
| "Write build export" with nothing changed | 0.3 | 0.3 | 0 |
| Automatic check with nothing changed | 0.06 | 0.06 | 0 |
| Automatic export after one edited place text | 0.12 | 0.12 | 0 |

The first export needs about as much disk space again as the exported files. Three exports are kept, so a file that was
replaced or deleted takes up space until no kept export needs it. The first export added about 20 MB of memory at its peak. In a
process that had loaded the whole server code, a check held up another thread for less than 3 ms at a time. How long a
first export takes when the files are not in the disk cache was not measured.

That world had no items, rules, quests or permanent characters. Those rules are covered by
`scripts/smoke_build_export.py` on a made-up world, not by this measurement.

## Known limits

- When an admin changes only how many pieces of an item lie in a room, or where they lie, no automatic export follows.
  The change is in the next export that is written.
- A built room whose description a character rewrote in play is exported as it stands, with the new text and the picture
  made from it.
- A room a character created before such rooms were marked counts as built. A rule or quest that names a room made in play,
  and a picture prop that shows one of its pictures, keep that reference, and it leads nowhere.
- A room a character created stays play state for good, also after an admin furnished it: what is built in it is in no export,
  and the page does not list such rooms.
- A document with an owner and a page source counts as made in play also when an admin created it.
- Gallery images and prose texts (descriptions, prompts, also the prompt stored inside a PNG file) can still show or name
  a refused character. Only structured fields are checked.
- The name of a deleted character stays where a record names it: nothing is left to recognise it by.
- Objects of quest runs that were deleted before the marks existed count as built. The page lists the items among them
  whose id gives them away.
- An item an admin made, placed by a quest and then dropped somewhere else, counts as built.
- A blob with the right size but the wrong content is not noticed when an export is written.

## Checks

`scripts/smoke_world_partition.py`, `scripts/smoke_variant_age.py`, `scripts/smoke_play_origin.py`,
`scripts/smoke_build_export.py`, `scripts/smoke_build_export_triggers.py`, `scripts/smoke_build_export_routes.py`,
`scripts/smoke_build_export_page.mjs`, `scripts/smoke_variant_identity.py`, `scripts/smoke_variant_gate.py`.
