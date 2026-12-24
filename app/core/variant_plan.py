"""What a sync would change: the base at the last sync (B), the base now (N) and the variant now (V), compared unit by unit.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 4. Units and what counts as equal: core.variant_units.

    V = B            N is taken
    V ≠ B, N = B     the deviation stays (``own``)
    V = N ≠ B        equal by now, B follows
    all different    a conflict, V stays

Objects: one only in N is taken, one only in V is ``added``, one in B that V no longer has is ``hidden`` and stays so whatever the base
changes in it. What the base says anew may point to a hidden one (a door to a hidden room, a placement of a hidden prop): that is
taken as it is and is no conflict; an ordinary deletion leaves such targets too. Where the comparison is of an object, only the
outermost one is named: a place, not each of its rooms.

A conflict never advances B, so every later comparison finds it again; nothing has to remember it.

* The base deleted something. It goes with everything in it, unless it holds content of the variant (an addition or a deviation), or
  something that stays points to it and the base does not: then all of it stays, as one conflict. So does an item in use.
* Loose things (:data:`PARKABLE`) make sense in another room. When additions of these kinds are all that holds something the base deleted, it goes,
  and they are ``parked`` (core.variant_parked). What a parked one points to stays; its prop stays with all its variants as long as it is
  parked, as a conflict (``PARKED``) that can only be kept. An undo parks nothing.
* Both sides added the same id: a conflict of the whole object, unless they are equal.
* Items in rooms: players pick them up and lay them down, so neither an entry only here nor a missing one says anything. One the base
  took away goes if it lies as it was laid (number and places); else it is the variant's from now on.
* A prop variant whose screen, sign, … deviates keeps its own model, with the motion, size and light computed for it: the base's new files
  are not for it. As long as it still shows the base's model, or when a changed description was taken over, it is in ``stale_media``.
* When the base made a hologram of a screen, or a lantern string of steam, the whole description is one decision.
* The size and the light of a built prop variant come with its model or are set by hand. Where one of N and V has the size by hand and the other as built, its
  three sides are one decision; and whoever has none set any more has what was built. No side of a size is ever missing.
* What an object shows is a prop AND its variant: where the prop changed, both are one decision. A pick of a variant (a placement shows
  the second lamp) that could not be shown afterwards is a conflict. One the plan would bring is not taken; when it is one of the
  variant, the whole prop waits.
* A cache (variant_units.CACHES) is taken when it is new, and missed by nobody.
* A character is an object only once an admin released it (core.variant_release). One the base does not vouch for any more, or says nothing
  about, counts as unchanged: the plan names it as ``blocked`` and never drops it. The age is the base's (variant_units.OF_THE_BASE).
* The models, garments and shown pictures of a character are no units but ``carried``: :func:`carry`.

:func:`make_plan` is pure; :func:`wanted` reads an export, :func:`current` the active world.
"""
import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass, field as with_default, replace
from pathlib import Path
from typing import AbstractSet, Any, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from app.core import variant_age, variant_parked
from app.core.build_files import cleaned
from app.core.build_names import name_finder
from app.core.build_state import Built, HashCache, Part, ReadFile, holders, read_part, read_rows, read_settings, read_without_characters, until_stable
from app.core.character_name import name_key
from app.core.variant import WORK_DIR
from app.core.variant_references import references
from app.core.variant_units import (BY_HAND, DIMS, FILES, IMAGE, LOOSE_FILE, ORDER, PRESENT, UNNAMED, CACHES, FOLLOWS_GLB, GROUPS, ID_LISTS, Joined, Object,
                                    OF_THE_BASE, RECORDS, Unit, Units, completed, has_whole, showing, is_shared_document, join, lies_in, parent_of, parts_of, same, split,
                                    split_character)

BOTH_CHANGED, DELETED, SAME_ID, FILE_EXISTS, IN_USE, PARKED = "both changed", "deleted in base", "same id", "file exists", "in use", "parked"
#: Kinds that make sense in another room than the one they are in.
PARKABLE = ("placement", "room_light")

#: What the model of a prop variant is made from. The groups of a sign and a screen belong to it.
_MODEL_KEYS = ("screen", "hologram", "effect", "sign", "house", "building")
_MODEL_GROUPS = tuple(name for name, fields in GROUPS["prop_variant"].items() if fields[0].split(".")[0] in _MODEL_KEYS)
#: Kinds that are a file or a set of files and nothing else.
_FILE_KINDS = ("gallery_image", "place_model", "ui_file", "file")
#: Kinds that show a prop variant by its position, or have the variants.
_PICKING = ("prop", "prop_variant", "placement", "facade_sign", "world_prop", "terrain_area")
#: The sidecars of models that split() wants to read beside the shared documents.
_MODEL_SIDECAR = re.compile(r"^(?:props/[^/]+/model[^/]*|locations/[^/]+/model3d/[^/]+)\.json$")
#: How an object is held back in an export, and its kind.
_HELD = {"held_items": "item", "held_rules": "rule", "held_quests": "quest"}
#: Why the base does not vouch for a character, beside the refusals of variant_age.
GONE, LEADER_WAITS, LEADER_DELETED = "deleted in the base", "its leader is not released", "its leader was deleted here"
#: The groups of a character's files (world_partition.CHARACTER_FILE_GROUPS) that are units, those that are carried, and those that only arrive.
_LOOK, _CARRIED, _ONCE = "look", ("models", "shown"), "once"

