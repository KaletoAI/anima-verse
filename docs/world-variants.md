# World variants and the build export

A **variant** is a second world that follows a first one, its **base**. You build in the base; the variant takes over
every change under the same ids and keeps its own changes and its own play. Nothing of a world ever goes back. The base
knows nothing of its variants. What passes between them is the base's **build export**, a folder of files. The one thing
both have in common is the program's `shared/` folder, see [Limits](#limits-of-a-variant).

- [Variants](#variants): create and start one, what a sync does, what stays, undo, the backup, limits.
- [The build export](#the-build-export): what is in it, what is left out, when it is written.
- [The age rule](#the-age-rule) holds for both.

## Variants

Code: `app/core/variant_create.py` (a new variant), `app/core/variant_sync.py` (the order of a sync, the
automatic), `app/core/variant_undo.py` (undo), `app/core/variant_freeze.py` (the freeze during a sync), `app/core/variant_units.py` (what is one unit), `app/core/variant_plan.py` (the comparison), `app/core/variant_release.py` and
`app/core/variant_characters.py` (who may come from the base; how they arrive and are written),
`app/core/variant_pictures.py` (which pictures of a place are seen), `app/core/variant_apply.py` (staging, transaction, renames, recovery), `app/core/variant_boot.py` (migrations are no
deviations), `app/core/write_gate.py` (who waits for whom), `app/core/variant_gate.py` (the age rule). Every module
begins with the reasons for what it does.

### Create one

Precondition: the base has a build export. The first one, and any later one that should not wait for the automatic, is written by Game-Admin of the base → Setup → Build export → "Write build export".

Game-Admin of the base → Setup → **Create variant**: a name, a folder on the server, the port of its server. Or, without
the server of the base:

```bash
./.venv/bin/python scripts/create_variant.py --base <dir> --target <dir> --name <text> [--port 8001] [--instance <dir>]
```

The page writes a build export by itself before it creates; the script needs one that is there. `--instance` names the instance folder the printed commands copy, when it is not `INSTANCE_DIR`
or `instance/` of the program; one that does not exist is refused. Everything built is **copied**, never linked,
so the variant takes as much disk as the export. It starts without users, characters and play.

- Both worlds must lie on one machine, or the variant's server must reach the base's folder at the path that
  `variant.json` names. It reads `build_export/` there and never the database, and writes nothing.
- The folder is an absolute path, missing or empty, outside the instance folder and every other world. In the program
  folder only `worlds/<name>` is possible: other parts of it are open to everybody without a login.
- A variant of a variant is refused. A world that exists cannot become a variant.
- While it is being created the folder is called `<target>.creating`. If the machine stopped in the middle, delete that
  folder and begin again.

### Start it

The creation starts nothing. It prints four commands: the first three are needed once, the last one for every start.
They make the folder `<target>-run` with a **copy of the instance folder** and start `uvicorn` on a port of its own.

- **The copy contains the API keys and passwords of the installation.** Protect the folder like the original. Two
  servers never share an instance folder: both would write the same files. A setting changed in one is not changed in
  the other.
- The first start creates the user `admin` and says its password once. It stands in the terminal in which you typed the last command, in the line with `BOOTSTRAP ADMIN`, and in no file: note it
  before you close that terminal, or send the output of the command to a file.
- The server runs in that terminal and **ends with it**. For a server that stays, start the same command from `tmux`, `systemd` or what else keeps your services.
- A browser keeps one login per host name, whatever the port. Two worlds under one name log each other out; use a second
  host name or browser profile.
- `start.sh` knows one server: one port, one PID file, the shared instance. Do not start a variant with it while the
  base runs. The Docker image runs one world per container; a variant needs a second container with its own port and
  instance volume, and the base's folder at the same path.
- Both servers must run the same version, see "Refused" below. After an update start the **base** first, so that its own
  migrations are in the export the variant reads.

### Move the base, or give a variant up

- **The base's folder moved:** stop the variant's server, change `base` in its `variant.json` to the new absolute path, start it again. The id in that file has to stay: a world with another one is refused.
- **Delete a variant:** stop its server and delete its folder and `<target>-run`. The base keeps no list of its variants, so nothing else has to be done.

### The Variant tab

Game-Admin of a variant has the tab **Variant**: the export it stands at and the newest one, "Preview", "Sync now",
"Undo last sync", the switch "Automatic", the [characters of the base](#characters-of-the-base), and this world's own ones without an accepted age. The preview writes nothing. It
lists what is new, changed and deleted, the conflicts, and what is this variant's own; for conflicts and own versions
you can choose "Keep the variant" or "Take the base", and the next sync carries it out.

- **The pages:** Overview; Changes (new, changed, deleted, and what will be parked); Conflicts; Parked; Overrides (what is this variant's own: own version, only here, hidden, own media);
  Waiting; Characters.
- **For all of an object, or for one value.** Where a row names several values, each has buttons of its own; those at the end of the
  row decide about all of it. The later choice replaces the earlier one. What you decide while a sync runs is kept for the next one. What only makes sense together goes together: a prop and its variant, a
  width set by hand with depth and height. If you give up only the model of an object, your own values it is made from (text, frames, size) go with
  it. Two decisions that cannot both be carried out are refused, and the object is named; until you
  take one back the lists are those of the comparison before.
- **Conflicts → Position** lists your own objects that stand wrongly now, see [Position hints](#position-hints), **Mentions** the texts that name somebody who is not
  here, see [Mentions](#mentions).
- **Waiting** names what does not come because of a character, and which one. Releasing it brings that with the next sync.
- **Parked** is there only while something is parked: choose a room and "Set down", or "Delete". An object is set down in the middle of
  the room; move it from there in the floor plan of the place. A room needs a floor plan for that, the ground of a place a boundary, and the object its prop: when that
  is gone, the object can only be deleted.
- **Objects that read the same** in a list show their ids beside the name.

Setting down, deleting a parked object and keeping an object in spite of a hint take effect **at once**, not with the next sync. They are refused while a
World Dev run is open or a sync is running.

### Marks in the other views

What a variant has of its own carries a small word behind its name: in the lists of places, rooms, props and characters, at the variants of a prop, and on the map at places, painted and
raised ground, props, lights (their list is in Setup → Atmosphere), railways and air traffic.

| Word | Meaning |
|---|---|
| own version | changed here, and not as in the base |
| only here | added here |
| partly own | as in the base, but something in it is not: a room of a place, something that lies in a room |
| one variant is own | the same for a prop: the prop is the base's, and one of its variants is not |

What is deleted here has no row anywhere. A view says "1 hidden here" instead, with a button to Variant → Overrides → Hidden here, where it can be brought back.
`GET /admin/variant/marks` compares once more for every question (0.05–0.25 s with 16 places and 160 props); a view asks when it opens and after something was saved on the page, never in
between. A request that only checks, proposes or previews is no save (the list `NO_SAVE` in `frontend/src/lib/variantMarks.ts`; a new one belongs there). What a sync changes while a view is open shows there the next time it asks. An ordinary world is not asked at all.

### Own media

**Variant → Overrides → Own media** lists the pictures and models that do not fit what this variant says:

- **Model out of date**: a sign, screen, hologram, effect or house is described differently here and still shows the base's model.
- **Own medium missing**: the text a picture is made from differs from the base's, and the picture is still the base's. A place or room has a row per type of picture (day, night, each view of
  the building), an item first its picture and then its model, any other prop variant its picture with the model. A prop variant that was uploaded or that the server built (tree, fence, rock, plant)
  has no row.
- **3D model** of a place or room: the base has one and it is still in use here, but the picture from the front is an own one, or the text of the building is. The picture comes first; until
  there is one the row says so and has no button. Where the base has no model there is no row.

**What is seen.** A picture that "Make" renders for a place or room takes the place of the base's: an own version of that picture. "Take the base" for it brings the base's back, and when the base changes its picture
too, that is an ordinary conflict. A picture you upload, or render in the gallery, and give the type and room of one of the base stands beside it as a file of its own; while the text of that picture is an own one, only yours is shown: the
base's is taken out of the backgrounds, and as a view of the building it loses its type. It is shown again, as the base has it then, as soon as yours is deleted, moved to another place, has another type or room, or is given up
with "Take the base". Unlike with "Make", an uploaded day or night picture gives no conflict when the base later changes its own: yours stays shown, and the base's new one comes when yours goes. (A view of the building does
give one, because it lost its type here.) The row goes only when nothing of the base is shown for that type any more. What you take out of the backgrounds, or give another type or room, by hand always counts: only what was
put aside for your picture comes back (noted in the place, `pictures_aside`; no sync touches it).

Each row says what making it costs in jobs and has a button "Make", which sends the same request as the button of the object's own editor, for exactly this medium. While it is made the
row says so, and it goes as soon as the medium fits. The back and the sides of a building are offered once the front is an own one, because they are made to match it. While
media generation is switched off the buttons of what takes a job are off. There is no button for all of them, and no sync starts one.

The page asks `GET /admin/variant/media/running?job=…` while something is made, which compares nothing, and compares once at its end. A job is known by the thing it makes
(`makes` in the payload of its task), not by its name. The requests carry `once`: the server answers 409 when exactly this is being made already. The dialogs of the editors do not send it, so they
can still start several. Requests for one variant of a prop carry its uid and are refused (409) when another variant stands in its place now.

Not checked: the pictures of characters who wear an item that was changed here.

### What a sync does

A variant remembers the state of the base at its last sync. Each unit is compared three ways, with **B** = the base
then, **N** = the base now and **V** = the variant now:

| Case | Result |
|---|---|
| V = B | N is taken over |
| V ≠ B, N = B | an own version; it stays |
| V ≠ B, N ≠ B, V = N | the same now; no longer an own version |
| V ≠ B, N ≠ B, V ≠ N | a conflict; V stays |
| only in V | an addition; it stays |
| in B, not in V | hidden; it stays away, whatever the base changes in it |

If the base deletes a room or place that holds nothing of the variant but placed props and lights, it goes, and these are **parked**: put
aside with their name and where they were, until an admin sets them down in another room or deletes them. The prop of a parked object
stays that long. Set down, an object shows the variant of its prop it showed before, wherever the base has put that in the list; if that
variant cannot be shown any more, it gets the prop's default model, and the answer says so. Anything else of the variant in it (a room, a picture, a marker, a change) keeps it, as a conflict.

It then freezes the world, copies the database, lays the new files ready and checks them, holds back every write of
build data for a moment, compares again, writes all records in one transaction and renames the files into place. Chats
and play go on meanwhile. A build write that has to wait more than 15 seconds is answered with 409 and nothing of it is
stored. If the server dies before the transaction, the next start has the old state; after it, the next start finishes
the sync before anything else reads the world. A sync starts no image, mesh or LLM job.

**By itself** a variant looks for a new export every 30 seconds. The base writes one when its build has changed and
stood still for a minute, so a change arrives after about one to three minutes. An open World Dev run in the variant, or
"Automatic" switched off, stops this. After a refused or failed attempt the variant leaves the same export alone for 10
minutes, for 2 when the world was busy; "Sync now" does not wait.

**Refused**, with nothing changed: the disk has no room for the copy of the database and the new files; the base cannot be reached; another world lies at its path; the two servers run
different code (schema, side table or a boot migration; both versions are named); a World Dev run is open; a file of the
export is damaged.

### Characters of the base

A character of the base never comes by itself. **An admin releases them one by one**; no automatic and no tool does.

The list is under Variant → **Characters**, with every character of the base, what stands in the way of a release, whose body it is and how many secrets stay in the
base. Each decision counts at once; a character that is not here yet comes with the next sync. "Release and sync" starts that sync, which takes over everything else
too, with the decisions of the page. If it is refused (an open World Dev run, a sync that is running), the release stands. A number at the tab counts who needs a decision.

| Comes and follows the base | Comes once, then belongs to this world | Never comes |
|---|---|---|
| profile, personality and other soul texts of the admin, looks, pictures, models | clothes, inventory, outfits, home, daily schedule, goals, beliefs, lessons, voice and settings | chats, memories, relationships, diaries, secrets, state and place |

| State | What it means |
|---|---|
| waiting | nobody decided about it |
| released | comes with the next sync |
| arrived | is here and follows the base |
| excluded | is not offered any more |
| own | was deleted in the base and belongs to this world now |

A release is refused for a character the base does not accept (its age) or does not name, for one that is excluded, when this world has a character of
its own of that name (neither capital letters nor the way an accent is stored count), and for another body of a character that is not released itself, or was deleted here: bring that one back first.
The page then says so. The character of this world with that name is never touched, whatever is decided about the one of the base.

- **What waits with them.** An item waits as long as nobody who has it is released, a rule or quest as long as one of the characters it names is
  not. A prop always comes, without the pictures of characters that are not released; they leave it again when a release is taken back.
- **Following.** The rule of B, N and V holds for each value: a text of the soul, a body slot. One decision are what the base body is made from
  (appearance, face, height, gender, species, breed, body shape, the pictures) and whose body it is with the shared sections.
  Models, garments and shown pictures are never a conflict: new ones are added, those you still have as they came are replaced, everything
  else stays.
- **Arriving.** The next sync brings the profile, the soul and all files. Clothes, inventory, outfits, daily schedule, home, goals and settings come **once**
  and belong to this world from then on; no later sync, undo or new release gives any of it again, but for one that was deleted here and is brought back. Until all of that is there the character is
  retired, so nobody meets half of one; a server that stopped in between finishes it at the next start. Then it stands where it belongs: at home, or
  where its schedule says. Of the places here it knows only these: its home and those of its daily schedule. What else it knew in the base does not come; it finds the others in play, or an
  admin adds them. An item, place or room that this world does not have is left out; every sync and the row of the character name it until an admin presses "Seen". No picture, model or fit is made for it.
  A player sees it only once it is allowed for that player under Users.
- **Undoing the sync that brought somebody** retires them ("release undone") with everything they have. A new release brings the same character back, with its
  chats. Undoing a later sync takes back what that one changed.
- **The age is always the base's.** Nobody can change it here, not even to another accepted one. For the same reason an arrived character can be linked here
  only to the leader it has in the base (unlinking is allowed), and nobody creates or imports another one of its name, also after you deleted it here.
  Exclude it first: then the name is free, and who gets it belongs to this world.
- **Deleted here.** It stays away, whatever the base changes. "Bring back" releases it anew: the next sync brings it like a new one, with everything that comes
  once. Its chats and what else it had here are gone.
- **Nobody vouches any more.** When the base refuses or deletes an arrived character, or its release is taken back or it is excluded, it is
  **retired** with its other bodies, also one you unlinked here, and nothing of it is deleted. When the base refused its age and accepts it again, it comes back by itself, else with a new release.
- **A deletion in the base ends the release.** If the base has somebody of that name again later, that may be another person: the character here stays retired ("in the base again: release it again").
  A new release lets it follow the one the base has now, with its chats; the next sync brings that one's age, looks and texts. Of a released character that had not come yet the release is
  gone too, and it waits for a decision again.
- **Continue as own** is for one deleted in the base: it is back at once, where it belongs, and follows nobody any more. **It always asks for the age**: a whole number from 18 to 100000.
  The one the character came with does not count, for nobody vouches for it any more. A character that is linked to a leader here is not asked: it goes on with that one and has its age, and takes
  part when the leader does. A body you unlinked here decides for itself: it does not come back with its former leader, and is asked for an age of its own.
- **Unlinking** leaves an active body the age it has. A body of this world that is retired because of its leader takes no age along: it stays retired until you enter one.
- **Other bodies.** Of a character and its other bodies exactly one stands in the world. When the base makes a body one of its own, it stands where its former leader stands; when it links somebody who
  was here on their own, that one steps back. But whoever a player plays stays, with a journey and a party, and the other one steps back; when both are played the leader stays, and who played the other one plays the leader. The same holds for an undo, and when you exclude the one that stands for the others.
- **Delete here** removes the character for good, with its chats. When World Dev deleted it and you release it anew before that run is discarded, the discard does not bring the old one back; the
  next sync brings it like a new one.

`scripts/smoke_variant_release_random.py` tries such steps in any order against a model: active is exactly who follows the base and is accepted there, or has an age an admin entered here.

### Mentions

A text can name a character of the base who is not active here: one that waits, is refused, excluded, retired or deleted here. Conflicts → **Mentions** lists these texts,
by the character they name, with the name marked and the tab to change them in. **Nothing is rewritten.** Change the text, release the character, or press "Leave it":
the row goes and comes back when that text changes or names somebody else who is not here.

- Searched are all build data here, taken over or own, and the profile and the soul texts an admin writes of the characters that are active here. A name in a structured
  field counts too (who stands in an NPC slot, a condition, a filter). Ids and file names do not, and chats, memories and other play are never searched.
- Only the whole name counts, in any capital letters and however its accents are stored. A first name alone is not found, and a name that is also a word is found
  where the word is meant.
- The list is made by a comparison, not stored. A place of the base whose text names somebody is taken over as it is.

### Position hints

A sync builds where the base built, and what you added does not make way. So the page says which of **your additions** (props in rooms and on the map, rooms,
places) stand wrongly **as the world is now**: through a wall of their room, off their wall, in front of a door, in the elevator, in the same space as something of the
base, in a building of the base or around something of it, over the boundary of their place. What stands on something of the base, or lies flat, is not reported.
Nothing is moved.

- "Keep the variant" removes the hint. It comes back when the **base** changes the other object, whatever the change is (a new name is enough); when the hint is about
  the object's own room or place, only a change of that floor plan counts. What you change yourself does not bring it back.
- "Take the base" deletes your object with the next sync. It is the same decision as under Overrides → Only here, and missing when the base has an object with this id too.
- "It cannot be told whether it stands well": something there is damaged and cannot be read. Such a hint cannot be removed; it goes when the damage is repaired.
- Lights, markers and signs are not checked, nor are two additions against each other, nor what players laid down. Props on the map are checked against rooms on the
  ground floor only. Viaducts, train lines, flight paths and terrain are not checked at all.
- A hint about a doorway that you removed may stay away when the base puts another door 0.15 to 0.5 m off the shared wall.

### What is one unit

Every key of a record is a unit of its own, nested objects key by key: if the variant changes the name of a place and
the base its description, both stay. These belong together and are compared as a whole:

| One unit | What is in it |
|---|---|
| Position of a place, a world prop, a light, a placement | x, z, rotation, height, what it stands on |
| Plan of a place | boundary, outlines, floors, storeys, stairs, elevator, openings of the hull |
| Plan of a room | position, size, level, outline, doors and windows |
| Shape of a terrain area | the polygon |
| A viaduct, train line or flight path | its whole `spec` |
| Frames of a screen | the list |
| Mode of a screen | the mode with its scrolling and ticker settings |
| Light of a prop | colour, brightness, range, kind with its angles, flicker, points: given up as a whole |
| Model of a sign, screen, hologram or effect | its files and what was computed with them: what the client is told about its motion, size, light |
| A sign's text with its lettering; its form with plate and mount | the whole value |
| A quest | each of its lists (roles, steps, setup effects, rewards) |
| A list without ids | the whole list |
| Files | those of one prop variant, place model, picture, item or door model, with their entries in shared JSON files; compared by hash. A model the server builds itself (sign, screen, hologram, effect, house) counts by what it shows, not by when it was built: changed and changed back it is no own version |

Rooms, placements, lamps and other lists with ids are compared entry by entry; their order is one unit. The complete
list is `app/core/variant_units.py`.

The description a sign, screen, hologram or effect gives itself is no own version either: it is made anew from what the
sync leaves. As long as the variant has frames, a text or a size of its own, it keeps its own model with all that was
computed with it. What the base changed in the description is taken over all the same; the prop is then listed under "Model
out of date" until somebody builds it anew, see [Own media](#own-media). "Take the base" brings the base's model as soon as nothing in the variant
describes the model differently any more. If the base makes a hologram of a screen, all of it is one decision.

Not compared at all: time stamps, computed values, and how many pieces of an item lie in a room and where. Picking
something up is no own version.

### What stays

- **Play**: chats, memories, inventories, game time, users, queues. Two exceptions, because their ground is gone: who
  stands in a room or place that the base deleted is moved, and things players laid there go to the ground or the
  nearest place. Who belongs nowhere else has no place then; the page names them.
- **Every own version, addition and hidden object**, until an admin chooses "Take the base" for it.
- Changes that a migration of a start makes are no own versions.

### World Dev in a variant

A run of World Dev builds here as in any world; its lines say `· own version` and `· only here`. It can also decide and sync:

- **One sync per run.** The run collects decisions about conflicts and own versions, and its one sync carries them out with everything else that waits. A second
  one is refused until you accept the run. A decision about something that changed since is dropped and named.
- **Accept** leaves the sync as if you had made it on the tab: "Undo last sync" works.
- **Discard** takes back what the run did after the sync, the sync, and what it did before, in this order, and switches **Automatic off**. The list in the discard
  dialog says so first, also when somebody the run placed will not be put back because the sync deleted that place, and names the characters that came with the sync: they are retired and
  need a new release. If the sync cannot be taken back, it stays with everything the run did before it, and the
  run is shown as not completely discarded. When the reason can pass (the world is busy, the base cannot be reached), the run has the button "Discard again". When it cannot (the program was updated, files of
  the export are gone), the sync stays for good.
- **A turn that fails** after the sync is taken back the same way, with its decisions; the next turn can sync again. If its sync cannot be taken back, the message of the turn says so: the sync stays, and
  Automatic is off.
- **Deleting what the run built before its sync** works as for something of an earlier turn: not for a rule, and not for a place that holds something the run did not put there.
- **Hiding** an object of the base is its ordinary deletion. World Dev does it only for what it can bring back exactly: places without pictures in which nothing lies, areas, props and lights on
  the map or in a room, signs on a house, viaducts, trains and flight paths, terrain kinds.
- **Characters** are never decided by World Dev. A sync of a run brings one you released before, as the tab's does.
- While a run is open, the tab's sync and undo and the automatic wait.

### Undo

"Undo last sync" puts back what the last sync brought or removed, once, together with the decisions it carried out. It
is **partial**: what somebody changed since stays and is named, and so is what cannot come back because its room or place is gone. For a place the sync had deleted, the homes, schedules,
known places and positions of people are not brought back. Undo switches **Automatic off**, otherwise the next export
would bring it all again; switch it on when the base is as you want it. After an update of the program the last sync cannot be
undone any more, because a migration may have changed how things are stored; the page says so. What the sync parked stands in its room
again, but for what was set down or deleted since; what stood on such a piece lies where it stood.

### Restore a backup by hand

Before each sync the database is copied to `.variant/backups/world-<number>.db`; the last three stay. The number has six
digits and counts the variant's own syncs; it is not the number of the export. This is the last resort, for a world that no
undo can repair:

1. Stop the variant's server.
2. Move `world.db`, `world.db-wal` and `world.db-shm` out of the world folder. All three: an old `-wal` beside another
   database damages it.
3. Copy the newest backup from before the damage to `world.db`.
4. Start the server and look at the Variant tab. The sync the copy was made for is listed as failed ("the server
   stopped"); that is right.

**Everything played since that sync is lost**, chats included. The backup holds the database only: files a sync replaced
or added stay as they are now, and the next sync compares them again. If "Automatic" was on at that time it is on again,
and the first sync comes about 30 seconds after the start.

### Measured with a variant

On 2026-12-24, on copies of a world of 16 places and 160 placed props, two real servers on one machine with 28 CPU
threads, files in the disk cache. "Held" is how long build writes had to wait:

| Step | Seconds | Held | Transaction |
|---|---|---|---|
| Create over the page (1,245 files, 764 MB), with checking the export | 2.9 | – | – |
| First start until it answers | 3.8 | – | – |
| Preview | 0.2–0.5 | – | – |
| Sync with nothing new | 0.2 | 0 | none |
| Sync of one changed place with 17 rooms | 0.5 | 0.11 | 0.005 |
| Sync of one moved prop | 0.7 | 0.10 | 0.003 |
| Sync of 118 changed pictures, 136 MB | 0.9 | 0.15 | 0.014 |
| Undo of that | 0.8 | 0.28 | 0.012 |

The state of the page takes 3 ms, a page of its list 2 ms. Searching the texts of 16 places, 160 props and 30 rules for 20 names adds about 5 ms to a preview. A normal write takes as long as in the base (median, base and
variant in turn): moving a prop 1.7 and 1.6 ms, moving a place 10.4 and 10.0 ms, saving a place with 17 rooms 20.2 and
19.7 ms.

**Disk:** the variant took 767 MB and the base's export 756 MB beside the world. In `.variant/` lie up to three copies
of the database (3 to 6 MB each here) and the files the last sync replaced (136 MB after the 118 pictures), until the
next sync.

**With many files and placements:** on the same day, `scripts/measure_variant_sync.py` on a made-up world of 16 places with 3,840 placed props in 80 rooms, 160 props on the map and 40 characters with
20,000 files (257 MB; the variant itself has 320 files, for no character was released):

| Step | Seconds |
|---|---|
| First export | 6.5 |
| Export with nothing changed, or with one place and one prop changed | 1.0–1.2 |
| Automatic check of the base, the first and the next ones | 0.9, 0.5 |
| Create the variant | 1.3 |
| Sync with nothing new | 0.6 |
| Preview | 0.7–0.8 |
| Sync of one changed place and one moved prop; undo of that | 0.9; 0.8 |
| Marks | 0.2 |
| Hints: the first time, then with nothing changed | 0.8, 0.3 |
| Own media (none to list) | 0.1–0.2 |

**Measure your own world:** copy its folder while its server is stopped (`cp -a`), then

```bash
PYTHONPATH=$PWD ./.venv/bin/python scripts/measure_variant_sync.py --world <the copy> --work <empty folder>
```

It says how much space it needs and refuses when that is not there, starts no job and calls no model, and prints a table like this one. It refuses a world that a server has open, one in `worlds/`, and one
whose `world.db` is a link to another. With `--release-all` it also releases every character that may come, syncs, says who came and who did not and why, and undoes that. At the end it removes what it made and
says whether every row and file of the copy is as it was.

### Limits of a variant

- **The program's `shared/` folder is common to all worlds of an installation**: the library of surface textures, shared
  items, animation clips. Both servers read and write it. A change there shows in both worlds at once, without a sync,
  a conflict or an undo.
- **"Migrate items now (ALL worlds + shared)"** in one world also rewrites the pictures of items in the others, a variant's from
  another process. Run it with the variant's server stopped.
- **Conflicts are not stored** but found anew by every comparison: the state of the base is not advanced for them. They
  come back until the two sides agree or an admin decides.
- **Own content is never deleted by itself, but a room or place of the base may go although something of yours is in it.** When that is only placed props and
  lights, the room goes and they are parked. With anything else of the variant in it, it stays as a conflict. An item somebody holds stays, too, and so does the prop
  of a parked object.
- **A parked object remembers its room, not its spot**: it is set down in the middle of the new one. After an undo it stands where it was.
- **A decision counts only for what you saw.** If the base or somebody here changes the object before the sync, it is dropped and named, and you decide anew. Saving
  a place in the floor plan that was stored by an older version can have the same effect: a value that was missing is filled in, an empty list is left out. A number written as 3.0
  instead of 3 changes nothing. Setting a parked object down writes that object and nothing else in its place.
- **What is hidden is quiet**: there is no message when the base changes it. If something new in the base refers to it,
  a door into a hidden room for example, that is taken over and leads nowhere.
- **A character comes only with an admin's release**, and until then neither do the items only they hold, nor rules and quests that name them. Relationships between
  released characters start anew.
- **A key somebody named after a character stays**, for example an expression in the pose catalog. Texts that name
  somebody are listed, never changed, see [Mentions](#mentions).
- **A linked folder inside the world**: a build file below a symbolic link is not replaced. It stays and is reported.
- **A prop without a distance mesh or walking surface**, because the base's server has no Blender, stays without in the
  variant until an admin asks for it there.
- **A migration that copies an own value of the variant into another record** can lose the copy at the next sync. The
  base should have started once with a new version before it exports.
- **The age rule has no exception**, see [below](#the-age-rule).

## The build export

A build export is a copy of what somebody **built** in a world: places, rooms, terrain, props, items, rules, quests and
world settings, with their files. It lies in one self-contained folder and holds no play progress, no users and no
passwords. A variant follows it.

Code: `app/core/world_partition.py` (which side everything is on), `app/core/build_state.py` (what goes in),
`app/core/build_names.py` (characters named in build records), `app/core/build_files.py` (JSON files that name a character or
a room that stays behind), `app/core/build_export.py` (writing, reading and the
automatic), `app/core/variant_age.py` (the age rule), `app/core/play_origin.py` (what play created),
`app/core/variant.py` (whether this world is a variant),
`app/core/engine_stamp.py` (which code wrote the records). A new boot migration that lives in one of the big shared modules
has to be registered there in `ENGINE_PARTS`; `scripts/smoke_build_export.py` finds one that is missing.

### The four sides

`app/core/world_partition.py` is the one table that assigns every table of `world.db`, every `world_kv` key and every
entry of the storage folder to a side:

| Side | Meaning | In the export |
|---|---|---|
| `build` | what somebody built | yes |
| `character` | who a character is: profile, outfits, media | of an accepted one, what "What an accepted character takes along" lists; of a refused one the name and the reason |
| `play` | what happened in this world: chats, memories, inventories, users, queues, logs | no |
| `derived` | recomputed from the rest: grids, caches, the export folder itself | no |

**Something new needs a side.** Without one it is left out of the export, the server logs that once, and
`scripts/smoke_world_partition.py` fails. Where to assign it:

- a core table: `TABLES`. A build table comes after the tables its rows refer to. If only some of its rows are build
  state, add a condition to `ROW_FILTERS`; fields that change without the build changing go into `IGNORED_FIELDS`.
- a table of a skill package: the manifest key `world_tables` ([`docs/plugins.md`](plugins.md)).
- a `world_kv` key: `KV_KEYS`, or `KV_PREFIXES` for a family of keys. A skill package names the prefixes of its own keys in
  its manifest (`world_kv`).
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

### The folder

```
<world>/build_export/
  world.json                    {id, enabled}: the id of this world; enabled=false stops the automatic exports
  exports/<number>/manifest.json  the records and the file list of one export
  blobs/<sha256>                every file once, always a copy and never a link
  current.json                  {number, signature}: the valid export, replaced last
  hashes.json                   a cache, so that an unchanged file is not read again (JSON files always are, but for the characters' own in the check once a minute: what leaves of
                                one is remembered in memory while its size, its times and the names of the characters stay the same)
```

The last three exports stay, with the blobs they need. A reader calls `build_export.read_current(world_dir)` and finds the
bytes of a file under its `sha256`. The call returns `None` when the world has no export, and raises `ValueError` for a
format it does not know, `OlderFormat` for an older one: then the world has to write a new export. The automatic does that by
itself, and until then the page and the variant say that an older version wrote it. An export that is interrupted leaves the previous one valid.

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
| `characters` | every character except temporary NPCs. A refused one: `{name, refusal}` and nothing else. An accepted one (`refusal` is `""`) also has what "What an accepted character takes along" lists |
| `character_files` | name of an accepted character → `look`, `models`, `once`, `shown` → path below the character's folder → `{size, sha256}`. A group without a file is empty, a character without any file is not in the list |
| `held_items`, `held_rules`, `held_quests` | id → the accepted characters this record belongs to or names |
| `held_props` | id of a library prop → the accepted characters whose pictures it shows |
| `dropped_conditions` | `{location_id, conditions}`: how many entry conditions a place or terrain area lost; `location_id` is the id of either |
| `markers` | `{world_kv, schema_meta}`: the done-markers of the one-time migrations these records have behind them (`BUILD_MARKERS`). `null` = the marker is set, but its value may name a character and has to be computed by the reader (`COMPUTED_MARKERS`) |
| `dropped_rules` | how many rules were left out because they name a refused character or a temporary NPC |

All records come from one read transaction. If a file changes while the export is read or copied, it starts over. After
three attempts in all it fails, and the previous export stays valid. Writers are never blocked.

#### What an accepted character takes along

| Field of its entry | Content |
|---|---|
| `template`, `linked_to` | the character template; the leader of a linked body, or `""` |
| `secrets` | how many secrets the mind of this character has. Their text stays in the world |
| `profile` | who it is and how it looks, as stored |
| `soul` | section → text, for personality, tasks, presence, roleplay rules and soul |
| `once` | the starting equipment: `profile` (choices about the worn outfit), `config` (voice, chat mode, feature switches, stat rates, own backend and LoRA picks), `soul` (beliefs, lessons, goals), `worn` (`pieces`, `items`, `mesh_pieces`), `inventory`, `outfits`, `schedule` (or `null`), `home` (`location`, `room`) |

Its files: `look` holds the profile image, the full-body reference and the head of its body; `models` the T-poses, 3D models,
garment fits, jewellery fits and template fronts; `once` the pictures of its saved outfits and its skill settings; `shown` its
gallery pictures that a prop of the build shows.

Every key of a profile and a config, every soul section and every folder has a class in `app/core/world_partition.py`
(`CHARACTER_PROFILE`, `CHARACTER_CONFIG`, `CHARACTER_SOUL`, `CHARACTER_FILES`): `follow`, `once` or `local`. A template field that
is not listed follows, or arrives once when it is stored in the config; a state flag stays. A key nobody assigned is left out and
logged once, and `scripts/smoke_world_partition.py` fails when the code uses it.

A linked body carries only the soul sections it does not share with its leader. When the leader is refused, so is the body.

#### What counts as a change

The automatic compares signatures. Two things follow from what the signature covers:

- **Some changes are not noticed.** The number and the position of the pieces of an item lying in a room (`quantity`,
  `anchors`) are in the export but not in the signature, because play moves them too. The same holds for the fields in
  `IGNORED_FIELDS`: time stamps, and the "prompt was edited" flag of a place or room. An item that is added to a room or
  removed from it does count. The done-markers (`markers`) are not in the signature either, nor is the
  starting equipment of a character (`once`, its values and its files): play and the installation change it all the time.
- **An export can come without a change of the build.** The signature includes `engine`, so a server update that touches
  the schema, the side table or a boot migration leads to a new export.

### What is left out, and why

- **Play state**, users, sessions and `secrets.json`: they belong to this world alone.
- **A damaged value of the starting equipment** (inventory, outfits, schedule) leaves empty, with one warning in the log.
- **Of an accepted character** everything that is not named above: place, mood and journeys, chats and memories, the text of its
  secrets, relationships and forms of address, gallery photos, documents, known places, transformations, and unfinished, refused
  or undone steps of a build (`drafts/`, `rollback/`, `attempts/`). An item made in play is taken out of what it carries, wears and
  has in outfits. Who gave it an item is not said.
- **The record beside a picture** (`<picture>.json`), which tells who else is in it. The records of T-poses, models and garments
  leave, because the file is recognised by them; the name of another character in one is replaced by "(another character)".
  A name inside a prompt text of such a record is not replaced: only the fields about characters, picture addresses and file names are.
- **Every file of a refused character or a temporary NPC.** Their folders are not even listed.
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

### When it is written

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

### Measured

On 2026-12-23, on a copy of a world of about 16 places (69 rooms) and 160 placed props (125 props in the library), with
28 CPU threads and the files already in the disk cache:

| Step | Seconds | CPU seconds | New blobs |
|---|---|---|---|
| First export: 1,240 files, 763 MB, 1,231 different ones | 1.6–3.0 | 1.2–2.2 | 1,231 |
| "Write build export" with nothing changed | 0.3 | 0.3 | 0 |
| Automatic check with nothing changed | 0.06 | 0.06 | 0 |
| Automatic export after one edited place text | 0.12 | 0.12 | 0 |

On 2026-12-24, on a made-up world of 40 characters with 24,000 files, half of them JSON records of 3 kB: the automatic check with nothing changed takes 0.4 s of CPU,
0.9 s before it remembered the records, and 1.0 s for the first one after an export or a start. The memory it takes for that is about 8 MB.

The first export needs about as much disk space again as the exported files. Three exports are kept, so a file that was
replaced or deleted takes up space until no kept export needs it. The first export added about 20 MB of memory at its peak. In a
process that had loaded the whole server code, a check held up another thread for less than 3 ms at a time. How long a
first export takes when the files are not in the disk cache was not measured.

That world had no items, rules, quests or permanent characters. Those rules are covered by
`scripts/smoke_build_export.py` on a made-up world, not by this measurement.

### Known limits of the export

- An admin who changes only the starting equipment of a character (its home, voice, schedule or inventory) starts no automatic
  export either. The change is in the next one that is written.
- New clothes on a character lead to new models, and so to a new export.
- An item that hung on nobody and is picked up by an accepted character becomes one of its `held_items`, which counts as a change.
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

## The age rule

A character is accepted only when its age is a plain number of 18 or more. "16-17", "18+", "ca. 20", an empty field and an
unreadable profile are refused. A linked body counts with the age of its leader, unless its own stored profile states a
refused age: then it is refused, whatever the leader's age is. The export lists a refused character with
its name and the reason and nothing else. There is no switch and no parameter for this. Temporary NPCs are not listed at
all. Of an accepted character it holds the build side: profile, soul texts, equipment and files, and never play.

**In a variant nobody without such an age is active** (`app/core/variant_gate.py`; animals and temporary NPCs included). A write
that gives a refused age, or takes an accepted one away, is refused (422). A character without an accepted age has the status
`retired`: it stands nowhere, is in no roster, cannot be taken over, does not speak, runs no scheduled job, and nothing is
rendered or meshed for it (409); the result of a job that was running is dropped. Chats, memories and inventory stay, and the
Game-Admin lists the character with the reason. With an accepted age it gets back the status it had before (kept as
`retired_from` in the meta of `character_state`), not its place: it is put where it belongs, at its home or where its schedule says. Every writer of the table `characters` settles this in its own
transaction, and the server settles all of them at boot. Linking is no way back: neither side may be refused, and a refused body
that is unlinked does not get its leader's age. Who is retired while a model writes or an image renders says, does and leaves
nothing; no render takes a file out of a retired character's folder; a retired character gets no role in a new quest run or
import (a run that is open goes on). A world that is no variant has none of this.

## Checks

`scripts/smoke_variant_acceptance.py` goes through the 13 acceptance points in their order, over the routes of a base and its variant, and names the smoke of a point that has its own. The others:

`scripts/smoke_world_partition.py`, `scripts/smoke_variant_age.py`, `scripts/smoke_play_origin.py`,
`scripts/smoke_build_export.py`, `scripts/smoke_build_export_characters.py`, `scripts/smoke_build_export_triggers.py`, `scripts/smoke_build_export_routes.py`,
`scripts/smoke_build_export_page.mjs`, `scripts/smoke_variant_identity.py`, `scripts/smoke_variant_gate.py`,
`scripts/smoke_variant_units.py`, `scripts/smoke_variant_plan.py`, `scripts/smoke_variant_parked.py`, `scripts/smoke_variant_decide.py`, `scripts/smoke_variant_hints.py`, `scripts/smoke_variant_conflicts.py`, `scripts/smoke_variant_paths.py`,
`scripts/smoke_variant_marks.py`, `scripts/smoke_variant_sync.py`, `scripts/smoke_variant_crash.py`, `scripts/smoke_variant_races.py`, `scripts/smoke_variant_create.py`,
`scripts/smoke_variant_release.py`, `scripts/smoke_variant_characters.py`, `scripts/smoke_variant_acceptance_characters.py`, `scripts/smoke_variant_mentions.py`, `scripts/smoke_variant_follow.py`, `scripts/smoke_variant_routes.py`, `scripts/smoke_variant_browser.mjs`, `scripts/smoke_world_dev_variant.py`, `scripts/smoke_world_dev_variant_sync.py`, `scripts/smoke_variant_saved_unchanged.py`, `scripts/smoke_variant_random.py` and, with two real servers,
`scripts/smoke_variant_two_servers.py`.
