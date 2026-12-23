"""Characters that build records name in a structured field, and what a build export does with them.

A build state may name a character that is allowed to leave the world (accepted) and must not name one that is not: a
refused one, or a temporary NPC. :func:`release_names` applies that to every build table:

* a rule or quest that names one who stays behind is left out; one that names accepted characters waits for them
* a prompt filter whose condition names one who stays behind is left out
* a stat rate or an entry condition of a place that does so is taken off its record
* a single reference (the NPC of a slot; owner, tracked character and revealed secret of an item) is emptied

A name in a plain text is not looked for. A name that belongs to no character of this world means nobody.
"""
import json
import re
from typing import Any, Dict, Iterable, Iterator, List, Set, Tuple

Row = Dict[str, Any]

_CHARACTER_ATOMS = ("present", "relationship", "romantic")
#: ``<profile field> = <value>`` of a condition: the value may be a name.
_FIELD_VALUE = re.compile(r"[a-z_][a-z0-9_]*\s*!?=\s*(.+?)\s*(?=\s(?:AND|OR)\s|$)", re.IGNORECASE)


class RecordUnreadable(RuntimeError):
    """A record of the world is damaged: what it holds, and whom it names, cannot be told."""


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
    where = f" of place {row['location_id']!r}" if table == "rooms" else ""
    name = f" ({row['name']})" if row.get("name") else ""
    return RecordUnreadable(f"The build state cannot be exported: {column!r} of {table} {row.get('id') or row.get('key')!r}"
                            f"{name}{where} is not readable. Save this record again or delete it.")


def in_condition(condition: Any) -> List[str]:
    """What a condition expression gives as a character: the arguments of its character atoms and compared field values."""
    from app.core.activity_engine import condition_references
    text = str(condition or "")
    return [token for family, token in condition_references(text) if family in _CHARACTER_ATOMS] + _FIELD_VALUE.findall(text)


def in_rule(rule: Dict[str, Any]) -> List[str]:
    influence = rule.get("influence") if isinstance(rule.get("influence"), dict) else {}
    return [str(v) for v in (rule.get("character"), influence.get("actor"), influence.get("recipient")) if v] \
        + in_condition(rule.get("condition")) + in_condition(rule.get("actor_condition"))


def in_quest(node: Any) -> Iterator[str]:
    """The pinned characters (``binding.name``) and the condition expressions anywhere in a quest document."""
    if isinstance(node, list):
        for child in node:
            yield from in_quest(child)
    elif isinstance(node, dict):
        if isinstance(node.get("binding"), dict) and node["binding"].get("name"):
            yield str(node["binding"]["name"])
        if isinstance(node.get("expression"), str):
            yield from in_condition(node["expression"])
        for child in node.values():
            yield from in_quest(child)


_QUEST_DOCUMENTS = ("roles", "dependencies", "steps", "start_condition", "prerequisites", "setup_effects", "rewards")


def release_names(tables: Dict[str, List[Row]], accepted: Iterable[str],
                  staying: Iterable[str]) -> Tuple[Dict[str, List[str]], Dict[str, List[str]]]:
    """Apply the rules of this module to the records, in place. Returns ``(held_rules, held_quests)``: id -> the accepted
    characters an exported rule or quest names. Names are compared like in rules.rules_naming, without case."""
    known = {name.strip().casefold(): name for name in accepted}
    barred = {name.strip().casefold() for name in staying}

    def stays(names: Iterable[Any]) -> bool:
        return any(str(name or "").strip().casefold() in barred for name in names)

    def hold(table: str, names_of: Any) -> Dict[str, List[str]]:
        held: Dict[str, List[str]] = {}
        kept = []
        for row in tables.get(table, []):
            names = list(names_of(row))
            if stays(names):
                continue
            kept.append(row)
            found: Set[str] = {known[n.strip().casefold()] for n in names if n.strip().casefold() in known}
            if found:
                held[row["id"]] = sorted(found)
        tables[table] = kept
        return held

    held_rules = hold("rules", lambda row: in_rule(details("rules", row)))
    held_quests = hold("quest_templates", lambda row: in_quest([
        _stored("quest_templates", row, k, "null") for k in _QUEST_DOCUMENTS]))
    hold("prompt_filters", lambda row: in_condition(row["condition"]))

    for row in tables.get("stat_overrides", []):
        data = details("stat_overrides", row, "data")
        if isinstance(data.get("rates"), list):
            data["rates"] = [r for r in data["rates"] if not (isinstance(r, dict) and stays(in_condition(r.get("condition"))))]
            row["data"] = json.dumps(data, ensure_ascii=False)
    for table in ("locations", "terrain_areas"):
        for row in tables.get(table, []):
            meta = details(table, row)
            for slot in meta.get("npc_slots") or []:
                if isinstance(slot, dict) and stays([slot.get("character")]):
                    slot["character"] = ""
            for key in ("visible_when", "accessible_when"):     # a place stores them in columns and in its details
                if meta.get(key):
                    meta[key] = _open_conditions(meta[key], stays)
                if row.get(key):
                    row[key] = json.dumps(_open_conditions(_stored(table, row, key, "[]"), stays), ensure_ascii=False)
            row["meta"] = json.dumps(meta, ensure_ascii=False)
    for row in tables.get("items", []):
        meta = details("items", row)
        secret = meta.get("reveals_secret")
        emptied = {**{key: "" for key in ("owner", "tracks_character") if stays([meta.get(key)])},
                   **({"reveals_secret": None} if isinstance(secret, dict) and stays([secret.get("owner")]) else {})}
        if emptied:
            row["meta"] = json.dumps({**meta, **emptied}, ensure_ascii=False)
    return held_rules, held_quests


def _open_conditions(value: Any, stays: Any) -> List[Any]:
    """The conditions of a place without those naming one who stays behind; a single one may be stored as a text."""
    return [c for c in (value if isinstance(value, list) else [value]) if not stays(in_condition(c))]
