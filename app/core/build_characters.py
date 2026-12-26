"""The characters of a build export: what an accepted adult takes along.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 3; the format: docs/world-variants.md. Which value and
which folder leaves at all, and whether it follows the base or arrives once, is decided in core.world_partition; here it is
read and put together. core.build_state calls this with accepted characters only: of nobody else is a row read here, or a
folder looked at.

* values come from the raw rows, never from get_character_profile, which mixes in play state, the soul and the leader's age.
* of the gallery only the pictures the profile names, and those a prop of the build shows. Pictures travel without the
  record beside them, which tells who else is in them. The records of T-poses, models and garments are needed to recognise
  the file; they leave without the names of other characters.
* items that are not in the export (made in play) are taken out of what a character carries, wears and has in outfits.
"""
import hashlib
import json
import os
import re
import sqlite3
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import AbstractSet, Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Set, Tuple

from app.core import world_partition as partition
from app.core.build_files import character_in
from app.core.build_state import (TEMPORARY, HashCache, Look, Moved, as_object, look_of, read_small_file, without_secrets,
                                  without_side)
from app.core.log import get_logger
from app.core.soul_sections import SECTION_FILE_MAP
from app.core.variant_paths import is_name

logger = get_logger("build_characters")

#: Folders of unfinished, refused or undone steps, below the folder they belong to. Running steps start with a dot.
#: ``unrigged/pending``: a refreshed base body that waits for its rig (model3d.PENDING_DIR).
_WORK_FOLDERS = {"model_refs": ("drafts",), "model3d": ("rollback", "unrigged/pending"), "garments": ("attempts",)}
#: The pictures a figure is made from: only the one the profile names leaves.
_REFERENCES = "model_refs/references/"
#: The skill settings hold what a skill noted about its last run, and lie beside its caches.
_RUN_STAMP, _SKILL_CACHE = "_timestamp", "_cache.json"
#: The end of a signature that a state added before a picture was keyed by the outfit alone (model_refs.is_state_fork).
_STATE = re.compile(r"-[sp][0-9a-f]{8}(?![0-9a-f])")
#: What a record says in place of the name of another character. Not empty: a garment whose drape came from somebody else is
#: told apart from one with a cut of its own by this field alone (garment_transfer_build.carried_texture_from). The brackets
#: are in no valid name (core.character_name), so it can never be looked up as a character.
SOMEBODY = "(another character)"

#: group (partition.CHARACTER_FILE_GROUPS) -> paths below the character's folder
Chosen = Dict[str, List[str]]

_unreadable: Set[str] = set()
_damaged: Set[Tuple[str, str]] = set()


@dataclass(frozen=True)
class Person:
    """The rows of one accepted character."""
    name: str
    template: str
    profile: Dict[str, Any]
    config: Dict[str, Any]
    state: Dict[str, Any]
    inventory: List[Tuple[str, int, Dict[str, Any]]]
    outfits: List[Dict[str, Any]]
    schedule: Optional[Dict[str, Any]]
    secrets: int

    @property
    def leader(self) -> str:
        return str(self.profile.get("linked_to") or "").strip()


class Folder(NamedTuple):
    """The files of all characters in an export."""
    files: Dict[str, Dict[str, Dict[str, Any]]]     # name -> group -> path below the character's folder -> {size, sha256}
    sources: Dict[str, Dict[str, Any]]              # path below the storage folder -> the same
    rewritten: Dict[str, bytes]                     # path below the storage folder -> the bytes that leave


# --- the rows ----------------------------------------------------------------------------------------------------------

def _loaded(name: str, column: str, text: Any, *kinds: type) -> Any:
    """The JSON value in a column of the starting equipment. One of another kind leaves as an empty one of the first, and that
    is told once: a damaged outfit does not keep a character from leaving."""
    try:
        value = json.loads(text or "null")
    except (TypeError, ValueError):
        value = text
    if isinstance(value, kinds):
        return value
    if value is not None and (name, column) not in _damaged:
        _damaged.add((name, column))
        logger.warning("Build export: %s of %r is not readable and leaves empty", column, name)
    return kinds[0]()


