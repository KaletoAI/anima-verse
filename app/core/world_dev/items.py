"""World Dev tools: the item catalog and inventories."""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from app.core import world_dev_undo as wu
from app.core.world_dev.args import (
    _bool, _check_name_length, _item_categories, _only_keys, _shown, _str, _whole_in)
from app.core.world_dev.common import _cap_lines, _new_id, _short
from app.core.world_dev.registry import _Step, _tool, ROOM_ITEM_REFUSAL, ToolRefusal


# ── Items: the catalog, inventories and room items (E14) ─────────────────

#: create_item arguments (add_item keywords of the same name).
_ITEM_ARGS = ("name", "category", "description", "prompt_fragment", "image_prompt",
              "stackable", "max_stack", "consumable", "transferable", "portable", "rarity")


def _item_line(item: Dict[str, Any], shared: bool = False) -> str:
    """One find_items line: id, name, category, the piece slots of an outfit
    piece, "shared" for a library item, and the prompt fragment."""
    slots = [str(s) for s in ((item.get("outfit_piece") or {}).get("slots") or [])]
    frag = str(item.get("prompt_fragment") or "").strip()
    return (f'{item.get("id")} "{_short(item.get("name") or item.get("id"), 60)}" '
            f'{item.get("category") or "-"}'
            + (f" [{', '.join(slots)}]" if slots else "")
            + (" shared" if shared else "")
            + f" — {_short(frag, 80) if frag else '-'}")


def _catalog_items() -> List[Tuple[Dict[str, Any], bool]]:
    """(item, shared) of the world catalog and the shared library (a world
    item shadows a library item of the same id, as get_item reads them); part
    items are left out — they are worn through their host only — and so are
    hairstyles (managed in Characters → Figure → Hairstyles)."""
    from app.core.accessory_parts import is_part
    from app.core.garment_hair import is_hair_item
    from app.models.inventory import list_items, list_shared_items
    out: List[Tuple[Dict[str, Any], bool]] = []
    seen: set = set()
    for item in list_items():
        seen.add(str(item.get("id") or ""))
        out.append((item, False))
    for item in list_shared_items():
        if str(item.get("id") or "") not in seen:
            out.append((item, True))
    return [(i, s) for i, s in out if i.get("id") and not is_part(i) and not is_hair_item(i)]


@_tool("find_items", False, "find_items{query?, category?, slot?}",
       "items of the catalog (world and shared library) — id, name, category, the slots "
       "of a clothing piece; reuse an id instead of creating the same item again")
def _find_items(step: _Step, args: Dict[str, Any]) -> str:
    _only_keys(args, {"query", "category", "slot"}, "find_items")
    query = (_str(args, "query") or "").lower()
    category = (_str(args, "category") or "").lower()
    slot = (_str(args, "slot") or "").lower()
    lines: List[str] = []
    for item, shared in sorted(_catalog_items(), key=lambda p: (
            str(p[0].get("name") or "").lower(), str(p[0].get("id") or ""))):
        if category and str(item.get("category") or "").lower() != category:
            continue
        slots = [str(s).lower() for s in ((item.get("outfit_piece") or {}).get("slots") or [])]
        if slot and slot not in slots:
            continue
        if query and not any(query in str(s or "").lower() for s in (
                item.get("id"), item.get("name"), item.get("description"),
                item.get("prompt_fragment"))):
            continue
        lines.append(_item_line(item, shared))
    if not lines:
        return "no items match"
    return "\n".join(_cap_lines(lines, "narrow it with query, category or slot"))


def _item_or_refuse(item_id: Any, what: str) -> Dict[str, Any]:
    """The catalog item a give / room placement names: it exists, is no part
    item (worn through its host only) and reveals no secret (handing it over
    or finding it would mark the secret known, outside every undo)."""
    from app.core.accessory_parts import is_part
    from app.models.inventory import get_item
    if not isinstance(item_id, str) or not item_id.strip():
        raise ToolRefusal(f"{what}: 'item_id' is required (an id of find_items)")
    iid = item_id.strip()
    item = get_item(iid)
    if not item:
        raise ToolRefusal(f"{what}: no item {iid!r} — find_items lists the catalog")
    if is_part(item):
        raise ToolRefusal(f"{what}: item {iid!r} is a part worn through its host — it is "
                          "never held or placed on its own")
    if item.get("reveals_secret"):
        raise ToolRefusal(f"{what}: item {iid!r} reveals a secret when handed over or "
                          "found — it cannot be given or placed here")
    return item


def _whole_arg(args: Dict[str, Any], key: str, lo: int, hi: int, default: int,
               what: str) -> int:
    if key not in args or args[key] is None:
        return default
    if not _whole_in(args[key], lo, hi):
        raise ToolRefusal(f"{what}: '{key}' must be a whole number {lo}…{hi}")
    return int(args[key])


