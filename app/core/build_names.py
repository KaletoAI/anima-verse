"""Characters that build records name in a structured field, and what a build export does with them.

A build state may name a character that is allowed to leave the world (accepted) and must not name one that is not: a
refused one, or a temporary NPC. :func:`release_names` applies that to every build table:

* a rule or quest that names one who stays behind is left out; one that names accepted characters waits for them
* a prompt filter whose condition names one who stays behind is left out
* a stat rate or a condition of a place (visible, accessible) that does so is taken off its record; for places the number
  is reported, without a name, because the place may have lost its lock
* a single reference (the NPC of a slot; owner, tracked character and revealed secret of an item) is emptied

An argument of a condition, a compared value, and the whole of a condition the strict parser rejects, name whoever stays
behind when that name is a whole word of it, also between quotes or beside a note. A name in a plain text is not looked for.
A name that belongs to no character of this world, a deleted one say, means nobody and stays.
"""
import json
import re
import unicodedata
from typing import Any, Callable, Dict, Iterable, Iterator, List, Set, Tuple

Row = Dict[str, Any]
#: Finds in a text the names that must not leave (:func:`name_finder`).
Finder = Callable[[str], List[str]]
#: The same with where they are: (name, begin, end) in the :func:`folded` text.
Places = Callable[[str], List[Tuple[str, int, int]]]

_CHARACTER_ATOMS = ("present", "relationship", "romantic")
#: ``<profile field> = <value>`` of a condition: the value may be a name.
_FIELD_VALUE = re.compile(r"[a-z_][a-z0-9_]*\s*!?=\s*(.+?)\s*(?=\s(?:AND|OR)\s|$)", re.IGNORECASE)


class Refusal(RuntimeError):
    """Why there is no export: an English text for the log, and its template with the values, so that a page can translate it."""

    def __init__(self, template: str, **params: Any):
        super().__init__(template.format(**params))
        self.template, self.params = template, params


class RecordUnreadable(Refusal):
    """A record of the world is damaged: what it holds, and whom it names, cannot be told."""


def folded(text: str) -> str:
    """How names are compared, and texts searched for them: neither capital letters nor the way an accent is stored count."""
    return unicodedata.normalize("NFC", text).casefold()


def name_places(accepted: Iterable[str], barred: Iterable[str], letter: str = r"\w") -> Places:
    """What finds the ``barred`` names in a text as whole words, :func:`folded`, and where. An accepted name that contains one is not taken
    for it: "Mia Stone" is not "Mia". ``letter`` is what a word goes on with."""
    stay = {folded(n.strip()) for n in barred} - {""}
    known = sorted(stay | {folded(n.strip()) for n in accepted} - {""}, key=len, reverse=True)
    if not stay:
        return lambda text: []
    pattern = re.compile(rf"(?<!{letter})(?:{'|'.join(map(re.escape, known))})(?!{letter})")
    return lambda text: [(found.group(), *found.span()) for found in pattern.finditer(folded(text)) if found.group() in stay]


def name_finder(accepted: Iterable[str], barred: Iterable[str], letter: str = r"\w") -> Finder:
    """:func:`name_places` without the places."""
    places = name_places(accepted, barred, letter)
    return lambda text: [name for name, _, _ in places(text)]


def details(table: str, row: Row, column: str = "meta") -> Dict[str, Any]:
    """The JSON object in a column of a record; RecordUnreadable when there is something else in it."""
    value = _stored(table, row, column, "{}")
    if not isinstance(value, dict):
        raise _unreadable(table, row, column)
    return value


def _stored(table: str, row: Row, column: str, empty: str) -> Any:
    try:
        return json.loads(row[column] or empty)
    except (TypeError, ValueError) as e:
        raise _unreadable(table, row, column) from e


def _unreadable(table: str, row: Row, column: str) -> RecordUnreadable:
    record = f"{row.get('id') or row.get('key')!r}" + (f" ({row['name']})" if row.get("name") else "")
    if table == "rooms":
        return RecordUnreadable("The build state cannot be exported: {column} of {table} {record} of place {place} is not readable. "
                                "Save this record again or delete it.",
                                column=repr(column), table=table, record=record, place=repr(row["location_id"]))
    return RecordUnreadable("The build state cannot be exported: {column} of {table} {record} is not readable. "
                            "Save this record again or delete it.", column=repr(column), table=table, record=record)


def in_condition(condition: Any, barred: Finder) -> List[str]:
    """What a condition expression gives as a character: the arguments of its character atoms and compared field values, and
    the names in them that stay behind. One the strict parser rejects is searched as a whole, because the runtime may still
    read it."""
    from app.core.activity_engine import condition_references, validate_condition_expression
    text = str(condition or "")
    names = [token for family, token in condition_references(text) if family in _CHARACTER_ATOMS] + _FIELD_VALUE.findall(text)
    for searched in [text] if validate_condition_expression(text) else list(names):
        names += barred(searched)
    return names


