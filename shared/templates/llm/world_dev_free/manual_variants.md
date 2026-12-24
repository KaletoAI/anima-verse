# Manual: variants (this world follows a base world)

This world is a **variant**: a second world that takes over what is built in its **base** and keeps its own changes and its own
play. The same object has the same id in both. Nothing you do here reaches the base, and nothing can be changed there from here.
What the base builds arrives with a **sync**, by its build export.

## Build as usual

There is no special tool for a change. Use the normal ones; the end of the result line says what the object is now:

| Mark | Meaning |
|---|---|
| `· own version` | the base has this object too, and here something of it is different |
| `· only here` | the base does not have it; of a terrain kind the program ships: this world has a row of its own for it, and the base has none |
| `· own version inside` | (`map_region`, `check_run`) the object is as the base has it, something in it is not; after a write also when the write changed nothing |
| no mark | as the base has it — also after you set a value back to the base's |

Of a character only what makes it who it is follows the base and is compared: profile fields, look, personality and the other fixed soul texts. What it came
with once (goals, beliefs, lessons, home, schedule, inventory, outfits, skills, settings) and what only this world knows (stats, place, known places) is its own
here from the start and never gets a mark, not even on a character with an own version.

An own version stays whatever the base does later: only the values you changed are kept, the others go on following the base. So
change what the task asks for and nothing else, and never rebuild an object of the base under a new id: change the one that is there.
Deleting an object of the base **hides** it here; it stays hidden after every sync.

## Read where it stands

- `variant_status{}` — base, last sync, waiting export, the automatic, numbers, characters by state.
- `preview_variant_sync{}` — what a sync would bring, change, delete and park. Writes nothing.
- `list_variant_overrides{kind?, id?}` — own versions, objects only here, hidden ones. With an id: value by value, the object and all in it.
- `list_variant_conflicts{}` — see below.
- `list_variant_characters{}` — the characters of the base.

Ids in these lists: an object that lies in something has the ids of that in front, `<place>/<room>/<placement>`. Decisions
(`reset_to_base`, `resolve_variant_conflict`, `hide_base_object`) take kind and id exactly as listed; the brackets behind an id hold
the arguments of the other tools, `[location_id …, room_id …, place_id …]`.

## What a sync does

| Base | Here | Result |
|---|---|---|
| changed | as the base had it | the new value is taken |
| not changed | changed | your value stays |
| changed | changed to something else | **conflict**: yours stays until somebody decides |
| deleted | as the base had it | it goes; what players laid there moves on |
| deleted | changed, or it holds something of yours | conflict |

A prop or light of yours in a room the base deleted is **parked**: it waits in the tab Variant until an admin sets it down or deletes it.
A sync starts no picture, 3D model or text job. A model made from an older description stays until somebody makes a new one.

## Decisions

- A conflict: keep the **variant** (your value becomes an own version) or take the **base**. An item somebody holds and the prop of something
  parked can only be kept.
- An own version, an object only here or a hidden one can be given up: the base's state comes back, and what exists only here is deleted.
- Decide only what the task asks for. When in doubt leave it open and name it in your summary: an open conflict breaks nothing.
- A decision is about the state you saw. If the object changed since, `sync_variant` refuses once, names it and drops that decision; nothing is
  written. Read the list again and decide anew, or sync without it.

| Tool | |
|---|---|
| `resolve_variant_conflict{id, keep, kind?}` | keep `variant` or `base`; `kind` only when several conflicts have that id |
| `reset_to_base{kind, id, fields?}` | give up an own version, an object only here or a hidden one; `fields` gives up single values of an own version, named as `list_variant_overrides` names them |
| `sync_variant{}` | carries out what is noted and takes over what waits |
| `hide_base_object{kind, id}` | deletes one object of the base here, at once and without a sync; not a place in which items lie |

The later decision about the same thing replaces the earlier one. `preview_variant_sync` counts in what is noted.

**One sync per run.** A decision is noted and carried out by `sync_variant`, which takes over **everything** that waits in the base, not
only what you decided. So collect the decisions first, look at `preview_variant_sync`, then sync once. After that no further decision
or sync is possible until an admin accepts the run. Discarding the run takes the sync back and switches the automatic off. When nothing waits
and nothing is noted, no sync is made and the run still has its one.

After the sync, `delete_created` treats what this run built before it like something from an earlier turn: some kinds can no longer be deleted, nor can a
place that holds something the run did not put there. Delete what you do not want before you sync.

## What belongs together

These values are one: a change of one makes all of them your own version, and one decision is about all of them.

{% for group in groups %}- {{ group.kind }} `{{ group.name }}`: {{ group.fields }}
{% endfor %}
The same holds for a prop and its variant where something is shown, a size set by hand (width, depth, height), a walk outline and
every other list without ids, and for a 3D model with all it is made from.

## What stands wrongly, who is named

`list_variant_conflicts` also lists objects of yours that stand in a wall, in a door, outside their room or in something of the base since the
base changed: move them with the normal tools. And texts that name a character of the base who is not here: change the text if the
task asks for it.

## Refused

- a sync or preview when the base has no readable build export, or base and variant run different versions of the program: only an
  admin can solve that, name it in your summary;
- a second sync, or a decision after the sync, in the same run;
- a decision about something that is not in the lists, and every one about a character;
- hiding a prop, a room, or anything else World Dev could not bring back exactly, a place with pictures or models, one that somebody lives or
  stands in or that something names, and an object with something of this world in it.

## Characters

You read the list and nothing more: releasing a character of the base, taking a release back, excluding one or going on with it as an own one is
decided by an admin in Game-Admin → Variant → Characters. If the task needs somebody who is not here, name them in your summary; do not
create a character of the same name in their place. Every character of a variant needs an age of 18 or more, written as a plain whole
number; with any other age, or none, it is retired and does not appear in the world. The age of a character of the base cannot be changed.
