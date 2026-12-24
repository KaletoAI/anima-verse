"""The characters of the base in a variant: how they are read, how a sync writes them, and how they arrive.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md, stage 4. Who comes is core.variant_release, what differs core.variant_plan (units of the
kind ``character``), whether an age is accepted core.variant_age. The steps of a sync are in core.variant_sync, which holds the locks; here is what they do
with a character.

* **Only what the plan names is written**, into the profile as it lies in the row at that moment (:func:`write`). Moods, journeys, orders and everything
  else that runs in it stay as they are. The row still has to be the one the plan saw, else Moved, and the sync looks again.
* **The age is asked once more**, of the profile that will be stored: before anything is planned to be written (:func:`without_refused`) and right before
  the row is written. Whoever fails is written nothing of.
* **Arriving.** The sync writes the row with the status ``retired``, and what the character brings along into ``variant_characters.equipment``. As long as
  that is not empty nobody sees or drives it (variant_release.block_of). :func:`arrive` hands it out and empties the column in one transaction, so it
  happens once: a crash leaves all of it for the next boot, and no second sync, undo or release gives anything again.
* **Files.** Soul texts and the pictures the profile names are units. Models, garments and shown pictures are carried (variant_plan.carry); what the base said
  about them is one row per character in ``variant_base`` of a kind of its own (variant_apply.OF_A_FIGURE).
* **Nothing here starts a job.** Who is put into the world by :func:`place` starts no render by that.
"""
import hashlib
import json
import os
import sqlite3
import stat
import uuid
from dataclasses import replace
from pathlib import Path
from typing import AbstractSet, Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from app.core import build_characters, variant_age, world_partition as partition
from app.core.build_state import HashCache, Moved, as_object, look_of, read_small_file, until_stable
from app.core.db import get_connection, transaction
from app.core.log import get_logger
from app.core.paths import get_storage_dir
from app.core.soul_sections import SECTION_FILE_MAP
from app.core.timeutils import utc_now_iso
from app.core.variant import WORK_DIR
from app.core.variant_apply import OF_A_FIGURE, FileOp
from app.core.variant_paths import CHARACTERS, is_name
from app.core.variant_units import FILES, PRESENT, Unit, Units, join_character, split_character

logger = get_logger("variant_characters")

KIND = "character"
LOOK, LINKS, SOUL = "#look", "#links", "soul."

#: Path -> {size, sha256}
Files = Mapping[str, Mapping[str, Any]]


# --- reading -----------------------------------------------------------------------------------------------------------

class Read(NamedTuple):
    """V: the units of characters, and the hash of every file in them by its path below the storage folder."""
    units: Units
    files: Dict[str, str]


def arrived_here(conn: sqlite3.Connection) -> List[str]:
    """Who came from the base and is here. Not who has a row that cannot be read: nothing is compared with it, so nothing is written over it."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='variant_characters'").fetchone():
        return []       # before the tables of this code are made
    return [name for name, profile in conn.execute("SELECT c.name, c.profile_json FROM characters c JOIN variant_characters v ON v.name = c.name "
                                                   "WHERE v.arrived AND v.state <> 'own' ORDER BY c.name").fetchall() if as_object(profile) is not None]


def own_here(conn: sqlite3.Connection) -> List[str]:
    """Who is of this world: made here, or gone on with as an own one."""
    return [name for name, in conn.execute("SELECT name FROM characters WHERE name NOT IN (SELECT name FROM variant_characters WHERE arrived AND state <> 'own') "
                                           "ORDER BY name").fetchall()]


def read_one(conn: sqlite3.Connection, root: Path, name: str) -> Units:
    """The units of one character, whoever's it is; none when it is not here or its row cannot be read."""
    row = conn.execute("SELECT profile_json FROM characters WHERE name=?", (name,)).fetchone()
    if row is None or as_object(row[0]) is None:
        return {}
    return until_stable(lambda: read_characters(conn, root, [name], HashCache(root, root / WORK_DIR / "hashes.json"))).units