def in_rule(rule: Dict[str, Any], barred: Finder) -> List[str]:
    influence = rule.get("influence") if isinstance(rule.get("influence"), dict) else {}
    return [str(v) for v in (rule.get("character"), influence.get("actor"), influence.get("recipient")) if v] \
        + in_condition(rule.get("condition"), barred) + in_condition(rule.get("actor_condition"), barred)


def in_quest(node: Any, barred: Finder) -> Iterator[str]:
    """The pinned characters (``binding.name``) and the condition expressions anywhere in a quest document."""
    if isinstance(node, list):
        for child in node:
            yield from in_quest(child, barred)
    elif isinstance(node, dict):
        if isinstance(node.get("binding"), dict) and node["binding"].get("name"):
            yield str(node["binding"]["name"])
        if isinstance(node.get("expression"), str):
            yield from in_condition(node["expression"], barred)
        for child in node.values():
            yield from in_quest(child, barred)


_QUEST_DOCUMENTS = ("roles", "dependencies", "steps", "start_condition", "prerequisites", "setup_effects", "rewards")


Held = Dict[str, List[str]]


def release_names(tables: Dict[str, List[Row]], accepted: Iterable[str],
                  staying: Iterable[str]) -> Tuple[Held, Held, List[Dict[str, Any]], int]:
    """Apply the rules of this module to the records, in place. Names are compared like in rules.rules_naming, without case.

    Returns ``(held_rules, held_quests, dropped_conditions, dropped_rules)``: id -> the accepted characters an exported rule or
    quest names, ``{location_id, conditions}`` with the number of conditions each place lost (a room has none of its own), and
    how many rules were left out."""
    accepted, staying = list(accepted), list(staying)
    known = {folded(name.strip()): name for name in accepted}
    behind = {folded(name.strip()) for name in staying}
    barred = name_finder(accepted, staying)

    def stays(names: Iterable[Any]) -> bool:
        return any(folded(str(name or "").strip()) in behind for name in names)

    def hold(table: str, names_of: Any) -> Held:
        held: Held = {}
        kept = []
        for row in tables.get(table, []):
            names = list(names_of(row))
            if stays(names):
                continue
            kept.append(row)
            found: Set[str] = {known[folded(n.strip())] for n in names if folded(n.strip()) in known}
            if found:
                held[row["id"]] = sorted(found)
        tables[table] = kept
        return held

    rules = len(tables.get("rules", []))
    held_rules = hold("rules", lambda row: in_rule(details("rules", row), barred))
    dropped_rules = rules - len(tables["rules"])
    held_quests = hold("quest_templates", lambda row: in_quest([
        _stored("quest_templates", row, k, "null") for k in _QUEST_DOCUMENTS], barred))
    hold("prompt_filters", lambda row: in_condition(row["condition"], barred))

    for row in tables.get("stat_overrides", []):
        data = details("stat_overrides", row, "data")
        if isinstance(data.get("rates"), list):
            data["rates"] = [r for r in data["rates"]
                             if not (isinstance(r, dict) and stays(in_condition(r.get("condition"), barred)))]
            row["data"] = json.dumps(data, ensure_ascii=False)

    def without_barred(value: Any) -> Tuple[List[Any], int]:
        """The conditions of a place that may leave, and how many may not; a single one may be stored as a text."""
        every = value if isinstance(value, list) else [value]
        kept = [c for c in every if not stays(in_condition(c, barred))]
        return kept, len(every) - len(kept)

    dropped: List[Dict[str, Any]] = []
    for table in ("locations", "terrain_areas"):
        for row in tables.get(table, []):
            meta = details(table, row)
            for slot in meta.get("npc_slots") or []:
                if isinstance(slot, dict) and stays([slot.get("character")]):
                    slot["character"] = ""
            lost = 0
            for key in ("visible_when", "accessible_when"):     # a place stores them twice: in a column and in its details
                in_meta = in_column = 0
                if meta.get(key):
                    meta[key], in_meta = without_barred(meta[key])
                if row.get(key):
                    kept, in_column = without_barred(_stored(table, row, key, "[]"))
                    row[key] = json.dumps(kept, ensure_ascii=False)
                lost += max(in_meta, in_column)
            if lost:
                dropped.append({"location_id": row["id"], "conditions": lost})
            row["meta"] = json.dumps(meta, ensure_ascii=False)
    for row in tables.get("items", []):
        meta = details("items", row)
        secret = meta.get("reveals_secret")
        emptied = {**{key: "" for key in ("owner", "tracks_character") if stays([meta.get(key)])},
                   **({"reveals_secret": None} if isinstance(secret, dict) and stays([secret.get("owner")]) else {})}
        if emptied:
            row["meta"] = json.dumps({**meta, **emptied}, ensure_ascii=False)
    return held_rules, held_quests, dropped, dropped_rules
