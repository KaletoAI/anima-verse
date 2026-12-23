# Build export of a world

A build export is a copy of what somebody **built** in a world: places, rooms, terrain, props, items, rules, quests and
world settings, with their files. It lies in one self-contained folder and holds no play progress, no users and no
passwords. A second world will be able to follow this export later.

Code: `app/core/world_partition.py` (which side everything is on), `app/core/build_state.py` (what goes in),
`app/core/build_names.py` (characters named in build records), `app/core/build_export.py` (writing, reading and the
automatic), `app/core/variant_age.py` (the age rule), `app/core/play_origin.py` (what play created).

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

Code that creates an item, a library prop or a placement **during play** marks it with `origin="play"`
(`app/core/play_origin.py`), because it lands in the same tables as the build.

## The folder

```
<world>/build_export/
  world.json                    {id, enabled}: the id of this world, written once
  exports/<number>/manifest.json  the records and the file list of one export
  blobs/<sha256>                every file once, always a copy and never a link
  current.json                  {number, signature}: the valid export, replaced last
  hashes.json                   a cache, so that an unchanged file is not read again
```

The last three exports stay, with the blobs they need. A reader calls `build_export.read_current(world_dir)` and finds the
bytes of a file under its `sha256`. An export that is interrupted leaves the previous one valid.

Keys of `manifest.json`:

| Key | Content |
|---|---|
| `format`, `world_id`, `number`, `created_at` | format version, id of the world, running number, system time |
| `engine` | schema version and a fingerprint of schema, side table and boot migrations |
| `signature` | hash of the content; the same signature means nothing was changed |
| `tables` | the rows of every build table, as stored |
| `config`, `world_setup` | the world part of `config.json` without secrets, and `world_setup.json` |
| `walk_bounds`, `settings` | the `world_kv` keys on the build side |
| `files` | path below the world folder → `{size, sha256}` |
| `characters` | `{name, refusal}` of every character except temporary NPCs |
| `held_items`, `held_rules`, `held_quests` | id → the accepted characters this record belongs to or names |
| `dropped_conditions` | `{location_id, conditions}`: how many entry conditions a place lost |

All records come from one read transaction. If a file changes while the export is read or copied, it starts over, three
times at most. Writers are never blocked.

## What is left out, and why

- **Play state**, users, sessions and `secrets.json`: they belong to this world alone.
- **What play created**: quest objects, clothing a character made for itself, and rules of random events. A quest template
  that was generated automatically is left out until an admin keeps it.
- **Items that hang on refused characters or temporary NPCs alone**, with their files. An item that also lies in a room
  is exported like any other.
- **Rules, quests and prompt filters that name a refused character or a temporary NPC** in a structured field. Other
  records only lose the reference: the NPC of a slot, the owner of an item, a stat rate, an entry condition of a place.
  A place that lost a condition may be open in the export although it is locked here; `dropped_conditions` counts them.
- **Files without an exported record**, temporary files, and the untouched originals in `raw/`.

## The age rule

A character is accepted only when its age is a plain number of 18 or more. "16-17", "18+", "ca. 20", an empty field and an
unreadable profile are refused; a linked body counts with the age of its leader. The export lists a refused character with
its name and the reason and nothing else. There is no switch and no parameter for this. Temporary NPCs are not listed at
all. Accepted characters are listed by name only too; the export holds no profile and no media of anybody.

## When it is written

- **By hand:** Game-Admin → Setup → **Build export** → "Write build export".
- **By itself, once a first export exists.** Once a minute the server compares the build with the current export. When it
  differs and looks the same one minute later, a new export is written. After an accepted World Dev run the next check
  writes at once. This also works in a frozen world.
- **Never** while a World Dev run is open, and never when nothing changed.

A world whose admin never wrote an export has no `build_export/` folder, and nothing is compared.

The page shows the last export (number, time, files, size), the refused characters with the reason, the places that lost
an entry condition, and items that look like a quest made them although nothing proves it. Ticking such an item and
"Mark as made in play" leaves it out of the next export; the page cannot take the mark back.

## Measured

On 2026-12-23, on a copy of a world of about 16 places (69 rooms) and 160 placed props (125 props in the library), with
28 CPU threads and the files already in the disk cache:

| Step | Seconds | CPU seconds | New blobs |
|---|---|---|---|
| First export: 1,240 files, 763 MB, 1,231 different ones | 3.0 | 2.2 | 1,231 |
| Export with nothing changed | 0.06 | 0.06 | 0 |
| Check of the automatic, nothing changed, first one after a start | 0.12 | 0.13 | 0 |
| Check of the automatic, nothing changed, every later one | 0.05–0.08 | 0.05–0.08 | 0 |
| Automatic export after one edited place text | 0.12 | 0.12 | 0 |

The export needs about as much disk space again as the exported files. It added about 20 MB of memory at its peak. In a
process that had loaded the whole server code, a check held up another thread for less than 3 ms at a time. From a
cold disk the first export takes as long as reading and writing all the files.

That world had no items, rules, quests or permanent characters. Those rules are covered by
`scripts/smoke_build_export.py` on a made-up world, not by this measurement.

## Known limits

- Gallery images and prose texts (descriptions, prompts, also the prompt stored inside a PNG file) can still show or name
  a refused character. Only structured fields are checked.
- The name of a deleted character stays where a record names it: nothing is left to recognise it by.
- Objects of quest runs that were deleted before the marks existed count as built. The page lists the items among them
  whose id gives them away.
- An item an admin made, placed by a quest and then dropped somewhere else, counts as built.
- A blob with the right size but the wrong content is not noticed when an export is written.

## Checks

`scripts/smoke_world_partition.py`, `scripts/smoke_variant_age.py`, `scripts/smoke_play_origin.py`,
`scripts/smoke_build_export.py`, `scripts/smoke_build_export_triggers.py`, `scripts/smoke_build_export_routes.py`.