def read(conn: sqlite3.Connection, names: Iterable[str]) -> Dict[str, Person]:
    """The rows of these characters, as ``conn`` sees them."""
    out: Dict[str, Person] = {}
    secrets = dict(tuple(row) for row in conn.execute("SELECT character_name, COUNT(*) FROM secrets GROUP BY character_name"))
    for name in sorted(names):
        rows = lambda sql: [tuple(row) for row in conn.execute(sql, (name,)).fetchall()]  # noqa: B023,E731
        template, profile, config = rows("SELECT template, profile_json, config_json FROM characters WHERE name=?")[0]
        profile = as_object(profile) or {}
        state = rows("SELECT meta FROM character_state WHERE character_name=?")
        schedule = rows("SELECT enabled, slots, meta FROM daily_schedules WHERE character_name=?")
        mind = str(profile.get("linked_to") or "").strip() or name
        out[name] = Person(
            name, str(profile.get("template", (template or "").strip()) or ""), profile, as_object(config) or {},
            (as_object(state[0][0]) or {}) if state else {},
            [(item, quantity, _loaded(name, "inventory_items.meta", meta, dict)) for item, quantity, meta in rows(
                "SELECT item_id, quantity, meta FROM inventory_items WHERE character_name=? ORDER BY item_id")],
            [{"id": i, "name": label, "pieces": _ids(name, pieces), "image": image or "",
              "meta": _loaded(name, "outfits_sets.meta", meta, dict)}
             for i, label, pieces, image, meta in rows(
                 "SELECT id, name, pieces, image, meta FROM outfits_sets WHERE character_name=? ORDER BY id")],
            {"enabled": bool(schedule[0][0]), "slots": _loaded(name, "daily_schedules.slots", schedule[0][1], list),
             "meta": _loaded(name, "daily_schedules.meta", schedule[0][2], dict)}
            if schedule else None,
            secrets.get(mind, 0))
    return out


def _ids(name: str, pieces: Any) -> List[str]:
    """The item ids of a saved outfit, a list or (old) a map slot -> id."""
    value = _loaded(name, "outfits_sets.pieces", pieces, list, dict)
    return [v for v in (value.values() if isinstance(value, dict) else value) if isinstance(v, str) and v]


# --- the files ---------------------------------------------------------------------------------------------------------

def folder_of(root: Path, name: str) -> str:
    """The folder of a character, below the storage folder; it need not exist."""
    old = not (root / "characters").exists() and (root / "agents").exists()
    return f"{'agents' if old else 'characters'}/{name}"


def look(root: Path, name: str) -> Dict[str, Look]:
    """Every finished file that could leave: path below the character's folder -> what stat says. Links are not followed."""
    out: Dict[str, Look] = {}

    def visit(entry: os.DirEntry, path: str) -> None:
        if entry.name.startswith(".") or entry.name.endswith(TEMPORARY):
            return
        first, _, below = path.partition("/")
        if not below:
            side = partition.side_of_character_entry(first)
            if side is None:
                without_side("character folder", first)
            if side in (None, partition.LOCAL):
                return
        if entry.is_dir(follow_symlinks=False):
            if below in _WORK_FOLDERS.get(first, ()):
                return
            with os.scandir(entry.path) as children:
                for child in children:
                    visit(child, f"{path}/{child.name}")
        else:
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISREG(info.st_mode):
                out[path] = look_of(info)

    folder = root / folder_of(root, name)
    if not is_name(name) or folder.is_symlink() or not folder.is_dir():
        return out
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                visit(entry, entry.name)
    except FileNotFoundError as e:
        raise Moved(f"a file went away: {e.filename}") from e
    return out


def _of_a_state(path: str) -> bool:
    """A picture or model of a passing state, not of the figure: play makes them, and no figure is built from them."""
    return path.split("/")[0] in ("model_refs", "model3d") and _STATE.search(path.split("/")[-1]) is not None