def read_characters(conn: sqlite3.Connection, root: Path, names: Iterable[str], hashes: HashCache) -> Read:
    """These characters as they are now, taken apart the way an export is. Moved when a file changes meanwhile."""
    from app.models.character_template import get_template
    out = Read({}, {})
    for name, person in build_characters.read(conn, names).items():
        folder, seen = build_characters.folder_of(root, name), build_characters.look(root, name)
        soul = {}
        for section, path in build_characters.soul_files(person, seen).items():
            if partition.CHARACTER_SOUL[section] == partition.FOLLOW:
                data = read_small_file(root, f"{folder}/{path}", seen[path])
                soul[section] = data.decode("utf-8", "replace")
                out.files[f"{folder}/{path}"] = hashlib.sha256(data).hexdigest()
        pictures = {}
        for path in build_characters.choose(person, seen, frozenset())["look"]:
            sha256 = out.files[f"{folder}/{path}"] = hashes.of(f"{folder}/{path}", seen[path])
            pictures[path] = {"size": seen[path][0], "sha256": sha256}
        follow = build_characters.sorted_out(person, get_template(person.template) or {})[0]
        out.units.update(split_character(name, {**follow, "template": person.template, "linked_to": person.leader}, soul, pictures))
    return out


# --- what a sync writes ------------------------------------------------------------------------------------------------

class People(NamedTuple):
    """What one sync does with characters, beside its files. ``blocked``: for whom nobody vouches, None when this step says nothing about that;
    ``named``: see variant_plan.Wanted."""
    given: Dict[str, Dict[str, Any]] = {}               # name -> field -> value
    gone: Dict[str, Set[str]] = {}
    arriving: Dict[str, Mapping[str, Any]] = {}         # name -> what it brings along
    seen: Units = {}                                    # their units as the plan saw them
    blocked: Optional[Sequence[Tuple[str, str]]] = None
    named: AbstractSet[str] = frozenset()

    @property
    def names(self) -> List[str]:
        return sorted({*self.given, *self.gone, *self.arriving})

    @property
    def leaders_before(self) -> Dict[str, str]:
        """Whose body each of them was that is here already, "" for nobody's."""
        return {name: leader_of(self.seen, name) for name in self.names if name not in self.arriving}


def names_in(units: Iterable[Unit]) -> Set[str]:
    return {ident for kind, ident, _ in units if kind == KIND}


def leader_of(units: Units, name: str) -> str:
    return str((units.get((KIND, name, LINKS)) or {}).get("linked_to") or "").strip()


def _refusal(units: Units, name: str) -> str:
    """Why this character would not be accepted in this state, a body with its leader."""
    from app.core.variant_plan import LEADER_DELETED
    from app.core.variant_release import deleted_here
    age, leader = {"age": units.get((KIND, name, "age"))}, leader_of(units, name)
    if not leader:
        return variant_age.refusal(age)
    if (KIND, leader, PRESENT) not in units:        # not one of the base's
        return variant_age.own_refusal(age) or (LEADER_DELETED if leader in deleted_here() else variant_age.refusal_of(leader))
    return variant_age.own_refusal(age) or (variant_age.UNREADABLE if leader_of(units, leader) else _refusal(units, leader))


def without_refused(plan: Any, variant: Units) -> Any:
    """The plan without the characters that would have no accepted age afterwards; they are ``blocked``. What an export says of itself is not enough."""
    while True:
        target = plan.target(variant)
        refused = {name: why for name in names_in((*plan.set, *plan.drop, *plan.base)) if (KIND, name, PRESENT) in target and (why := _refusal(target, name))}
        if not refused:
            return plan

        def stays(unit: Unit) -> bool:
            return unit[0] != KIND or unit[1] not in refused        # noqa: B023 — called right here
        plan = replace(plan, set={u: v for u, v in plan.set.items() if stays(u)}, drop={u for u in plan.drop if stays(u)},
                       base={u: v for u, v in plan.base.items() if stays(u)},
                       blocked=sorted({**refused, **dict(plan.blocked)}.items()))


def people_of(plan: Any, world: Any, once: Mapping[str, Mapping[str, Any]], *, blocks: bool = True) -> People:
    """What the plan says about characters. ValueError when the export brings something along that is none."""
    given: Dict[str, Dict[str, Any]] = {}
    gone: Dict[str, Set[str]] = {}
    for (kind, name, field), value in plan.set.items():
        if kind == KIND:
            given.setdefault(name, {})[field] = value
    for kind, name, field in plan.drop:
        if kind == KIND:
            gone.setdefault(name, set()).add(field)
    arriving = {name: equipment(once.get(name, {}).get("entry") or {}, fields.get("template") or "") for name, fields in given.items() if PRESENT in fields}
    names = {*given, *gone}
    return People(given, gone, arriving, {unit: value for unit, value in world.units.items() if unit[0] == KIND and unit[1] in names},
                  list(plan.blocked) if blocks else None)