#: Path -> {size, sha256}
Files = Mapping[str, Mapping[str, Any]]


class Conflict(NamedTuple):
    """``field`` is "" when it is about the whole object; then the three values say whether it is there (True or None)."""
    kind: str
    object_id: str
    field: str
    base: Any
    new: Any
    variant: Any
    reason: str


class Wanted(NamedTuple):
    """N. ``held`` waits in the base until a character is released: it is not in ``units``, and that does not mean it was deleted. ``blocked``: who
    is released and not vouched for, and why; ``carried``: of the others the files that are no units, by their path below the character's folder;
    ``once``: what each brings along when it arrives, as {"entry": see build_characters.entry, "files": the same way}; ``named``: everybody the
    export names, accepted or not."""
    units: Units
    held: AbstractSet[Object]
    blocked: Tuple[Tuple[str, str], ...] = ()
    carried: Mapping[str, Files] = {}
    once: Mapping[str, Mapping[str, Any]] = {}
    named: AbstractSet[str] = frozenset()


@dataclass(frozen=True)
class Plan:
    """``set`` and ``drop`` turn V into the wanted state (:meth:`target`). ``base`` is what B says afterwards, None for a unit that is no
    more. A dropped place or room takes the items players laid there along: they are in ``drop`` as well, and so is what is ``parked``.
    ``blocked``: (name, reason) of the released characters the base does not vouch for; nothing of them is in ``set``, ``drop`` or ``base``."""
    set: Units
    drop: Set[Unit]
    base: Dict[Unit, Any]
    own: List[Unit]
    added: List[Object]
    hidden: List[Object]
    conflicts: List[Conflict]
    stale_media: List[Object]
    parked: List[Object] = with_default(default_factory=list)
    blocked: List[Tuple[str, str]] = with_default(default_factory=list)

    @property
    def empty(self) -> bool:
        """Whether there is nothing to write. There may be conflicts."""
        return not (self.set or self.drop or self.base)

    def target(self, variant: Units) -> Units:
        """The whole state the variant should have, as variant_units.join wants it."""
        return {**{unit: value for unit, value in variant.items() if unit not in self.drop}, **self.set}

    def counts(self) -> Dict[str, int]:
        """Objects, the outermost ones; ``conflicts`` are single decisions."""
        def outermost(units: Iterable[Unit]) -> int:
            there = {unit[:2] for unit in units if unit[2] == PRESENT}
            return sum(parent_of(*one) not in there for one in there)

        touched = [*self.set, *self.drop]
        whole = {unit[:2] for unit in touched if unit[2] == PRESENT}
        return {"new": outermost(self.set), "changed": len({unit[:2] for unit in touched} - whole), "deleted": outermost(self.drop),
                "conflicts": len(self.conflicts), "own": len({unit[:2] for unit in self.own}), "only_here": len(self.added),
                "hidden": len(self.hidden), "parked": len(self.parked)}


# --- the states --------------------------------------------------------------------------------------------------------

def _is_document(path: str) -> bool:
    return is_shared_document(path) or bool(_MODEL_SIDECAR.match(path)) and not path.endswith(FOLLOWS_GLB)


def _parsed(data: bytes) -> Optional[Dict[str, Any]]:
    """The JSON object in a file; without one the file is compared as a file."""
    try:
        value = json.loads(data)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def refusals(manifest: Mapping[str, Any]) -> Dict[str, str]:
    """Every character an export names -> why it is not accepted, "" when it is. What the export says itself, and the age once more: it was
    written by another world. A body answers for its leader."""
    entries = {entry["name"]: entry for entry in manifest.get("characters") or ()}

    def judged(entry: Mapping[str, Any]) -> str:
        profile, leader = entry.get("profile") or {}, entry.get("linked_to")
        if entry["refusal"] or not leader:
            return entry["refusal"] or variant_age.refusal(profile)
        above = entries.get(leader)
        if above is None or above.get("linked_to"):
            return variant_age.UNREADABLE
        return variant_age.own_refusal(profile) or judged(above)

    return {name: judged(entry) for name, entry in entries.items()}


def blocks(manifest: Mapping[str, Any], released: AbstractSet[str]) -> List[Tuple[str, str]]:
    """The released characters this export does not vouch for, with the reason, by name."""
    said = refusals(manifest)
    leaders = {entry["name"]: entry.get("linked_to") for entry in manifest.get("characters") or ()}

    def reason(name: str) -> str:
        found = said.get(name, GONE)
        return found or (LEADER_WAITS if leaders[name] and leaders[name] not in released else "")

    return [(name, why) for name in sorted(released) if (why := reason(name))]