def choose(person: Person, seen: Iterable[str], shown: AbstractSet[str]) -> Chosen:
    """Which of the files :func:`look` saw leave, in path order. ``shown``: the pictures props of the build show."""
    seen = set(seen)
    reference, head = person.profile.get("full_body_reference"), person.profile.get("body_shape")
    named = [("images", person.profile.get("profile_image"))]
    if isinstance(reference, dict):
        from app.core.reference_images import STORED_ORIGINS
        named.append((_REFERENCES.rstrip("/") if reference.get("origin") in STORED_ORIGINS else "images", reference.get("image")))
    if isinstance(head, dict) and isinstance(head.get("head"), dict):
        named.append(("body_heads", f"{head['head'].get('id')}.npz"))
    outfits = {f"outfits/{o['image']}" for o in person.outfits if is_name(o["image"])}
    skills = {p for p in seen if p.startswith("skills/") and p.count("/") == 1 and p.endswith(".json") and not p.endswith(_SKILL_CACHE)}
    models = {p for p in seen if p.split("/")[0] in partition.CHARACTER_FILE_GROUPS["models"]
              and not p.startswith(_REFERENCES) and not _of_a_state(p)}
    groups = {"look": {f"{folder}/{name}" for folder, name in named if is_name(name)}, "models": models,
              "once": outfits | skills, "shown": {f"images/{name}" for name in shown}}
    return {group: sorted(paths & seen) for group, paths in groups.items()}


def soul_files(person: Person, seen: Iterable[str]) -> Dict[str, str]:
    """Section -> file, for the sections that lie in the character's own folder; a shared one lies in its leader's."""
    from app.core.linked_characters import DEFAULT_SHARED_SOUL
    shared = person.profile.get("shared_soul_sections")
    shared = (shared if isinstance(shared, list) else DEFAULT_SHARED_SOUL) if person.leader else ()
    seen = set(seen)
    return {section: path for section, path in SECTION_FILE_MAP.items() if path in seen and section not in shared}


def compared(person: Person, seen: Mapping[str, Look], shown: AbstractSet[str]) -> Dict[str, Look]:
    """What has to look the same before and after a round: the files that leave, and the soul."""
    paths = {p for found in choose(person, seen, shown).values() for p in found} | set(soul_files(person, seen).values())
    return {path: seen[path] for path in paths}


def _nobody_else(value: Any, others: AbstractSet[str], own: str, key: str = "") -> Any:
    """A copy of a record without the names of ``others`` (casefolded): in the fields about characters, in the address of a
    picture, and in the name of a picture, which starts with whose it is. Prose is not searched."""
    if isinstance(value, dict):
        return {k: _nobody_else(v, others, own, str(k)) for k, v in value.items()}

    def theirs(text: Any) -> bool:
        if not isinstance(text, str):
            return False
        said = text.strip().casefold()
        return ("character" in key and said in others or character_in(text).casefold() in others
                or "." in said and not said.startswith(f"{own.casefold()}_") and any(said.startswith(f"{o}_") for o in others))

    if isinstance(value, list):
        return [_nobody_else(v, others, own, key) for v in value if not theirs(v)]
    return (SOMEBODY if "character" in key else "") if theirs(value) else value


def _record(path: str, data: bytes, own: str, others: AbstractSet[str]) -> Optional[bytes]:
    """The bytes of a JSON file as they leave, the very same ones when nothing goes; None: it stays, nobody can tell what
    it says."""
    text = data.decode("utf-8", "replace").casefold()
    skill = path.startswith("skills/")
    if not skill and not any(o in text or json.dumps(o)[1:-1].casefold() in text for o in others):
        return data
    try:
        document = json.loads(data)
    except ValueError:
        if path not in _unreadable:
            _unreadable.add(path)
            logger.warning("Build export: %s of %r is not readable and is left out", path, own)
        return None
    if skill:
        left = without_secrets(document)
        if isinstance(left, dict):
            left = {k: v for k, v in left.items() if not k.endswith(_RUN_STAMP)}
    else:
        left = _nobody_else(document, others, own)
    return data if left == document else json.dumps(left, indent=2, ensure_ascii=False).encode("utf-8")


def read_files(root: Path, people: Mapping[str, Person], seen: Mapping[str, Mapping[str, Look]], shown: Mapping[str, AbstractSet[str]],
               everybody: Iterable[str], hashes: HashCache) -> Folder:
    """The files that leave, hashed as they leave. ``everybody``: the names of all characters of the world."""
    out, records = Folder({}, {}, {}), hashes.records
    known = {n.strip().casefold() for n in everybody} - {""}
    if records is not None:
        records.begin(known)
    for name, person in people.items():
        folder, others = folder_of(root, name), known - {name.strip().casefold()}
        groups: Dict[str, Dict[str, Any]] = {}
        for group, paths in choose(person, seen[name], shown.get(name, frozenset())).items():
            for path in paths:
                source, how = f"{folder}/{path}", seen[name][path]
                if source not in out.sources:
                    if path.endswith(".json") and records is not None and records.has(source, how):
                        info = records.known[source][1]
                        if info is None:
                            continue
                        out.sources[source] = info
                    elif path.endswith(".json"):
                        data = read_small_file(root, source, how)
                        leaves = _record(path, data, name, others)
                        info = None if leaves is None else {"size": len(leaves), "sha256": hashlib.sha256(leaves).hexdigest()}
                        if records is not None:
                            records.learn(source, how, info)
                        if info is None:
                            continue
                        if leaves != data:
                            out.rewritten[source] = leaves
                        out.sources[source] = info
                    else:
                        out.sources[source] = {"size": how[0], "sha256": hashes.of(source, how)}
                groups.setdefault(group, {})[path] = out.sources[source]
        if groups:
            out.files[name] = groups
    if records is not None:
        records.end()
    return out