def equipment(entry: Mapping[str, Any], template_name: str) -> Dict[str, Any]:
    """What a character brings along (build_characters.entry, ``once``), with nothing in it that does not belong there: an age or a leader would get past
    every check. ValueError when it is not of that form."""
    from app.models.character_template import get_template
    template = get_template(template_name) or {}

    def part(name: str, kind: type, of: Mapping[str, Any] = entry) -> Any:
        value = of.get(name)
        if value is not None and not isinstance(value, kind):
            raise ValueError(f"{name!r} of a character is no {kind.__name__}")
        return kind() if value is None else value

    def texts(value: Any) -> bool:
        return isinstance(value, str) and bool(value)

    worn, home, schedule = part("worn", dict), part("home", dict), part("schedule", dict)
    inventory = [{"item_id": e["item_id"], "quantity": e["quantity"], "meta": part("meta", dict, e)} for e in part("inventory", list)
                 if texts(e["item_id"]) and type(e["quantity"]) is int and e["quantity"] > 0]
    outfits = [{"id": e["id"], "name": str(e["name"]), "pieces": [i for i in part("pieces", list, e) if texts(i)], "meta": part("meta", dict, e),
                "image": e["image"] if is_name(e.get("image")) else ""} for e in part("outfits", list) if texts(e["id"])]
    return {
        "profile": {k: v for k, v in part("profile", dict).items() if partition.side_of_profile_key(k, template) == partition.ONCE},
        "config": {k: v for k, v in part("config", dict).items() if partition.side_of_config_key(k, template) == partition.ONCE},
        "soul": {k: v for k, v in part("soul", dict).items() if partition.CHARACTER_SOUL.get(k) == partition.ONCE and isinstance(v, str)},
        "worn": {**{key: {slot: i for slot, i in part(key, dict, worn).items() if texts(i)} for key in ("pieces", "mesh_pieces")},
                 "items": [i for i in part("items", list, worn) if texts(i)]},
        "inventory": inventory, "outfits": outfits,
        "schedule": {"enabled": bool(schedule.get("enabled")), "slots": [s for s in part("slots", list, schedule) if isinstance(s, dict)],
                     "meta": part("meta", dict, schedule)} if schedule else None,
        "home": {key: home[key] for key in ("location", "room") if texts(home.get(key))}}


# --- its files ---------------------------------------------------------------------------------------------------------

def path_of(name: str, path: str) -> str:
    return f"{CHARACTERS}/{name}/{path}"


def soul_path(name: str, field: str) -> str:
    """Where the text of the unit ``soul.<section>`` lies."""
    return path_of(name, SECTION_FILE_MAP[field.removeprefix(SOUL)])


def texts_in(units: Mapping[Unit, Any]) -> Dict[str, str]:
    """The soul texts among these units, by path."""
    return {soul_path(name, field): value for (kind, name, field), value in units.items()
            if kind == KIND and field.startswith(SOUL) and field.removeprefix(SOUL) in SECTION_FILE_MAP}


def known_files(conn: sqlite3.Connection) -> Dict[str, Files]:
    """What the base said about the carried files at the last sync, by character."""
    return {name: json.loads(value) for name, value in conn.execute("SELECT object_id, value FROM variant_base WHERE kind=?", (OF_A_FIGURE,)).fetchall()}


class _Lying:
    """The hash of what lies in the world, "" for nothing."""

    def __init__(self, root: Path, hashes: HashCache):
        self.root, self.hashes = root, hashes

    def __call__(self, path: str) -> str:
        try:
            info = os.lstat(self.root / path)
        except (FileNotFoundError, NotADirectoryError):
            return ""
        return self.hashes.of(path, look_of(info)) if stat.S_ISREG(info.st_mode) else "no file"


def _stem(path: str) -> str:
    folder, _, name = path.rpartition("/")
    return f"{folder}/{name.split('.')[0]}"