@_tool("create_item", True,
       "create_item{name, category, description?, prompt_fragment?, image_prompt?, "
       "stackable?, max_stack?, consumable?, transferable?, portable?, rarity?}",
       "add a NEW non-clothing item — items only for a character's inventory or outfit, "
       "a secret or a quest, never to furnish or decorate a place; everything visible in "
       "a place is a prop (find_props, place_room_prop, place_world_prop, furnish_rooms)")
def _create_item(step: _Step, args: Dict[str, Any]) -> str:
    """One catalog item through inventory.add_item. The id is minted UP FRONT
    (as place_world_prop does), so the journal row is begun with its exact
    inverse before the write; a crash between begin and write leaves a
    pending row whose inverse finds the item already gone."""
    from app.models.inventory import (VALID_RARITIES, add_item, get_item,
                                      is_shared_item, require_item_id)
    _only_keys(args, set(_ITEM_ARGS), "create_item")
    name = _str(args, "name", required=True)
    _check_name_length(name, "'name'")
    category = _str(args, "category", required=True)
    allowed = _item_categories()
    if category not in allowed:
        raise ToolRefusal(f"category {_shown(category)} is none of " + ", ".join(allowed)
                          + " (clothing comes with outfits — update_character)")
    texts = {k: _str(args, k) or "" for k in ("description", "prompt_fragment", "image_prompt")}
    flags = {k: _bool(args, k) for k in ("stackable", "consumable", "transferable", "portable")}
    rarity = _str(args, "rarity") or "common"
    if rarity not in VALID_RARITIES:
        raise ToolRefusal(f"rarity {_shown(rarity)} is none of " + ", ".join(VALID_RARITIES))
    stackable = bool(flags["stackable"])
    max_stack = args.get("max_stack")
    if stackable:
        if max_stack is None or not _whole_in(max_stack, 2, 9999):
            raise ToolRefusal("a stackable item needs 'max_stack', a whole number 2…9999 "
                              "(the most one character can carry of it)")
    elif max_stack is not None:
        raise ToolRefusal("'max_stack' needs stackable true — leave it out for a single item")
    # Every catalog item counts here, part items included (find_items hides
    # them; a name may still not be taken twice). Hairstyles are no catalog
    # items: their names never block one.
    from app.core.garment_hair import is_hair_item
    from app.models.inventory import list_items, list_shared_items
    taken = next((i for i in list(list_items()) + list(list_shared_items())
                  if not is_hair_item(i)
                  and str(i.get("name") or "").strip().casefold() == name.casefold()), None)
    if taken is not None:
        from app.core.accessory_parts import is_part
        if is_part(taken):
            raise ToolRefusal(f"the catalog already has the part item {taken.get('id')} "
                              f'"{taken.get("name")}" (worn through its host) — choose '
                              "another name")
        uses = "give_items" + (", an outfit piece {item_id}"
                               if taken.get("category") == "outfit_piece" else "")
        raise ToolRefusal(f"the catalog already has {taken.get('id')} "
                          f'"{taken.get("name")}" — reuse it ({uses})')
    iid = require_item_id(_new_id("item", lambda i: get_item(i) is not None
                                  or is_shared_item(i)))
    inverse = {"op": "delete_items", "ids": [iid]}
    step.prepare()
    step.begin("item", iid, inverse)

    def reconcile():
        now = get_item(iid)
        return None if now is None else (iid, inverse, wu.item_row(iid))

    with step.writing(reconcile):
        stored = add_item(
            name=name, category=category, rarity=rarity, item_id=iid,
            stackable=stackable, max_stack=int(max_stack) if stackable else 1,
            consumable=bool(flags["consumable"]),
            transferable=True if flags["transferable"] is None else flags["transferable"],
            portable=True if flags["portable"] is None else flags["portable"],
            **texts)
        if stored.get("id") != iid:
            raise ValueError(f"the catalog stored the item as {stored.get('id')!r}, "
                             f"not as the minted {iid!r}")
    line = (f'created item {iid} "{name}" {category}'
            + (f" stackable up to {int(max_stack)}" if stackable else ""))
    step.complete(wu.item_row(iid), line)
    return line


