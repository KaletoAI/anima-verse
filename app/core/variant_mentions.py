"""Texts of this variant that name a character of the base who is not active here: waiting, refused, excluded, retired or deleted here.

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md, stage 4. A sync brings the texts of the base whoever is released, and what an admin wrote
here may name anybody. Nothing is rewritten: the page says which text names whom, and an admin changes it, releases the character or leaves it.

* Searched is all that is built here, taken over or own, and what is written about the characters that are active here: profile and authored soul
  texts, of this world's own ones too. Never chats, memories, places and what else play moves, and no temporary NPC.
* A name counts as a whole word and in full, whatever its capital letters and however its accents are stored (build_names.folded). Names in a structured
  field (the NPC of a slot, a condition, a filter, a rate) are found the same way: they are texts too. Ids and file names are none.
* One row per object. An admin leaves a row as it is for each value and each name in it (table ``variant_dismissed``): it comes back when that text
  changes, or when it names somebody else who is not here.

:func:`mentions` is pure. The others read the world, some milliseconds for a small one, so only a comparison asks for them.
"""
import hashlib
import json
import re
import unicodedata
from bisect import bisect_right
from itertools import accumulate
from pathlib import Path
from typing import AbstractSet, Any, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Set, Tuple

from app.core import build_characters, variant_release, world_partition as partition
from app.core.build_names import folded, name_places
from app.core.build_state import as_object
from app.core.character_name import name_key
from app.core.db import get_connection, transaction
from app.core.paths import get_storage_dir
from app.core.soul_sections import SECTION_FILE_MAP
from app.core.variant_decide import DecisionOutdated
from app.core.variant_hints import MENTIONED
from app.core.variant_names import called, named
from app.core.variant_units import FILES, IMAGE, LOOSE_FILE, ORDER, PRESENT, Object, Units, split_character

KIND = "character"
#: Kinds that are files and nothing an admin writes.
_NO_TEXTS = ("gallery_image", "place_model", "ui_file", "file", "door_model")
_FILE_FIELDS = (FILES, IMAGE, LOOSE_FILE, "#selected.", "#gallery.")
_ID = re.compile(r"(?:^|_)(?:id|ids|uid)$")
#: Whose garment it is: it does not speak of them, and goes nowhere without them.
_OWNER = ("item", "meta.owner")
_FILE_NAME = re.compile(r"\S+\.\w{2,5}")
#: How much of a text is shown around a name, how many such pieces of one text, and how many texts of one value.
_AROUND, _PIECES, _TEXTS = 70, 3, 5


class Mention(NamedTuple):
    """One value of an object. ``marks``: for each of the ``names`` a short name for the texts of the value that name it; ``texts``: all of these."""
    kind: str
    object_id: str
    field: str
    names: Tuple[str, ...]
    marks: Tuple[str, ...]
    texts: Tuple[str, ...]

    @property
    def about(self) -> Object:
        return self.kind, self.object_id

    @property
    def mark(self) -> str:
        return _short([self.field, *zip(self.names, self.marks)])


def _short(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode("utf-8", "replace")).hexdigest()[:16]


# --- searching ---------------------------------------------------------------------------------------------------------

def _texts(value: Any, called: Mapping[str, str], name: str = "") -> Iterator[str]:
    """Every text in a value, but ids and names of files. What is a searched name (``called``: folded) is none of a file, whatever it looks like."""
    if isinstance(value, dict):
        for key, inner in value.items():
            if key != FILES:
                yield from _texts(inner, called, str(key))
    elif isinstance(value, list):
        for inner in value:
            yield from _texts(inner, called, name)
    elif isinstance(value, str) and value and not _ID.search(name) and (not _FILE_NAME.fullmatch(value) or folded(value) in called):
        yield value


def mentions(units: Units, names: Iterable[str], here: Iterable[str] = ()) -> List[Mention]:
    """Where a text in ``units`` has one of these names, by object and field. ``here``: names that are not meant although one of the others is in them."""
    called_so = {folded(name.strip()): name for name in names}
    places = name_places(here, called_so)
    out = []
    for unit, value in units.items():
        kind, ident, field = unit
        if kind in _NO_TEXTS or (kind, field) == _OWNER or field.startswith(_FILE_FIELDS) or field.endswith(ORDER):
            continue
        found: Dict[str, List[str]] = {}
        texts = []
        for text in _texts(value, called_so, field.rpartition(".")[2]):
            who = {name for name, _, _ in places(text)}
            for name in who:
                found.setdefault(called_so[name], []).append(text)
            if who:
                texts.append(text)
        if found:
            whom = tuple(sorted(found))
            out.append(Mention(kind, ident, field, whom, tuple(_short(found[name]) for name in whom), tuple(texts)))
    return sorted(out, key=lambda one: one[:3])


# --- this world --------------------------------------------------------------------------------------------------------

def _people() -> Tuple[Dict[str, str], Set[str]]:
    """Who is active in this world, by name_key(); and whose texts are searched beside the units: active ones that did not come from the base."""
    from app.models.character import RETIRED_STATUS, _is_real_character, is_temporary_npc
    active, own, from_base = {}, set(), variant_release.arrived()
    for name, status, template, document in get_connection().execute("SELECT name, COALESCE(status, ''), template, profile_json FROM characters").fetchall():
        if status == RETIRED_STATUS or not _is_real_character(name):
            continue
        active[name_key(name)] = name
        profile = as_object(document)
        if profile is not None and name not in from_base and not is_temporary_npc(name, profile={"template": profile.get("template", (template or "").strip())}):
            own.add(name)
    return active, own