def wanted(manifest: Mapping[str, Any], blobs: Path, released: AbstractSet[str] = frozenset()) -> Wanted:
    """N: what an export says, with the ``released`` characters it vouches for. Without what waits for the others: an item as long as none of those who
    have it is released, a rule or quest as long as one it names is not; a prop comes without the pictures of those who are not.
    FileNotFoundError when a blob was swept meanwhile: there is a newer export. ValueError for a damaged one."""
    blocked = blocks(manifest, released)
    here = released - {name for name, _ in blocked}
    documents: Dict[str, Any] = {}
    for path, info in manifest["files"].items():
        if not _is_document(path):
            continue
        data = (blobs / info["sha256"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != info["sha256"]:
            raise ValueError(f"build export: the blob of {path} is damaged")
        folder, record = path.split("/")[:2]
        shown = manifest["held_props"].get(record, ()) if folder == "props" else ()
        names = [name for name in shown if name not in here]
        if names and is_shared_document(path):
            waiting = {name_key(name) for name in names}
            data, _ = cleaned(path, data, lambda name: name_key(name) in waiting,  # noqa: B023 — called right here
                              name_finder([name for name in shown if name in here], names, letter=r"[^\W_]"), {})
        document = _parsed(data)
        if document is not None:
            documents[path] = document
    units = split(manifest["tables"], manifest["config"], manifest["world_setup"], manifest["walk_bounds"], manifest["settings"],
                  documents, manifest["files"])
    held = {(kind, ident) for key, kind in _HELD.items() for ident, names in manifest[key].items()
            if (here.isdisjoint(names) if kind == "item" else not here.issuperset(names))}
    units = {unit: value for unit, value in units.items() if unit[:2] not in held}
    files, carried, once = manifest.get("character_files") or {}, {}, {}
    for entry in manifest.get("characters") or ():
        if entry["name"] in here:
            groups = files.get(entry["name"]) or {}
            units.update(split_character(entry["name"], {**entry["profile"], "template": entry["template"], "linked_to": entry["linked_to"]},
                                         entry["soul"], groups.get(_LOOK) or {}))
            carried[entry["name"]] = {path: info for group in _CARRIED for path, info in (groups.get(group) or {}).items()}
            once[entry["name"]] = {"entry": entry.get("once") or {}, "files": groups.get(_ONCE) or {}}
    return Wanted(units, held, tuple(blocked), carried, once, frozenset(entry["name"] for entry in manifest.get("characters") or ()))


def as_the_base_has_it(base: Units, new: Wanted) -> Units:
    """N for a comparison. What the base holds back counts as unchanged, and so does every character it says nothing about: one that is refused,
    deleted there or not released any more is never taken away here."""
    there = {unit[1] for unit in new.units if unit[0] == "character"}
    return {**new.units, **{unit: value for unit, value in base.items()
                            if unit[:2] in new.held or unit[0] == "character" and unit[1] not in there}}


class World(NamedTuple):
    """The active world at one moment. ``units`` is V. ``stored`` is what lies there, with everything play put into it, as
    variant_units.join wants it, without the characters; ``on_disk`` the hash of every build file, config.json, world_setup.json and the
    character files that are units included; ``in_use`` the
    items in inventories, clothing and outfits; ``parked_props`` the props of what is parked; ``put_aside`` all that was ever parked."""
    units: Units
    stored: Joined
    on_disk: Dict[str, str]
    in_use: AbstractSet[str]
    parked_props: AbstractSet[str] = frozenset()
    put_aside: Tuple[variant_parked.Row, ...] = ()


def current(conn: sqlite3.Connection, root: Path) -> Units:
    """V: what is built in the active world now. Remembers the hashes of its files in ``.variant/hashes.json``. ExportUnstable when the
    world does not hold still."""
    return read_world(conn, root).units


def read_world(conn: sqlite3.Connection, root: Path) -> World:
    """:func:`current` with what a sync has to know beside it. In the caller's transaction, else in one of its own."""
    from app.core.variant_characters import arrived_here, read_characters       # it builds on this module
    hashes = HashCache(root, root / WORK_DIR / "hashes.json")

    def attempt() -> Tuple[Any, ...]:
        snapshot = not conn.in_transaction
        if snapshot:
            conn.execute("BEGIN")
        try:
            rows = read_rows(conn)
            return (*read_without_characters(conn, root, hashes), rows, read_settings(conn), frozenset(holders(conn, rows["items"])),
                    variant_parked.rows(conn), read_characters(conn, root, arrived_here(conn), hashes))
        finally:
            if snapshot:
                conn.rollback()

    built, config, setup, files, rows, kept, in_use, put_aside, people = until_stable(attempt)
    if hashes.learned:
        hashes.save((*(file.path for file in files), *people.files))
    documents, units = _units_of(built, config, setup, files)
    infos = {file.path: file.info for file in files}
    whole = dict(documents)
    for path in [file.path for file in files if file.rewritten]:      # with what it says about rooms play made
        data = (root / path).read_bytes()
        infos[path] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        document = _parsed(data) if _is_document(path) else None
        if document is not None:
            whole[path] = document
    units.update(people.units)
    on_disk = {**{path: info["sha256"] for path, info in infos.items()}, **people.files}
    for path in ("config.json", "world_setup.json"):
        if (root / path).is_file():
            on_disk[path] = hashlib.sha256((root / path).read_bytes()).hexdigest()
    return World(units, Joined(rows, config, setup, kept.pop("walk.bounds", None), kept, whole, infos), on_disk, in_use,
                 frozenset(row.prop_id for row in put_aside if row.status == "parked" and row.prop_id), put_aside)


def _units_of(built: Built, config: Dict[str, Any], setup: Dict[str, Any], files: Sequence[ReadFile]) -> Tuple[Dict[str, Any], Units]:
    """(the parsed JSON files, the units) of what read_without_characters() or read_part() read."""
    documents = {file.path: document for file in files
                 if file.leaves is not None and _is_document(file.path) and (document := _parsed(file.leaves)) is not None}
    settings = dict(built.settings)
    return documents, split(built.tables, config, setup, settings.pop("walk.bounds", None), settings, documents, {file.path: file.info for file in files})


#: Kind -> the folders with a folder of files per object.
_FOLDERS = {"place": ("locations", "world_gallery"), "item": ("items", "footwear", "jewellery"), "prop": ("props",)}


#: Storage folder -> the hashes of its files, for :func:`read_object`: the file they lie in is as long as the world is big.
_hashes: Dict[Path, HashCache] = {}


def kept_hashes(root: Path) -> HashCache:
    """The hashes of this storage folder, read from their file once per process."""
    hashes = _hashes.get(root)
    if hashes is None:
        hashes = _hashes[root] = HashCache(root, root / WORK_DIR / "hashes.json")
    return hashes


def read_object(conn: sqlite3.Connection, root: Path, kind: str, ident: str) -> Units:
    """V of one object that stands alone (a place, a prop, a row, the settings) with all that lies in it, as :func:`read_world` would say it, without a look at
    the rest of the world. ExportUnstable when its files do not hold still."""
    hashes = kept_hashes(root)
    columns = {table: record.keys[0] for table, record in RECORDS.items() if record.kind == kind}
    part = Part(ident, {**columns, **({"rooms": "location_id"} if kind == "place" else {})}, _FOLDERS.get(kind, ()), kind == "place", kind == "settings")
    built, config, setup, files = until_stable(lambda: read_part(conn, root, hashes, part))
    return {unit: value for unit, value in _units_of(built, config, setup, files)[1].items() if lies_in(unit[:2], (kind, ident))}


# --- the comparison ----------------------------------------------------------------------------------------------------

def make_plan(base: Units, new: Wanted, variant: Units, in_use: AbstractSet[str], parked_props: AbstractSet[str] = frozenset(), *,
              park: bool = True) -> Plan:
    """``in_use``: the items in inventories, clothing and outfits of the variant; ``parked_props``: the props of what is parked already. What
    the base holds back counts as unchanged (:func:`as_the_base_has_it`), so what the variant has of it stays as it is. Without ``park`` a loose thing keeps the room it
    is in, like any other addition."""
    plan = _Comparison(base, as_the_base_has_it(base, new), variant, in_use, parked_props, park).plan()
    return replace(plan, blocked=list(new.blocked))


class Carried(NamedTuple):
    """What a sync does with files that are no units: copy ``add``, copy ``replace`` over what lies there. ``base``: what B says about them afterwards."""
    add: List[str]
    replace: List[str]
    base: Dict[str, Mapping[str, Any]]


def carry(base: Files, new: Files, variant: Files) -> Carried:
    """The files made for a character: new ones are added, those the variant still has as they came are replaced, everything else is left alone.
    Nothing is deleted and nothing is a conflict. A model, its texture and its sidecar go together: all that lies in one folder under one name up
    to the first dot."""
    def together(files: Files) -> Dict[str, Dict[str, str]]:
        out: Dict[str, Dict[str, str]] = {}
        for path, info in files.items():
            folder, _, name = path.rpartition("/")
            out.setdefault(f"{folder}/{name.split('.')[0]}", {})[path] = info["sha256"]
        return out

    said = Carried([], [], dict(base))
    b, n, v = map(together, (base, new, variant))
    for stem, files in sorted(n.items()):
        came, here = b.get(stem, {}), v.get(stem, {})
        # an entry may be there half: a sync that was broken off has put some of its files into place
        as_it_came = came.keys() <= here.keys() and all(sha in (came.get(path), files.get(path)) for path, sha in here.items())
        if files == came or not as_it_came:
            continue
        said.add.extend(sorted(files.keys() - here.keys()))
        said.replace.extend(sorted(path for path in files.keys() & here.keys() if files[path] != here[path]))
        said.base.update({path: new[path] for path in files})
    return said


def describes_model(unit: Unit) -> bool:
    """Whether the model of a prop variant is made from this."""
    return unit[0] == "prop_variant" and (unit[2].split(".")[0] in _MODEL_KEYS or unit[2] in _MODEL_GROUPS)


def keeps_model(described: Iterable[Unit], base: Units, new: Units, variant: Units) -> bool:
    """Whether the variant describes the model otherwise than the base ever did."""
    return any(not same(unit, variant.get(unit), base.get(unit)) and not same(unit, variant.get(unit), new.get(unit)) for unit in described)


def is_another_thing(described: Sequence[Unit], *sides: Units) -> bool:
    """Whether the sides describe models of different kinds, whose keys do not mix."""
    def shape(side: Units) -> Set[Tuple[str, Any]]:
        said = [unit for unit in described if side.get(unit) is not None]
        return {("#", unit[2].split(".")[0].replace("#text", "sign").replace("#form", "sign").replace("#mode", "screen")) for unit in said} | {
            ("source", unit[2]) for unit in said if unit[2].startswith("hologram.source.")} | {
            ("effect", side[unit]) for unit in said if unit[2] == "effect.effect"}
    first, *others = map(shape, sides)
    return any(other != first for other in others)


def one_size(units: Iterable[Unit], new: Units, variant: Units) -> List[Unit]:
    """The sides of a prop variant's size among its ``units``, when they are one decision."""
    sides = [unit for unit in units if unit[0] == "prop_variant" and unit[2] in DIMS]
    by_hand = {any(side.get(unit) is not None for unit in sides) for side in (new, variant)}
    return sides if len(by_hand) > 1 else []


class _Comparison:
    def __init__(self, base: Units, new: Units, variant: Units, in_use: AbstractSet[str], parked_props: AbstractSet[str], park: bool):
        self.b, self.n, self.v, self.in_use, self.parked_props, self.park = base, new, variant, in_use, parked_props, park
        self.set: Units = {}
        self.drop: Set[Unit] = set()
        self.base: Dict[Unit, Any] = {}
        self.own: List[Unit] = []
        self.added: List[Object] = []
        self.hidden: List[Object] = []
        self.conflicts: List[Conflict] = []
        self.own_models: Dict[Object, List[Unit]] = {}      # variants described otherwise here -> the units that describe them
        self.gone: List[Object] = []        # the base deleted it, the variant has it
        self.within: Dict[Object, List[Object]] = {}        # one of those -> the outermost additions in it
        self.units: Dict[Object, List[Unit]] = {}
        for unit in {**base, **new, **variant}:
            self.units.setdefault(unit[:2], []).append(unit)
        self.inside: Dict[Object, List[Object]] = {}
        self.outermost: List[Object] = []
        for one in self.units:
            above = parent_of(*one)
            if above in self.units:
                self.inside.setdefault(above, []).append(one)
            else:
                self.outermost.append(one)

    def plan(self) -> Plan:
        for one in self.outermost:
            self._object(one)
        kept = self._with_content()
        while True:
            self._keep_what_is_pointed_to(kept)
            self._delete_the_others(kept)
            if not self._picks(kept):       # what they take back may point to something that was to go
                break
        props, parked = self._props_of_parked(kept), []
        for root, reason in kept.items():
            if self._waits(root, props):
                reason = PARKED         # whatever else keeps it: it cannot go
            if reason:
                self._conflict((*root, PRESENT), reason)
        for root, additions in self.within.items():
            (self.added if root in kept else parked).extend(additions)
        self._forget_dropped_in_orders()
        self._complete()
        self._keep_ages()
        return Plan(self.set, self.drop, self.base, self.own, self.added, self.hidden, self.conflicts,
                    [one for one in self.own_models if self._is_stale(one)], parked)

    def _with_all_in_it(self, one: Object) -> Iterator[Object]:
        yield one
        for child in self.inside.get(one, ()):
            yield from self._with_all_in_it(child)

    def _there(self, one: Object) -> Tuple[bool, bool, bool]:
        unit = (*one, PRESENT)
        return unit in self.b, unit in self.n, unit in self.v

    def _conflict(self, unit: Unit, reason: str) -> None:
        self.conflicts.append(Conflict(*unit, self.b.get(unit), self.n.get(unit), self.v.get(unit), reason))

    # --- objects ---

    def _object(self, one: Object) -> None:
        kind = one[0]
        there = in_base, in_new, in_variant = self._there(one)
        if kind in CACHES:
            self._cache(one, there)
        elif kind == "room_item":
            self._room_item(one, there)
        elif in_base and in_variant and not in_new:
            self.gone.append(one)
        elif in_new and in_variant and not in_base:
            self._both_new(one)
        elif in_base and not in_variant:
            if in_new:
                self.hidden.append(one)
            self._follow(one)
        elif in_variant and not in_base:
            self.added.append(one)      # its files may be known without it: an item of the shared library
            self._fields([unit for unit in self.units[one] if unit in self.b or unit in self.n])
        else:
            if in_new and not in_base:
                self._take(one)
            else:
                self._fields(self.units[one])
            for child in self.inside.get(one, ()):
                self._object(child)

    def _take(self, one: Object) -> None:
        for unit in self.units[one]:
            if unit in self.v:
                self._field(unit)
            elif unit in self.n:
                self.set[unit] = self.base[unit] = self.n[unit]

    def _follow(self, one: Object) -> None:
        """B becomes N for an object and all in it; V stays as it is."""
        for part in self._with_all_in_it(one):
            in_base, in_new, _ = self._there(part)
            for unit in self.units[part]:
                b, n = self.b.get(unit), self.n.get(unit)
                if not same(unit, b, n) if in_base and in_new else b != n:
                    self.base[unit] = n

    def _both_new(self, one: Object) -> None:
        parts = [part for part in self._with_all_in_it(one) if part[0] != "room_item"]
        if all(same(unit, self.n.get(unit), self.v.get(unit)) for part in parts for unit in self.units[part]):
            for part in parts:
                self.base.update({unit: self.n[unit] for unit in self.units[part] if unit in self.n})
                for child in self.inside.get(part, ()):
                    if child[0] == "room_item":
                        self._object(child)
        else:
            self._conflict((*one, PRESENT), FILE_EXISTS if one[0] in _FILE_KINDS else SAME_ID)

    def _cache(self, one: Object, there: Tuple[bool, bool, bool]) -> None:
        in_base, in_new, in_variant = there
        if in_new and not in_base:
            if in_variant:
                self._follow(one)
            else:
                self._take(one)
        elif in_base and not in_new:
            self._follow(one)

    def _room_item(self, one: Object, there: Tuple[bool, bool, bool]) -> None:
        in_base, in_new, in_variant = there
        if in_new and in_variant:
            if in_base:
                self._fields(self.units[one])
        elif in_new:
            if not in_base:
                self._take(one)
        elif in_base:
            if in_variant and self._deviates(one):
                self._conflict((*one, PRESENT), DELETED)
                return
            if in_variant and not self._moved(one):
                self.drop.update(unit for unit in self.units[one] if unit in self.v)
            self._follow(one)

    def _moved(self, one: Object) -> bool:
        """Whether players took from an entry of a room, or laid something to it."""
        def number(units: Units) -> int:
            return int(units.get((*one, "quantity")) or 1)

        laid = self.b.get((*one, "anchors"))
        return number(self.b) != number(self.v) or bool(laid) and laid != self.v.get((*one, "anchors"))

    def _deviates(self, one: Object) -> bool:
        return any(not same(unit, self.v.get(unit), self.b.get(unit)) for unit in self.units[one])

    # --- fields ---

    def _fields(self, units: List[Unit]) -> None:
        described = [unit for unit in units if describes_model(unit)]
        own_model = keeps_model(described, self.b, self.n, self.v)
        together = described if is_another_thing(described, self.b, self.n, self.v) else []
        files = (*units[0][:2], FILES) if units else ("", "", FILES)
        shown = [unit for unit in (_prop_of(units[0]), (*units[0][:2], "variant")) if unit in units] if units else []
        size = one_size(units, self.n, self.v)
        swapped = len(shown) == 2 and not all(same(shown[0], self.v.get(shown[0]), side.get(shown[0])) for side in (self.b, self.n))
        for unit in units:
            if not (own_model and unit[2] == FILES or swapped and unit in shown or unit in together or unit in size):
                self._field(unit)
        for group in filter(None, (together, size)):
            self._decide(group)
        if not own_model and any(conflict[:3] == files for conflict in self.conflicts):       # its own model stays, the description may not
            self.own_models[files[:2]] = described
        if swapped:         # a variant belongs to its prop
            self._decide(shown)
        if own_model:
            self.own_models[units[0][:2]] = described
            if not same(files, self.v.get(files), self.b.get(files)):
                if same(files, self.n.get(files), self.b.get(files)):
                    self.own.append(files)
                else:
                    self.base[files] = self.n.get(files)

    def _order(self, unit: Unit) -> None:
        """An order is compared on the ids all three have. New ones make a difference too: it says where they go."""
        b, n, v = self.b.get(unit) or [], self.n.get(unit) or [], self.v.get(unit) or []
        known = {*b} & {*n} & {*v}
        old, now, here = ([one for one in ids if one in known] for ids in (b, n, v))
        named = not {*n} <= {*b}
        if (here in (old, now) or now == old) and (now != old or {*n} != {*b}):       # an entry that is gone may come again, at another place
            self.base[unit] = self.n.get(unit)
        if here in (old, now):
            wanted_order = self._with_own_entries(unit, n)
            if wanted_order != v and (named or now != here):
                self.set[unit] = wanted_order
        elif now == old:
            self.own.append(unit)
        else:
            self._conflict(unit, BOTH_CHANGED)

    def _with_own_entries(self, order: Unit, new: List[str]) -> List[str]:
        """The base's order with the entries only V has, each behind the one it is behind in V, or first."""
        listed = self.v.get(order)
        if listed is None:      # a single entry has no order
            child = _listed_kind(order)
            listed = [parts_of(*one)[-1] for one in self.inside.get(order[:2], ()) if one[0] == child and self._there(one)[2]]
        out = list(new)
        for position, name in enumerate(listed):
            if name not in out:
                out.insert(out.index(listed[position - 1]) + 1 if position else 0, name)
        return out

    def _forget_dropped_in_orders(self) -> None:
        for order in [unit for unit in self.set if unit[2].endswith(ORDER)]:
            child = _listed_kind(order)
            dropped = {parts_of(*one)[-1] for one in self.inside.get(order[:2], ()) if one[0] == child and (*one, PRESENT) in self.drop}
            if dropped:
                self.set[order] = [name for name in self.set[order] if name not in dropped]

    def _complete(self) -> None:
        """Whoever loses a size or a light set by hand has the one that was built."""
        for one in {unit[:2] for unit in (*self.set, *self.drop) if unit[0] == "prop_variant"}:
            if (*one, PRESENT) not in self.v or (*one, PRESENT) in self.drop:
                continue
            here = {unit: self.v[unit] for unit in self.units[one] if unit in self.v}
            after = {**{unit: value for unit, value in here.items() if unit not in self.drop}, **{unit: self.set[unit] for unit in self.units[one] if unit in self.set}}
            if any(has_whole(here, one, what) and not has_whole(after, one, what) for what in BY_HAND):
                files = (*one, FILES)
                keeps = same(files, after.get(files), here.get(files))
                whole = completed(after, one, self.n, self.b, described=here if keeps else after)
                if whole != after.get(files):
                    self.set[files] = whole
                    self.drop.discard(files)

    def _keep_ages(self) -> None:
        """The base made it another body, which needs no age of its own. Who stays without a leader here needs the one it has."""
        for unit in [unit for unit in self.drop if unit[0] == "character" and unit[2] == "age"]:
            links = (*unit[:2], "#links")
            here = self.set.get(links, None if links in self.drop else self.v.get(links)) or {}
            if (*unit[:2], PRESENT) not in self.drop and not here.get("linked_to"):
                self.drop.discard(unit)

    def _field(self, unit: Unit) -> None:
        if unit[2].endswith(ORDER):
            self._order(unit)
        elif unit[2] in OF_THE_BASE.get(unit[0], ()):
            self._of_the_base(unit)
        else:
            self._decide([unit])

    def _of_the_base(self, unit: Unit) -> None:
        """V becomes N, whatever V says. Where the base never said anything there is nothing to follow: a body has the age of its leader."""
        b, n = self.b.get(unit), self.n.get(unit)
        if n is None and b is None:
            return
        if not same(unit, self.v.get(unit), n):
            if n is None:
                self.drop.add(unit)
            else:
                self.set[unit] = n
        if not same(unit, b, n):
            self.base[unit] = n

    def _decide(self, units: List[Unit]) -> None:
        """The table of the module docstring, for units that only go together."""
        def alike(one: Units, two: Units) -> bool:
            return all(same(unit, one.get(unit), two.get(unit)) for unit in units)

        def differ(one: Units, two: Units) -> List[Unit]:
            return [unit for unit in units if not same(unit, one.get(unit), two.get(unit))]

        if alike(self.v, self.b):
            for unit in differ(self.n, self.b):
                if unit in self.n:
                    self.set[unit] = self.n[unit]
                else:
                    self.drop |= {unit} & self.v.keys()
                self.base[unit] = self.n.get(unit)
        elif alike(self.n, self.b):
            self.own += differ(self.v, self.b)
        elif alike(self.v, self.n):
            self.base.update({unit: self.n.get(unit) for unit in differ(self.n, self.b)})
        else:
            unit = differ(self.v, self.n)[0]
            is_file = unit[2] in (FILES, IMAGE) or unit[2].startswith(LOOSE_FILE)
            self._conflict(unit, FILE_EXISTS if is_file and self.b.get(unit) is None else BOTH_CHANGED)

    def _is_stale(self, one: Object) -> bool:
        """Whether a variant described otherwise here shows a model that was not made for that. Asked when it is certain what is taken."""
        files = (*one, FILES)
        b, n, v = self.b.get(files), self.n.get(files), self.v.get(files)
        if same(files, v, b):
            return not (v is None and n is None)
        return any(unit in self.set or unit in self.drop for unit in self.own_models[one])

    # --- what the base deleted ---

    def _with_content(self) -> Dict[Object, str]:
        """What stays for its own sake, and why."""
        kept: Dict[Object, str] = {}
        for root in self.gone:
            if self._holds_content(root):
                kept[root] = DELETED
            elif root[0] == "item" and root[1] in self.in_use:
                kept[root] = IN_USE
        return kept

    def _props_of_parked(self, kept: Mapping[Object, str]) -> Set[str]:
        """Of what is parked already, and of what this plan parks."""
        return {*self.parked_props, *(str(self.v[(*one, "prop_id")]) for root, additions in self.within.items() if root not in kept
                                      for one in additions if (*one, "prop_id") in self.v)}

    @staticmethod
    def _waits(root: Object, props: AbstractSet[str]) -> bool:
        """Whether something parked needs it. What is parked shows one variant of its prop, and nobody says here which; so all of them stay."""
        return root[0] in ("prop", "prop_variant") and parts_of(*root)[0] in props

    def _delete_the_others(self, kept: Mapping[Object, str]) -> None:
        for root in self.gone:
            if root not in kept:
                for part in self._with_all_in_it(root):
                    self.drop.update(unit for unit in self.units[part] if unit in self.v and unit not in self.n)
                self._follow(root)
                continue
            for part in self._with_all_in_it(root):         # an earlier round may have let it go
                self.drop.difference_update(self.units[part])
                for unit in self.units[part]:
                    self.base.pop(unit, None)

    def _holds_content(self, root: Object) -> bool:
        """Whether there is an addition or a deviation in it that keeps it. Notes the additions, which are parked when it goes."""
        found = False
        self.within[root] = []
        for part in self._with_all_in_it(root):
            in_base, _, in_variant = self._there(part)
            if not in_variant or part[0] in CACHES or part[0] == "room_item" and not in_base:
                continue
            if not in_base:
                found = found or not self.park or part[0] not in PARKABLE
                if self._there(parent_of(*part))[0]:
                    self.within[root].append(part)
            elif self._deviates(part):
                found = True
        return found

    def _keep_what_is_pointed_to(self, kept: Dict[Object, str]) -> None:
        """Whoever stays keeps what it points to, unless the base points there too: then it is the base that left it hanging."""
        if len(kept) == len(self.gone):
            return
        root_of = {part: root for root in self.gone for part in self._with_all_in_it(root)}
        going = {unit: self.v[unit] for part in root_of for unit in self.units[part] if unit in self.v}
        after = references({**{u: v for u, v in self.v.items() if u not in self.drop}, **going, **self.set})
        said = references({**self.n, **going})

        parked = {one for additions in self.within.values() for one in additions}

        def stays(source: Object) -> bool:
            if root_of.get(source) is None or root_of[source] in kept or source in parked:
                return True
            # what players laid down is moved when the room goes
            return source[0] == "room_item" and (not self._there(source)[0] or self._moved(source))

        found = True
        while found:
            found = False
            props = self._props_of_parked(kept)
            for part, root in root_of.items():
                if root not in kept and (self._waits(root, props) or any(
                        root_of.get(source) != root and stays(source)
                        and not (self._there(source)[1] and source in said.get(part, ()))
                        for source in after.get(part, ()))):
                    kept[root] = DELETED
                    found = True

    # --- which prop variant something shows ---

    def _picks(self, kept: Dict[Object, str]) -> bool:
        """Take back what would leave a pick without its variant; whether there was something."""
        if not any(unit[0] in _PICKING or unit[2].endswith(UNNAMED) for unit in (*self.set, *self.drop)):
            return False
        target = {unit: value for unit, value in {**self.v, **self.set}.items() if unit not in self.drop
                  and (unit[0] in _PICKING or unit[2].endswith(UNNAMED))}
        changed = False
        done: Set[Unit] = set()     # taken back in this round: what else it showed is not what V shows
        for unit, said in join(target).lost_picks:
            if unit in done:
                continue
            brought = ({unit, _prop_of(unit)} if unit[2] == "variant" else {unit}) & self.set.keys()
            if (*unit[:2], PRESENT) in self.set:       # a new object comes without the pick
                self.base.pop(unit, None)
                self._refuse(unit, BOTH_CHANGED)
            elif brought:
                for one in brought:
                    del self.set[one]
                    self.base.pop(one, None)
                self._refuse(unit, BOTH_CHANGED)
                done.add(unit)
                changed = True
            elif self._hold_back(set(_props_shown(target, unit, said)), kept):
                self._refuse(unit, IN_USE)
                changed = True
        return changed

    def _refuse(self, pick: Unit, reason: str) -> None:
        """One conflict for a unit, however many of its picks are lost and in however many rounds."""
        if not any(conflict[:3] == pick for conflict in self.conflicts):
            self._conflict(pick, reason)

    def _hold_back(self, props: Set[str], kept: Dict[Object, str]) -> bool:
        """Take back every change of these props; False when there is none. The pick is the conflict, not what it keeps."""
        def waits(one: Tuple[str, ...]) -> bool:
            return one[0] in ("prop", "prop_variant") and parts_of(*one[:2])[0] in props

        if not any(map(waits, (*self.set, *self.drop))):
            return False
        self.set = {unit: value for unit, value in self.set.items() if not waits(unit)}
        self.base = {unit: value for unit, value in self.base.items() if not waits(unit)}
        self.drop = {unit for unit in self.drop if not waits(unit)}
        for root in filter(waits, self.gone):
            kept.setdefault(root, "")
        return True


def _listed_kind(order: Unit) -> str:
    """The kind of the entries an order is about."""
    return ID_LISTS[order[0]][order[2].removesuffix(ORDER)][0]


def _prop_of(unit: Unit) -> Unit:
    """The unit that says which prop an object shows."""
    return (*unit[:2], "prop_id")


def _props_shown(units: Units, unit: Unit, variant: str) -> Iterator[str]:
    """The props of which a unit shows this variant."""
    kind, ident, field = unit
    if field == "variant":
        yield str(units.get(_prop_of(unit)))
    for prop, entry in showing(kind, field, units[unit]):
        if str(entry.get("variant")) == variant:
            yield str(prop)