class Changes(NamedTuple):
    """The files a sync writes or removes, and what is known of the carried ones afterwards (None = nothing any more)."""
    ops: List[FileOp]
    base: Dict[Unit, Optional[Files]]


def _unit_files(plan: Any, world: Any, known: Mapping[str, Files], lying: _Lying) -> Dict[str, FileOp]:
    """For the units among them. A picture that lies there and is not what the base brought stays: place_files() keeps it, and says so."""
    ops: Dict[str, FileOp] = {}
    for path, text in texts_in(plan.set).items():
        if (now := lying(path)) != hashlib.sha256(text.encode("utf-8")).hexdigest():
            ops[path] = FileOp(path, "", now if path in world.on_disk else "", text)
    for path in texts_in({unit: "" for unit in plan.drop}):
        if path in world.on_disk:
            ops[path] = FileOp(path, "", world.on_disk[path])
    for (kind, name, field), value in plan.set.items():
        if (kind, field) != (KIND, LOOK):
            continue
        came = known.get(name, {})
        for below, info in (value.get(FILES) or {}).items():
            path = path_of(name, below)
            now = lying(path)
            if now != info["sha256"]:
                as_it_came = path in world.on_disk or below in came and came[below]["sha256"] == now
                ops[path] = FileOp(path, info["sha256"], now if as_it_came else "")
    return ops


def file_changes(plan: Any, world: Any, new: Any, people: People, known: Mapping[str, Files], root: Path, hashes: HashCache) -> Changes:
    """What a sync does with the files of characters. ``new``: the Wanted of the export."""
    from app.core.variant_plan import carry
    lying = _Lying(root, hashes)
    ops, base = _unit_files(plan, world, known, lying), {}
    there = names_in(unit for unit in plan.target(world.units) if unit[2] == PRESENT)
    for name in sorted(there & new.carried.keys() - dict(plan.blocked).keys()):
        said, came = new.carried[name], known.get(name, {})
        differ = {_stem(path) for path in {*said, *came} if (said.get(path) or {}).get("sha256") != (came.get(path) or {}).get("sha256")}
        if differ:
            lies = {path: {"sha256": lying(path_of(name, path))} for path in build_characters.look(root, name) if _stem(path) in differ}
            done = carry(came, said, lies)
            for path in (*done.add, *done.replace):
                ops.setdefault(path_of(name, path), FileOp(path_of(name, path), said[path]["sha256"], (lies.get(path) or {}).get("sha256", "")))
            if done.base != came:
                base[(OF_A_FIGURE, name, PRESENT)] = done.base
    for name, brings in people.arriving.items():
        files = [FileOp(path_of(name, path), info["sha256"], "") for path, info in new.once[name]["files"].items()]
        files += [FileOp(path_of(name, SECTION_FILE_MAP[section]), "", "", text) for section, text in brings["soul"].items()]
        for op in files:
            if not lying(op.path):
                ops.setdefault(op.path, op)
    return Changes(sorted(ops.values()), base)


def files_back(plan: Any, world: Any, rows: Iterable[Tuple[str, str, str]], base_before: Mapping[str, Files], known: Mapping[str, Files], root: Path,
               hashes: HashCache) -> Changes:
    """The same for an undo. ``rows``: (path, what the sync put there, what lay there before) of the characters it is about; ``base_before``: what was known of
    their carried files before it. A file goes back while everything the sync put under its name is as it put it, and nothing that stays names it."""
    lying = _Lying(root, hashes)
    ops = _unit_files(plan, world, known, lying)
    there = names_in(unit for unit in plan.target(world.units) if unit[2] == PRESENT)
    named = {path_of(name, below) for (kind, name, field), value in plan.target(world.units).items() if (kind, field) == (KIND, LOOK) for below in value.get(FILES) or {}}
    stems: Dict[Tuple[str, str], List[Tuple[str, str, str]]] = {}
    for path, put, was in rows:
        name, below = path.split("/", 2)[1:]
        if name in there and not below.startswith("soul/"):
            stems.setdefault((name, _stem(below)), []).append((path, put, was))
    base: Dict[Unit, Optional[Files]] = {}
    for (name, stem), files in sorted(stems.items()):
        if any(path in named or lying(path) != put for path, put, _ in files):
            continue
        for path, put, was in files:
            ops.setdefault(path, FileOp(path, was, put))
        if name in base_before or name in known:
            unit = (OF_A_FIGURE, name, PRESENT)
            now = {path: info for path, info in (base.get(unit) or known.get(name, {})).items() if _stem(path) != stem}
            base[unit] = {**now, **{path: info for path, info in base_before.get(name, {}).items() if _stem(path) == stem}}
    return Changes(sorted(ops.values()), base)