def _written_about(root: Path, names: Iterable[str]) -> Units:
    """The profile and the authored soul texts of these characters, as units."""
    from app.models.character_template import get_template
    units: Units = {}
    for name, person in build_characters.read(get_connection(), names).items():
        soul = {}
        for section, below in SECTION_FILE_MAP.items():
            if partition.CHARACTER_SOUL[section] == partition.FOLLOW:
                try:
                    soul[section] = (root / build_characters.folder_of(root, name) / below).read_bytes().decode("utf-8", "replace")
                except OSError:     # it has none
                    continue
        units.update(split_character(name, build_characters.sorted_out(person, get_template(person.template) or {})[0], soul, {}))
    return units


def _look(units: Units, of_base: AbstractSet[str]) -> Tuple[List[Mention], Units, List[str]]:
    """What nobody has left as it is, all that was searched, and who is active. ``of_base``: whom the base names."""
    active, own = _people()
    absent = [name for name in {*of_base, *variant_release.arrived()} if name_key(name) not in active]
    awake = {unit: value for unit, value in units.items() if unit[0] != KIND or name_key(unit[1]) in active}
    searched = {**awake, **(_written_about(get_storage_dir(), own) if absent and own else {})}
    left = {tuple(row[:3]): row[3] for row in get_connection().execute("SELECT kind, object_id, other, mark FROM variant_dismissed WHERE what=?", (MENTIONED,)).fetchall()}
    out = []
    for one in mentions(searched, absent, active.values()):
        open_ones = [(name, mark) for name, mark in zip(one.names, one.marks) if left.get((*one.about, _other(name, one.field))) != mark]
        if open_ones:
            out.append(one._replace(names=tuple(name for name, _ in open_ones), marks=tuple(mark for _, mark in open_ones)))
    return out, searched, list(active.values())


def _other(name: str, field: str) -> str:
    """The column ``other`` of a dismissed one. No name has a slash."""
    return f"{name}/{field}"


def _by_object(found: Iterable[Mention]) -> Dict[Object, List[Mention]]:
    out: Dict[Object, List[Mention]] = {}
    for one in found:
        out.setdefault(one.about, []).append(one)
    return out


def _mark(values: Iterable[Mention]) -> str:
    return _short([one.mark for one in values])


def rows(units: Units, of_base: AbstractSet[str], *states: Units) -> List[Dict[str, Any]]:
    """For the page, by the characters they name: an entry of variant_names.named with ``{names, texts: [{field, pieces, more}], mark}``. A piece is a list of
    ``[text, whether it is a name]``. ``states``: where the objects have their names from, beside ``units``."""
    found, searched, here = _look(units, of_base)
    out = []
    for values in _by_object(found).values():
        whom = sorted({name for one in values for name in one.names})
        out.append({**named([one[:3] for one in values], searched, *states)[0], "what": MENTIONED, "names": whom, "mark": _mark(values),
                    "texts": [{"field": one.field, "pieces": [_excerpt(text, one.names, here) for text in one.texts[:_TEXTS]], "more": max(0, len(one.texts) - _TEXTS)}
                              for one in values]})
    return sorted(out, key=lambda row: (list(map(name_key, row["names"])), row["kind"], row["id"]))


def dismiss(units: Units, of_base: AbstractSet[str], kind: str, object_id: str, mark: str) -> None:
    """The admin leaves these texts of an object as they are. DecisionOutdated when they are others by now."""
    found, searched, _ = _look(units, of_base)
    values = _by_object(found).get((kind, object_id), [])
    if not values or _mark(values) != mark:
        name = called(named([(kind, object_id, PRESENT)], searched)[0])
        raise DecisionOutdated("{name} is not as it was when you decided about it. Look at the preview again and decide anew.", name=name)
    there = {unit[:2] for unit in searched}
    with transaction() as conn:
        conn.executemany("INSERT INTO variant_dismissed (kind, object_id, what, other, mark) VALUES (?, ?, ?, ?, ?) "
                         "ON CONFLICT(kind, object_id, what, other) DO UPDATE SET mark=excluded.mark",
                         [(kind, object_id, MENTIONED, _other(name, one.field), said) for one in values for name, said in zip(one.names, one.marks)])
        gone = [row for row in conn.execute("SELECT DISTINCT kind, object_id FROM variant_dismissed WHERE what=?", (MENTIONED,)).fetchall() if tuple(row) not in there]
        conn.executemany("DELETE FROM variant_dismissed WHERE kind=? AND object_id=? AND what=?", [(*row, MENTIONED) for row in gone])


# --- showing it --------------------------------------------------------------------------------------------------------

def _excerpt(text: str, names: Iterable[str], here: Iterable[str] = ()) -> List[List[Any]]:
    """The text around the names in it, cut into pieces."""
    text = unicodedata.normalize("NFC", text)
    ends = list(accumulate(len(letter.casefold()) for letter in text))      # a letter may be two when it is folded
    spots = [(bisect_right(ends, begin), bisect_right(ends, end - 1) + 1) for _, begin, end in name_places(here, names)(text)]
    windows: List[List[int]] = []
    for begin, end in spots:
        begin, end = max(0, begin - _AROUND), min(len(text), end + _AROUND)
        if windows and begin <= windows[-1][1]:
            windows[-1][1] = end
        else:
            windows.append([begin, end])
    out: List[List[Any]] = []
    for begin, end in windows[:_PIECES]:
        at, before = begin, "…" if begin else ""
        for first, last in spots:
            if begin <= first and last <= end:
                out += [[before + text[at:first], False], [text[first:last], True]]
                at, before = last, ""
        out.append([text[at:end] + ("…" if end < len(text) else ""), False])
    return [piece for piece in out if piece[0]]