def _give_plan(name: str, wanted: List[Tuple[str, int]],
               items: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """The before map of a give, or a refusal: only a NEW entry (R1) or a
    stack increase within max_stack (R2) — the two cases the inverse
    restores exactly. Read under the profile lock that covers the write."""
    from app.models.inventory import get_character_inventory, get_item
    entries = wu.inventory_entries(name)
    before: Dict[str, Any] = {}
    new_slots = 0
    for iid, qty in wanted:
        item = items[iid]
        stackable = bool(item.get("stackable"))
        max_stack = int(item.get("max_stack", 99) or 1)
        cur = entries.get(iid)
        if cur is None:
            if not stackable and qty > 1:
                raise ToolRefusal(f"item {iid} is not stackable — give 1, or create a "
                                  "stackable item")
            if stackable and qty > max_stack:
                raise ToolRefusal(f"item {iid}: {qty} is more than its max_stack {max_stack}")
            if item.get("category") != "outfit_piece":
                new_slots += 1
            before[iid] = wu.ABSENT
            continue
        if not stackable:
            raise ToolRefusal(f"{name} already holds it ({iid}) — the inventory keeps one "
                              "entry per item")
        if cur.get("locked"):
            raise ToolRefusal(f"{name} holds {iid} as a locked entry — a give would add a "
                              "separate one; not possible here")
        held_qty = int(cur.get("quantity") or 1)
        if held_qty + qty > max_stack:
            raise ToolRefusal(f"item {iid}: {name} holds {held_qty}, {held_qty} + {qty} is "
                              f"more than its max_stack {max_stack}")
        before[iid] = held_qty
    if new_slots:
        max_slots = int(get_character_inventory(name, include_equipped=True)
                        .get("max_slots", 20) or 20)
        used = sum(1 for iid in entries
                   if (get_item(iid) or {}).get("category") not in (None, "outfit_piece"))
        if used + new_slots > max_slots:
            raise ToolRefusal(f"{name} carries {used} of {max_slots} items — "
                              f"{new_slots} new would not fit")
    return before


@_tool("give_items", True, "give_items{character, items:[{item_id, quantity?}]}",
       "put catalog items into a character's inventory (a new entry, or more of a "
       "stackable item up to its max_stack)")
def _give_items(step: _Step, args: Dict[str, Any]) -> str:
    from app.core.keyed_lock import keyed_lock
    from app.models.character import character_row_exists
    from app.models.inventory import add_to_inventory
    _only_keys(args, {"character", "items"}, "give_items")
    name = _str(args, "character", required=True)
    raw = args.get("items")
    if not isinstance(raw, list) or not raw:
        raise ToolRefusal("'items' must be a non-empty list of {item_id, quantity?}")
    wanted: List[Tuple[str, int]] = []
    items: Dict[str, Dict[str, Any]] = {}
    for i, it in enumerate(raw):
        what = f"items[{i}]"
        if not isinstance(it, dict):
            raise ToolRefusal(f"{what} must be an object {{item_id, quantity?}}")
        _only_keys(it, {"item_id", "quantity"}, what)
        item = _item_or_refuse(it.get("item_id"), what)
        iid = str(item["id"])
        if iid in items:
            raise ToolRefusal(f"item {iid} is named twice — merge the quantities")
        qty = _whole_arg(it, "quantity", 1, 9999, 1, what)
        items[iid] = item
        wanted.append((iid, qty))
    if not character_row_exists(name):
        raise ToolRefusal(f"no character {name!r} — use find_characters")
    with keyed_lock("character_profile", name):
        _give_plan(name, wanted, items)
    step.prepare()
    with keyed_lock("character_profile", name):
        if not character_row_exists(name):
            raise ToolRefusal(f"no character {name!r}")
        before = _give_plan(name, wanted, items)
        pre = wu.inventory_entries(name)
        inverse = {"op": "restore_inventory", "name": name, "before": before}
        step.begin("character", name, inverse)

        def written_now() -> Dict[str, Any]:
            now = wu.inventory_entries(name)
            return {iid: now.get(iid, wu.ABSENT) for iid in before}

        def reconcile():
            now = written_now()
            changed = any(now[iid] != pre.get(iid, wu.ABSENT) for iid in before)
            return (name, inverse, now) if changed else None

        with step.writing(reconcile):
            for iid, qty in wanted:
                if not add_to_inventory(name, iid, quantity=qty, obtained_method="manual"):
                    raise ValueError(f"the inventory did not take {iid}")
        written = written_now()
    parts = []
    for iid, qty in wanted:
        now = written.get(iid) or {}
        parts.append(f'{qty}× {iid} "{_short(items[iid].get("name") or iid, 40)}"'
                     + (" (new)" if wu.is_absent(before[iid])
                        else f" (now {now.get('quantity')})"))
    line = f"gave {name}: " + ", ".join(parts)
    step.complete(written, line)
    return line


@_tool("add_room_item", True,
       "add_room_item{location_id, room_id, item_id, quantity?, hidden?, "
       "discovery_difficulty?, note?}",
       "not available in World Dev — room decoration is props; use place_room_prop")
def _add_room_item(step: _Step, args: Dict[str, Any]) -> str:
    """Always refused in World Dev: items lying in rooms have no visible
    representation in the world; visible place content uses props."""
    raise ToolRefusal(ROOM_ITEM_REFUSAL)
