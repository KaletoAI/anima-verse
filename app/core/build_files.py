"""The JSON files of a build export, without whom and what stays behind.

A file goes into an export as it is, except for a JSON file that says something about

* a character that stays behind (refused, or a temporary NPC): every address below its media folder
  (``/characters/<name>/…``) is taken out, and an object or list that is empty without it. The writers of build files store
  such an address in one place, the picture slots of a prop's variants (``props.set_variant_slot_values``). The name of a
  variant repeats the file names of its pictures and is derived anew when it speaks of one that went. No other file shows
  the picture: a picture variant copies the mesh of its frame, and the picture is hung in when the scene is composed.
* a room made in play: its pictures in the gallery's metadata and prompts, its models among the chosen ones.

Prose (descriptions, prompts) is not searched. The bytes are read afresh every time; core.build_state hashes them.
"""
import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, List, Mapping, Set, Tuple
from urllib.parse import unquote

from app.core.build_names import RecordUnreadable

_ADDRESS = re.compile(r"(?:\S*/)?characters/([^/?#]+)/", re.IGNORECASE)
_GONE = object()


@dataclass(frozen=True)
class RoomsMade:
    """What play made of a place: the ids of the rooms and the file names of their gallery pictures."""
    rooms: FrozenSet[str]
    images: FrozenSet[str]

    def owns(self, name: str) -> bool:
        """Whether a file below the place's folders, or a chosen model, is about one of these rooms."""
        return name in self.images or any(re.match(rf"room_{re.escape(room)}(?![^_.])", name) for room in self.rooms)


def character_in(text: Any) -> str:
    """The character whose folder an address leads into, "" for any other text."""
    found = _ADDRESS.match(unquote(text)) if isinstance(text, str) else None
    return found.group(1).strip() if found else ""


def pictures_in(data: bytes) -> Set[Tuple[str, str]]:
    """``(character, file name)`` of every gallery picture a JSON file of an export points to."""
    found: Set[Tuple[str, str]] = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            value = list(value.values())
        if isinstance(value, list):
            for v in value:
                visit(v)
        elif isinstance(value, str):
            address = unquote(re.split("[?#]", value)[0])
            match = _ADDRESS.match(address)
            folder, _, name = address[match.end():].partition("/") if match else ("", "", "")
            if folder == "images" and name and "/" not in name:
                found.add((match.group(1).strip(), name))

    visit(json.loads(data))
    return found


def _without(value: Any, stays: Callable[[str], bool], names: Set[str]) -> Any:
    """A copy without the addresses of characters that stay behind; ``names`` collects the others."""
    if isinstance(value, str):
        name = character_in(value)
        if name and stays(name):
            return _GONE
        if name:
            names.add(name)
        return value
    if isinstance(value, dict):
        kept = {k: new for k, v in value.items() if _without(k, stays, names) is not _GONE
                and (new := _without(v, stays, names)) is not _GONE}
    elif isinstance(value, list):
        kept = [new for v in value if (new := _without(v, stays, names)) is not _GONE]
    else:
        return value
    return kept if kept or not value else _GONE


def _relabel(before: Dict[str, Any], after: Dict[str, Any], mentions: Callable[[str], Any]) -> None:
    """Name the variants anew whose name repeats the file name of a picture that went, now or before."""
    from app.core.props import VARIANT_LABEL_KEY, VARIANTS_KEY, SLOT_VALUES_KEY, default_variant_label
    pairs = zip(before.get(VARIANTS_KEY) or [], after.get(VARIANTS_KEY) or [])
    for old, new in pairs if isinstance(before.get(VARIANTS_KEY), list) else ():
        if not isinstance(old, dict) or not isinstance(new, dict) or not new.get(VARIANT_LABEL_KEY):
            continue
        label = str(new[VARIANT_LABEL_KEY])
        slots, left = (v.get(SLOT_VALUES_KEY) if isinstance(v.get(SLOT_VALUES_KEY), dict) else {} for v in (old, new))
        went = {default_variant_label({area: slots[area]}) for area in slots if area not in left and isinstance(slots[area], dict)}
        if mentions(label) or went & set(label.split(", ")):
            new[VARIANT_LABEL_KEY] = default_variant_label({a: v for a, v in left.items() if isinstance(v, dict)})
            if not new[VARIANT_LABEL_KEY]:
                del new[VARIANT_LABEL_KEY]


def _without_rooms(document: Any, name: str, made: RoomsMade) -> Any:
    kept = lambda section: {k: v for k, v in section.items() if not made.owns(k)}  # noqa: E731
    if not isinstance(document, dict):
        return document
    if name == "gallery_meta.json":
        return {k: kept(v) if isinstance(v, dict) else v for k, v in document.items()}
    return kept(document) if name in ("prompts.json", "selection.json") else document


def cleaned(path: str, data: bytes, stays: Callable[[str], bool], mentions: Callable[[str], List[str]],
            made: Mapping[str, RoomsMade]) -> Tuple[bytes, Set[str]]:
    """The bytes of an exported JSON file as they may leave, and whose media it still points to.

    ``stays`` says whether a character stays behind, ``mentions`` finds such names in a text, ``made`` is what play made of
    a place, by its id. The very same bytes come back when there is nothing to take out. RecordUnreadable for a file that
    would have to be cleaned and cannot be read."""
    from app.core.props import SIDECAR_NAME
    folder, record, name = path.split("/")[0], "".join(path.split("/")[1:2]), path.split("/")[-1]
    rooms = made.get(record) if folder != "props" else None
    sidecar = folder == "props" and name == SIDECAR_NAME
    addresses = b"characters/" in data.lower() or b"characters%2f" in data.lower()
    if not (addresses or rooms or sidecar):
        return data, set()
    try:
        document = json.loads(data)
    except ValueError as e:
        if addresses or rooms or mentions(data.decode("utf-8", "replace")):
            raise RecordUnreadable("The build state cannot be exported: the file {path} is not readable. "
                                   "Repair it or delete it.", path=path) from e
        return data, set()
    names: Set[str] = set()
    left = _without(document, stays, names)
    if left is _GONE:
        left = type(document)()
    if sidecar and isinstance(left, dict):
        _relabel(document, left, mentions)
    if rooms:
        left = _without_rooms(left, name, rooms)
    if left == document:
        return data, names
    return json.dumps(left, indent=2, ensure_ascii=False).encode("utf-8"), names