# --- into the rows -----------------------------------------------------------------------------------------------------

def write(conn: sqlite3.Connection, root: Path, people: People, hashes: HashCache, touched: Iterable[str]) -> List[str]:
    """In the transaction of a sync, which holds the locks of these characters: their rows, leaders first; who it wrote, for the caller to settle
    (variant_gate.settle_on). ``touched``: everybody it writes something of, a file too. Moved when one of them is not here any more, when a row is
    not what the plan saw, or would be left without an accepted age."""
    if set(touched) - people.arriving.keys() - set(arrived_here(conn)):
        raise Moved("a character went")
    if not people.names:
        return []
    old = [name for name in people.names if name not in people.arriving]
    if read_characters(conn, root, [name for name in arrived_here(conn) if name in old], hashes).units != people.seen:
        raise Moved("a character changed")
    now = utc_now_iso()
    names = sorted(people.names, key=lambda name: (bool(((people.given.get(name) or {}).get(LINKS) or {}).get("linked_to")), name))
    for name in names:
        row = conn.execute("SELECT profile_json FROM characters WHERE name=?", (name,)).fetchone()
        if (row is None) != (name in people.arriving):
            raise Moved(f"{name} came or went")
        stored = as_object(row[0]) if row else {"character_name": name, "created_by": ""}
        profile = join_character(stored, people.given.get(name, {}), people.gone.get(name, ()))
        if (reason := _stored_refusal(profile)):
            raise Moved(f"{name} would have no accepted age ({reason})")
        text = json.dumps(profile, ensure_ascii=False)
        if row is None:
            _bring(conn, name, profile, text, people.arriving[name], now)
        elif profile != stored:
            conn.execute("UPDATE characters SET template=?, profile_json=?, updated_at=? WHERE name=?", (profile.get("template") or "", text, now, name))
    return names


def _stored_refusal(profile: Dict[str, Any]) -> str:
    from app.core import read_scope
    leader = str(profile.get("linked_to") or "").strip()
    if not leader:
        return variant_age.refusal(profile)
    read_scope.clear()      # judged is what this transaction has written
    return variant_age.own_refusal(profile) or variant_age.refusal_of(leader)


def _bring(conn: sqlite3.Connection, name: str, profile: Mapping[str, Any], text: str, brings: Mapping[str, Any], now: str) -> None:
    """The row of somebody who arrives: retired, until arrive() has handed out what it brings along."""
    from app.models.character import RETIRED_STATUS
    conn.execute("INSERT INTO characters (name, template, profile_json, config_json, status, created_at, updated_at) VALUES (?, ?, ?, '{}', ?, ?, ?)",
                 (name, profile.get("template") or "", text, RETIRED_STATUS, now, now))
    conn.execute("INSERT INTO character_state (character_name, meta) VALUES (?, '{}') ON CONFLICT(character_name) DO NOTHING", (name,))
    conn.execute("UPDATE variant_characters SET arrived=1, equipment=? WHERE name=?", (json.dumps(brings, ensure_ascii=False), name))


# --- arriving ----------------------------------------------------------------------------------------------------------

def owed(conn: sqlite3.Connection) -> List[str]:
    """Who came and has not got what it brings along."""
    return [name for name, in conn.execute("SELECT name FROM variant_characters WHERE equipment<>'' ORDER BY name").fetchall()]


def texts_owed(conn: sqlite3.Connection) -> Dict[str, str]:
    """The soul texts that arrive once with them, by path."""
    return {path_of(name, SECTION_FILE_MAP[section]): text for name, brings in
            conn.execute("SELECT name, equipment FROM variant_characters WHERE equipment<>''").fetchall() for section, text in json.loads(brings)["soul"].items()}