# --- the entry ---------------------------------------------------------------------------------------------------------

def sorted_out(person: Person, template: Mapping[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """The profile that follows, the profile and the config that arrive once."""
    follow: Dict[str, Any] = {}
    once: Dict[str, Any] = {}
    flags = person.state.get("state_flag_since")
    for key, value in person.profile.items():
        side = partition.side_of_profile_key(key, template)
        if side is None:
            # a rule may set a flag no package declares; a cleared one stays as a bare False
            if value is not False and key not in (flags if isinstance(flags, dict) else ()):
                without_side("character profile key", key)
        elif side == partition.FOLLOW:
            follow[key] = value
        elif side == partition.ONCE:
            once[key] = value
    config: Dict[str, Any] = {}
    for key, value in without_secrets(person.config).items():
        side = partition.side_of_config_key(key, template)
        if side is None:
            without_side("character config key", key)
        elif side == partition.ONCE:
            config[key] = value
    for key in ("template", "linked_to"):       # these stand beside the profile
        follow.pop(key, None)
    return follow, once, config


def entry(root: Path, person: Person, seen: Mapping[str, Look], leaves: Callable[[str], bool],
          rooms_made: AbstractSet[Tuple[str, str]]) -> Dict[str, Any]:
    """What the manifest says about an accepted character. ``leaves``: whether an item is in the export; ``rooms_made``: the
    rooms play made, as (place, room)."""
    from app.models.character_template import get_template
    follow, once, config = sorted_out(person, get_template(person.template) or {})
    home = {"location": str(config.pop("home_location", "") or ""), "room": str(config.pop("home_room", "") or "")}
    if tuple(home.values()) in rooms_made:
        home["room"] = ""
    soul: Dict[str, Dict[str, str]] = {partition.FOLLOW: {}, partition.ONCE: {}}
    for section, path in soul_files(person, seen).items():
        text = read_small_file(root, f"{folder_of(root, person.name)}/{path}", seen[path])
        soul[partition.CHARACTER_SOUL[section]][section] = text.decode("utf-8", "replace")

    def worn(key: str) -> Dict[str, str]:
        value = person.state.get(key, person.profile.get(key))      # an old profile may still carry it
        return {slot: i for slot, i in value.items() if isinstance(i, str) and leaves(i)} if isinstance(value, dict) else {}

    items = person.state.get("equipped_items", person.profile.get("equipped_items"))
    outfits = []
    for outfit in person.outfits:
        meta = {k: v for k, v in outfit["meta"].items() if k != "hairstyle" or not v or leaves(str(v))}
        image = outfit["image"] if f"outfits/{outfit['image']}" in seen else ""
        outfits.append({**outfit, "pieces": [i for i in outfit["pieces"] if leaves(i)], "image": image, "meta": meta})
    return {
        "name": person.name, "refusal": "", "template": person.template, "linked_to": person.leader, "secrets": person.secrets,
        "profile": follow, "soul": soul[partition.FOLLOW],
        "once": {
            "profile": once, "config": config, "soul": soul[partition.ONCE],
            "worn": {"pieces": worn("equipped_pieces"), "items": [i for i in items if isinstance(i, str) and leaves(i)]
                     if isinstance(items, list) else [], "mesh_pieces": worn("equipped_mesh_pieces")},
            # who gave it is somebody else's name
            "inventory": [{"item_id": i, "quantity": n, "meta": {k: v for k, v in meta.items() if k != "obtained_from"}}
                          for i, n, meta in person.inventory if leaves(i)],
            "outfits": outfits, "schedule": person.schedule, "home": home}}