def settle_arrivals() -> List[Dict[str, str]]:
    """Hand out what is owed and put everybody of the base who stands nowhere where they belong. The gate is open. Says {name, what, id}: what could not be
    handed out, now or earlier, as long as no admin has seen it, and who still has no place. Whatever fails is logged and stays owed: until the next
    sync or boot nobody sees that character."""
    from app.core.variant_apply import unfinished
    from app.core.variant_release import arrived, missing
    homeless: List[Dict[str, str]] = []
    conn = get_connection()
    if unfinished(conn) is None:        # else its files are on their way
        for step, names in ((arrive, owed(conn)), (place, sorted(arrived()))):
            for name in names:
                try:
                    if step(name) is False:
                        homeless.append({"name": name, "what": "place", "id": ""})
                except Exception as e:  # noqa: BLE001 — one of them must not keep the others
                    logger.error("After the sync: %s could not be settled: %s", name, e, exc_info=True)
    return [*({"name": name, **one} for name, left in missing().items() for one in left), *homeless]


def arrive(name: str) -> None:
    """Hand out what a character brings along, and let it into the world with the status the gate allows. One transaction: a second call finds nothing.
    What it names and this world does not have (a hidden item, a deleted room) is left out and noted (variant_release.missing)."""
    from app.core import figure, variant_gate
    from app.core.keyed_lock import keyed_lock
    missing: List[Dict[str, str]] = []
    with keyed_lock("character_profile", name), transaction() as conn:
        row = conn.execute("SELECT equipment FROM variant_characters WHERE name=?", (name,)).fetchone()
        if row is None or not row[0]:
            return
        stored = conn.execute("SELECT profile_json, config_json FROM characters WHERE name=?", (name,)).fetchone()
        if stored is not None:
            missing = _hand_out(conn, name, stored[0], stored[1], json.loads(row[0]))
        conn.execute("UPDATE variant_characters SET equipment='', missing=? WHERE name=?", (json.dumps(missing, ensure_ascii=False) if missing else "", name))
        changes = variant_gate.settle_on(conn, name)
    figure.invalidate()     # with the reads of this scope
    variant_gate.finish(changes, quiet=True)
    for one in missing:
        logger.warning("%s arrived without %s %s, which is not in this world", name, one["what"], one["id"])
    logger.info("%s has arrived", name)


def _hand_out(conn: sqlite3.Connection, name: str, profile_json: str, config_json: str, brings: Mapping[str, Any]) -> List[Dict[str, str]]:
    from app.models.character import OFFMAP_SLEEP_SENTINEL
    from app.models.inventory import get_item
    now, no_place = utc_now_iso(), ("", "__sleep__", OFFMAP_SLEEP_SENTINEL)
    missing: List[Dict[str, str]] = []

    def without(what: str, ident: str) -> bool:
        if {"what": what, "id": ident} not in missing:
            missing.append({"what": what, "id": ident})
        return False

    def item(ident: str) -> bool:
        return get_item(ident) is not None or without("item", ident)

    def location(ident: str) -> bool:
        return ident in no_place or bool(conn.execute("SELECT 1 FROM locations WHERE id=?", (ident,)).fetchone()) or without("place", ident)

    profile, config = as_object(profile_json), as_object(config_json)
    if profile is None or config is None:
        raise ValueError(f"the row of {name} cannot be read")
    home, place_id = {}, brings["home"].get("location", "")
    if place_id and location(place_id):
        home["home_location"] = place_id
        room = brings["home"].get("room", "")
        if room and (conn.execute("SELECT 1 FROM rooms WHERE location_id=? AND id=?", (place_id, room)).fetchone() or without("room", room)):
            home["home_room"] = room

    worn = brings["worn"]
    row = conn.execute("SELECT meta FROM character_state WHERE character_name=?", (name,)).fetchone()
    meta = {**((as_object(row[0]) if row else None) or {}), "equipped_items": [i for i in worn["items"] if item(i)],
            **{key: {slot: i for slot, i in worn[of].items() if item(i)} for key, of in (("equipped_pieces", "pieces"), ("equipped_mesh_pieces", "mesh_pieces"))}}
    conn.execute("INSERT INTO character_state (character_name, meta) VALUES (?, ?) ON CONFLICT(character_name) DO UPDATE SET meta=excluded.meta",
                 (name, json.dumps(meta, ensure_ascii=False)))

    for entry in brings["inventory"]:
        if item(entry["item_id"]):
            conn.execute("INSERT INTO inventory_items (character_name, item_id, quantity, acquired_at, meta) VALUES (?, ?, ?, ?, ?) "
                         "ON CONFLICT(character_name, item_id) DO NOTHING", (name, entry["item_id"], entry["quantity"], now, json.dumps(entry["meta"], ensure_ascii=False)))
    for outfit in brings["outfits"]:
        taken = conn.execute("SELECT 1 FROM outfits_sets WHERE id=?", (outfit["id"],)).fetchone()
        conn.execute("INSERT INTO outfits_sets (id, character_name, name, pieces, image, meta, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (
            uuid.uuid4().hex[:8] if taken else outfit["id"], name, outfit["name"], json.dumps([i for i in outfit["pieces"] if item(i)], ensure_ascii=False),
            outfit["image"], json.dumps({k: v for k, v in outfit["meta"].items() if k != "hairstyle" or not v or item(str(v))}, ensure_ascii=False), now))
    schedule, slots = brings["schedule"], []
    if schedule is not None:
        slots = [slot if location(str(slot.get("location") or "")) else {**slot, "location": ""} for slot in schedule["slots"]]
        meta = {**schedule["meta"], **({"slots": slots} if "slots" in schedule["meta"] else {}), **({"character": name} if "character" in schedule["meta"] else {})}
        conn.execute("INSERT INTO daily_schedules (character_name, enabled, slots, meta) VALUES (?, ?, ?, ?) ON CONFLICT(character_name) DO NOTHING",
                     (name, int(schedule["enabled"]), json.dumps(slots, ensure_ascii=False), json.dumps(meta, ensure_ascii=False)))
    # Who does not know a place cannot go there: home and every place of the day are known, as world_dev_apply does it.
    known = dict.fromkeys(ident for ident in (home.get("home_location", ""), *(str(slot.get("location") or "") for slot in slots)) if ident not in no_place)
    conn.execute("UPDATE characters SET profile_json=?, config_json=?, updated_at=? WHERE name=?", (
        json.dumps({**profile, **brings["profile"]}, ensure_ascii=False),
        json.dumps({**config, **brings["config"], **home, "known_locations": list(known)}, ensure_ascii=False), now, name))
    return missing


def place(name: str) -> bool:
    """Put a character of the base where it belongs; False when it stands nowhere and nothing says where that is."""
    from app.core.belonging import needs_placing
    from app.core.variant_gate import stored_profile
    return stored_profile(name) is None or not needs_placing(name) or bool(place_quietly(name))


def place_quietly(name: str, where: Tuple[str, str] = ("", "")) -> str:
    """belonging.place_where_they_belong without a picture or a figure being made for it: for what a sync does, and for whom only the variant carries.
    Nothing for somebody who was deleted. ``where``: (location, room) to put it instead."""
    from app.core import belonging, expression_regen, linked_characters, world_dev_media
    from app.core.variant_gate import stored_profile
    if stored_profile(name) is None:
        return ""
    held = f"variant:{name}"        # no World Dev run has this id
    mine = not world_dev_media.is_deferred(name)
    if mine:
        world_dev_media.defer(name, held)
    try:
        with expression_regen.nothing_automatic():
            if where[0]:
                return "family" if linked_characters.place_at(name, *where) else ""
            return belonging.place_where_they_belong(name)
    finally:
        if mine:
            world_dev_media.release_turn(held)


# --- afterwards --------------------------------------------------------------------------------------------------------

def refresh(names: Iterable[str], paths: Iterable[str]) -> None:
    """What a profile save drops and tells after it wrote, for rows and files that a sync wrote (variant_refresh)."""
    from app.core import figure, linked_characters, sync_topics
    from app.models.character_template import invalidate_source_file
    root = get_storage_dir()
    linked_characters.invalidate()
    for path in paths:
        if "/soul/" in path:
            invalidate_source_file(root / path)
    figure.invalidate()     # with the reads of this scope
    for name in sorted(names):
        sync_topics.changed_at(name, topics=("presence", "self"))


def forget_expressions(names: Iterable[str]) -> None:
    """A picture of a face that is being made shows the old one. Only once the gate is open: who makes it may hold this lock and wait there."""
    from app.core.expression_regen import invalidate_publication
    for name in sorted(names):
        invalidate_publication(name)
