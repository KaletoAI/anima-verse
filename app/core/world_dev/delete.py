"""World Dev tools: deleting what a run created, areas and world props."""
from __future__ import annotations

import copy
import json
from typing import Any, Dict, List, Optional

from app.core import world_dev_runs as wr
from app.core import world_dev_undo as wu
from app.core.world_dev.args import _only_keys, _str
from app.core.world_dev.characters import _naming_refs, _references_to_character
from app.core.world_dev.common import _AREA_KINDS, _area_reader, _g, _warn_suffix
from app.core.world_dev.locations import (
    _ground_warnings, _pin_grounds_before, _references_to_location, _union_box)
from app.core.world_dev.placement import _in_furniture_action
from app.core.world_dev.registry import _kind_label, _Step, _tool, ToolRefusal
from app.core.world_dev.systems import _rule_refs
from app.core.world_dev.terrain import _kind_users_text


# ── delete_created ───────────────────────────────────────────────────────

#: kind -> (inverse op of the creating entry, the inverse's key for the id)
_CREATE_OPS = {"location": ("delete_location", "id"),
               "terrain": ("delete_terrain_area", "id"),
               "height": ("delete_height_area", "id"),
               "character": ("delete_character", "name"),
               "world_prop": ("delete_world_prop", "id"),
               "prop": ("delete_prop", "id"),
               "terrain_type": ("delete_terrain_type", "kind"),
               # The key names a LIST of ids (create_item journals one).
               "item": ("delete_items", "ids"),
               "secret": ("delete_secret", "id"),
               "rule": ("delete_rule", "id"),
               "event": ("delete_event", "id"),
               "quest_template": ("delete_quest_template", "id")}

#: Kinds delete_created removes only in the turn that created them (E2): no
#: writer of theirs can re-create a row exactly (a new created_at / row
#: order / id), so a cross-turn delete would have no exact inverse.
_SAME_TURN_ONLY = {"prop", "item", "secret", "rule", "event", "quest_template"}


def _refuse_place_with_items(ident: str) -> None:
    """World Dev puts no item into a room, so what lies in a place the run
    created came with the sync (from a place the base deleted) or from
    somebody else, and would be lost with it. So would what lies in a place
    of the base that is hidden."""
    from app.models.world import get_location_by_id
    items = sum(len(room.get("items") or []) for room in (get_location_by_id(ident) or {}).get("rooms") or []
                if isinstance(room, dict))
    if items:
        raise ToolRefusal(f"location {ident} holds {items} item{'' if items == 1 else 's'} this run did not put there "
                          "— it stays")


def _creating_entry(run_id: str, kind: str, ident: str,
                    turn: Optional[int] = None) -> Optional[Dict[str, Any]]:
    op, key = _CREATE_OPS[kind]

    def names(value: Any) -> bool:
        if isinstance(value, list):
            return ident in [str(v or "") for v in value]
        return str(value or "") == ident
    return next((e for e in wr.entries(run_id, turn=turn)
                 if (e.get("inverse") or {}).get("op") == op
                 and names((e.get("inverse") or {}).get(key))), None)


@_tool("delete_created", True, "delete_created{kind, id}",
       "remove something THIS run created, in this or an earlier turn "
       "(kind location|terrain|height|character|world_prop|prop|terrain_type|item|secret|rule|"
       "event|quest_template; id = the name for a character, the kind for a terrain kind; "
       "a prop, an item, a secret, a rule, an event or a quest template only in the turn that "
       "created it)")
def _delete_created(step: _Step, args: Dict[str, Any]) -> str:
    _only_keys(args, {"kind", "id"}, "delete_created")
    kind = _str(args, "kind", required=True)
    ident = _str(args, "id", required=True)
    if kind not in _CREATE_OPS:
        raise ToolRefusal("kind must be one of " + ", ".join(_CREATE_OPS))
    creating = _creating_entry(step.ctx.run_id, kind, ident, turn=step.ctx.turn)
    earlier = None if creating is not None else _creating_entry(step.ctx.run_id, kind, ident)
    if creating is None and earlier is None:
        raise ToolRefusal(f"{_kind_label(kind)} {ident!r} was not created by this run (or is "
                          "already removed) — only those can be deleted")
    # A sync of a variant in between ends the shortcut below as a turn does:
    # the undo reaches the sync first and needs the world it left behind, so
    # the deletion is a step of its own with its own inverse.
    synced = wu.synced_since(step.ctx.run_id, int((creating or earlier)["seq"]))
    if creating is None or synced:
        when = "before the sync" if synced else "in an earlier turn"
        if kind in _SAME_TURN_ONLY:
            # No exact re-creation exists for these (the writers stamp a new
            # created_at / id / row order), so a turn rollback could not
            # bring one back: only the same turn deletes one.
            raise ToolRefusal(f"{_kind_label(kind)} {ident} was created {when} — "
                              "it cannot be deleted now (a rollback of this turn could not "
                              "re-create it exactly); the discard of the run removes it")
        return _delete_earlier(step, kind, ident, creating or earlier, when, empty=synced)
    if kind == "item":
        from app.models.inventory import find_item_location
        where = find_item_location(ident)
        if where is not None:
            holder = (f"character {where.get('character')}" if where.get("kind") == "character"
                      else f"room {where.get('room_id')} of {where.get('location_id')}")
            raise ToolRefusal(f"item {ident} is still held ({holder}) — take it back first "
                              "(undo of that step) or keep it")
        from app.models.world import list_locations
        named = [f'{l.get("id")} "{l.get("name") or ""}"' for l in list_locations() or []
                 if str(l.get("knowledge_item_id") or "") == ident]
        if named:
            raise ToolRefusal(f"item {ident} is the knowledge item of location "
                              + ", ".join(named) + " — change that place first "
                              "(undo of that step) or keep it")
        from app.models import rules
        rule_refs = _rule_refs(_naming_refs(rules.rules_naming, "world rules", item=ident))
        if rule_refs:
            raise ToolRefusal(f"item {ident} is still named by: " + "; ".join(rule_refs)
                              + " — delete or change those first")
    if kind == "location":
        refs = _references_to_location(ident) + [
            f"{n} (stands there)" for n, _room in wu.standing_in(ident)]
        if refs:
            raise ToolRefusal(f"location {ident} is still named by: " + "; ".join(refs))
    if kind == "character":
        refs = _references_to_character(ident)
        if refs:
            raise ToolRefusal(f"character {ident!r} is still named by: " + "; ".join(refs)
                              + " — delete or change those first")
    if kind == "terrain_type":
        # The undo of the creating step would skip a kind still in use
        # (changed since, in use) — refused here for the same reason.
        users = wu.terrain_kind_users(ident)
        if users:
            raise ToolRefusal(f"terrain kind {ident} is still used by: "
                              + _kind_users_text(users) + " — change or delete those first")
    step.prepare()
    # Removing a painted area can bare impassable ground under a pin.
    box = grounds = None
    if kind == "terrain":
        from app.models.terrain import get_area
        box = _union_box((get_area(ident) or {}).get("polygon"))
        grounds = _pin_grounds_before(box)
    # No inverse of its own: it executes the creating entry's inverse and
    # marks that entry undone, so the undo never reverses it a second time.
    step.begin(kind, ident)
    step.writing_started = True
    if kind == "world_prop":
        # A later step of this run (update_world_prop) changed the row: the
        # creating step's undo compares with the run's newest write of it,
        # not with what the creating step wrote.
        creating = dict(creating, written=wu.newest_written(
            step.ctx.run_id, "world_prop", ident, creating.get("written")))
    skips = wu.apply_inverse(creating)
    hard = [s for s in skips if "item" not in s and "occupant" not in s
            and s.get("reason") != wu.REASON_GONE]
    if hard:
        reason = "; ".join(str(s.get("reason")) for s in hard)
        step.complete(None, f"error: could not delete: {reason}", kind="refused")
        raise ToolRefusal(f"could not delete {_kind_label(kind)} {ident}: {reason}")
    wr.mark_undone(step.ctx.run_id, int(creating["seq"]))
    # The creating entry is undone and the element gone: the media lane gives
    # it its first baseline back, exactly as the undo does (F4) — the undo of
    # this turn finds that entry already undone and never reaches its hook.
    from app.core import world_dev_media
    target = world_dev_media.create_target(creating.get("inverse"))
    if target is not None:
        world_dev_media.note_create_undone(step.ctx.run_id, target[0], target[1])
    kept = [str(s.get("item")) for s in skips if "item" in s]
    line = (f"deleted {_kind_label(kind)} {ident} (created in step #{creating['seq']})"
            + (f"; items kept (still in use): {', '.join(kept)}" if kept else "")
            + _warn_suffix(_ground_warnings(grounds, box)))
    step.complete(None, line)
    return line


# ── delete_area ──────────────────────────────────────────────────────────

def _delete_area_row(step: _Step, kind: str, ident: str, line: str) -> str:
    """Delete one terrain or height area with an exact re-creation as its
    inverse: snapshot (the reader's full row) -> recreate_* inverse ->
    delete. Used by the cross-turn delete_created and by delete_area (any
    area, also one that existed before the run)."""
    from app.models.heightfield import delete_height_area, height_area_order_identity
    from app.models.terrain import area_order_identity, delete_area
    read = _area_reader(kind)
    delete = delete_area if kind == "terrain" else delete_height_area
    identity = area_order_identity if kind == "terrain" else height_area_order_identity
    op = "recreate_terrain_area" if kind == "terrain" else "recreate_height_area"
    step.prepare()
    # The area writers have no writer lock to share (see world_dev_undo):
    # read and delete follow each other directly.
    row = read(ident)
    order = identity(ident)
    if row is None or order is None:
        raise ToolRefusal(f"{kind} area {ident} does not exist any more")
    # `order` puts it back at its old place in the paint order (created_at,
    # rowid, and the tie siblings on either side it is checked against) with
    # its old version token (updated_at) — terrain.restore_area.
    inverse = {"op": op, "row": copy.deepcopy(row), "order": order}
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    slots = len(meta.get("npc_slots") or []) if isinstance(meta.get("npc_slots"), list) else 0
    # Removing a painted area can bare impassable ground under a pin.
    box = _union_box(row.get("polygon")) if kind == "terrain" else None
    grounds = _pin_grounds_before(box) if kind == "terrain" else None
    step.begin(kind, ident, inverse)

    def reconcile_area():
        return None if read(ident) is not None else (ident, inverse, None)

    with step.writing(reconcile_area):
        if not delete(ident) and read(ident) is not None:
            raise RuntimeError(f"{kind} area {ident} was not deleted")
    warnings = _ground_warnings(grounds, box)
    if slots:
        # npc_home / npc_spawn tolerate a missing area id; say what went.
        warnings.append(f"{slots} NPC slot{'' if slots == 1 else 's'} went with it")
    line += _warn_suffix(warnings)
    step.complete(None, line)
    return line


@_tool("delete_area", True, "delete_area{kind, id}",
       "remove ANY terrain or height area (kind terrain|height), also one that existed "
       "before the run, one area at a time; the discard "
       "brings it back")
def _delete_area(step: _Step, args: Dict[str, Any]) -> str:
    _only_keys(args, {"kind", "id"}, "delete_area")
    kind = _str(args, "kind", required=True)
    ident = _str(args, "id", required=True)
    if kind not in _AREA_KINDS:
        raise ToolRefusal("kind must be one of " + ", ".join(_AREA_KINDS))
    if _area_reader(kind)(ident) is None:  # pre-check before the backup
        raise ToolRefusal(f"{_kind_label(kind)} {ident} does not exist — map_region "
                          "lists the areas")
    # An area this turn created has its creating entry's inverse: deleting it
    # here would journal a second inverse for one creation.
    if _creating_entry(step.ctx.run_id, kind, ident, turn=step.ctx.turn) is not None:
        raise ToolRefusal(f"{_kind_label(kind)} {ident} was created in this turn — use "
                          f"delete_created{{kind: {kind}, id: {ident}}}")
    earlier = _creating_entry(step.ctx.run_id, kind, ident)
    line = f"deleted {_kind_label(kind)} {ident}" + (
        f" (created in step #{earlier['seq']}, an earlier turn)" if earlier else "")
    return _delete_area_row(step, kind, ident, line)


def _delete_world_prop_row(step: _Step, ident: str, line: str,
                           creating: Optional[Dict[str, Any]] = None) -> str:
    """Delete one world prop placement with ``recreate_world_prop`` as its
    inverse. Shared by ``delete_world_prop`` (any placement, also pre-run) and
    cross-turn ``delete_created``."""
    from app.models.world_props import delete_world_prop, world_prop_origin
    step.prepare()
    # Like the areas: the world-prop writer has no writer lock to share,
    # so the snapshot and the delete follow each other directly.
    prop_row = wu.world_prop_row(ident)
    if prop_row is None:
        raise ToolRefusal(f"world prop {ident} does not exist any more")
    if creating is not None:
        # Edited by somebody else since this run placed it: the undo of the
        # creating step leaves such a row alone (changed since), so deleting
        # it here would make the discard re-create a foreign edit — refused,
        # as the same-turn path refuses it.
        # The run's own later updates (update_world_prop) are no foreign edit:
        # compared with the run's newest write of the prop.
        written = wu.newest_written(step.ctx.run_id, "world_prop", ident,
                                    creating.get("written"))
        if written is not None and wu._norm(prop_row) != wu._norm(written):
            raise ToolRefusal(f"could not delete world prop {ident}: {wu.REASON_CHANGED}")
    prop_inverse = {"op": "recreate_world_prop", "row": copy.deepcopy(prop_row)}
    origin = world_prop_origin(ident)
    if origin:
        prop_inverse["origin"] = origin
    step.begin("world_prop", ident, prop_inverse)

    def reconcile_prop():
        return (None if wu.world_prop_row(ident) is not None
                else (ident, prop_inverse, None))

    with step.writing(reconcile_prop):
        if not delete_world_prop(ident) and wu.world_prop_row(ident) is not None:
            raise RuntimeError(f"world prop {ident} was not deleted")
    step.complete(None, line)
    return line


@_tool("delete_world_prop", True, "delete_world_prop{id}",
       "remove ANY world prop placement (wp_…), also one that existed before "
       "the run; the discard brings it back")
def _delete_world_prop(step: _Step, args: Dict[str, Any]) -> str:
    _only_keys(args, {"id"}, "delete_world_prop")
    ident = _str(args, "id", required=True)
    pre = wu.world_prop_row(ident)
    if pre is None:  # pre-check before the backup
        raise ToolRefusal(f"world prop {ident} does not exist — map_region "
                          "lists the world props")
    if _creating_entry(step.ctx.run_id, "world_prop", ident, turn=step.ctx.turn) is not None:
        raise ToolRefusal(f"world prop {ident} was created in this turn — use "
                          f"delete_created{{kind: world_prop, id: {ident}}}")
    earlier = _creating_entry(step.ctx.run_id, "world_prop", ident)
    line = (f"deleted world prop {ident} ({pre['prop_id']}) at "
            f"({_g(float(pre['x']) + 0.0)},{_g(float(pre['z']) + 0.0)})"
            + (f" (created in step #{earlier['seq']}, an earlier turn)" if earlier else ""))
    return _delete_world_prop_row(step, ident, line, creating=earlier)


def _location_media(loc_id: str) -> List[str]:
    """The media directories delete_location removes with a place (its
    gallery and building models) that hold a file. Empty sub dirs do not
    count, nor the gallery's meta files (``world_dev_media.GALLERY_META_FILES``)
    while no other file is left beside them: they describe images, and with
    none left (the run's own media are removed first, Task 9 of plan
    2026-11-25-world-dev-free-media) they describe nothing a re-creation
    would miss. The snapshot does not hold them, so a rollback that
    re-creates the place does not bring them back — deliberately: they can
    only describe the run's own removed images (the place was created by
    the run), which are regenerable derivatives, not world data."""
    import os
    from app.core.paths import get_storage_dir
    from app.core.world_dev_media import GALLERY_META_FILES
    storage = get_storage_dir()
    out = []
    for sub in ("world_gallery", "locations"):
        d = storage / sub / loc_id
        if not d.is_dir():
            continue
        for dirpath, _dirs, files in os.walk(str(d)):
            top = os.path.abspath(dirpath) == os.path.abspath(str(d))
            if any(not (sub == "world_gallery" and top and f in GALLERY_META_FILES)
                   for f in files):
                out.append(f"{sub}/{loc_id}")
                break
    return out


def _remove_earlier_media(step: _Step, kind: str, ident: str) -> int:
    """Cross-turn delete_created of a location / character (Task 9 of plan
    2026-11-25-world-dev-free-media): remove the media the run's lane
    produced for the element BEFORE its snapshot — media are regenerable
    derivatives (a rollback that re-creates the element re-plans them), and
    the snapshot then holds only world data. A render of the element still
    running after the bounded wait is refused (its output would land after
    the snapshot). Returns the number of files removed."""
    from app.core import world_dev_media
    rows = wr.media_rows(step.ctx.run_id, kind=kind, target_id=ident)
    if not rows:
        return 0
    dirs = {str(a.get("path")) for r in rows for a in r.get("produced") or []
            if isinstance(a, dict) and a.get("type") in ("dir", "gallery_dir")}
    rep = world_dev_media.remove_element_media(step.ctx.run_id, kind, ident)
    if rep.get("pending"):
        raise ToolRefusal(f"{_kind_label(kind)} {ident}: a render of it is still running "
                          f"({', '.join(str(p.get('step')) for p in rep['pending'])}) — "
                          "try again when it has ended")
    return sum(1 for p in rep.get("removed") or []
               if not str(p).startswith("profile ") and str(p) not in dirs)


def _character_delete_blockers(name: str) -> List[str]:
    """What an exact re-creation of a deleted character could not bring back
    — state delete_character changes OUTSIDE the character's own rows and
    directory (party, pair interaction, prop action, linked family, the
    traces of a temporary NPC, its hairstyle items) or that other characters
    keep after it is gone (chat rows with it, memories naming it)."""
    from app.core import linked_characters
    from app.core.interaction_engine import get_interaction
    from app.core.party_engine import is_in_party
    from app.models.character import get_character_profile, is_temporary_npc
    from app.models.chat import count_messages_involving
    from app.models.memory import count_other_memories_naming
    out: List[str] = []
    prof = get_character_profile(name) or {}
    refusal = linked_characters.delete_refusal(name)
    if refusal or str(prof.get("linked_to") or "").strip():
        out.append("linked to other characters")
    if is_temporary_npc(name):
        out.append("a temporary NPC")
    if is_in_party(name):
        out.append("in a party")
    if get_interaction(name, profile=prof):
        out.append("in a pair interaction")
    if _in_furniture_action(name):
        out.append("in a furniture action")
    chats = count_messages_involving(name)
    if chats:
        out.append(f"{chats} chat messages")
    mems = count_other_memories_naming(name)
    if mems:
        out.append(f"{mems} memory rows of other characters name it")
    from app.core.garment_hair import hairstyles
    owned = len(hairstyles(name))
    if owned:
        # delete_character deletes them as items, which the character snapshot does not hold.
        out.append(f"owns {owned} hairstyles")
    return out


def _delete_location_row(step: _Step, ident: str, line: str, empty: bool = False) -> str:
    """Delete one place with ``recreate_location`` as its inverse. Refused
    while something names it, somebody stands in it or it has media, with
    ``empty`` also while items lie in it. Shared by cross-turn
    ``delete_created`` and hide_base_object of a variant."""
    from app.models.world import (delete_location, get_location_by_id,
                                  world_write_lock)
    # The refusals first (re-checked under the lock below), then the
    # run's media of the place go — never while holding the writer
    # lock: the removal may wait for a running render.
    if get_location_by_id(ident) is None:
        raise ToolRefusal(f"location {ident} does not exist any more")
    refs = _references_to_location(ident) + [
        f"{n} (stands there)" for n, _room in wu.standing_in(ident)]
    if refs:
        raise ToolRefusal(f"location {ident} is still named by: " + "; ".join(refs))
    if empty:
        _refuse_place_with_items(ident)
    step.prepare()
    n_media = _remove_earlier_media(step, "location", ident)
    if n_media:
        line += f"; its media removed ({n_media} files)"
    with world_write_lock:  # re-entrant; delete_location takes it again
        row = get_location_by_id(ident)
        if row is None:
            raise ToolRefusal(f"location {ident} does not exist any more")
        refs = _references_to_location(ident) + [
            f"{n} (stands there)" for n, _room in wu.standing_in(ident)]
        if refs:
            raise ToolRefusal(f"location {ident} is still named by: " + "; ".join(refs))
        if empty:
            _refuse_place_with_items(ident)
        media = _location_media(ident)
        if media:
            raise ToolRefusal(f"location {ident} has images or models ("
                              + ", ".join(media) + ") a deletion could not "
                              "restore — it stays")
        inverse = {"op": "recreate_location", "row": copy.deepcopy(row)}
        step.begin("location", ident, inverse)

        def reconcile():
            return (None if get_location_by_id(ident) is not None
                    else (ident, inverse, None))

        with step.writing(reconcile):
            if not delete_location(ident) and get_location_by_id(ident) is not None:
                raise RuntimeError(f"location {ident} was not deleted")
    step.complete(None, line)
    return line


def _delete_earlier(step: _Step, kind: str, ident: str,
                    creating: Dict[str, Any], when: str = "in an earlier turn", empty: bool = False) -> str:
    """delete_created of an element this run created in an EARLIER turn, or
    before the sync of a variant (``when`` says which).
    The creating step stays; this call journals a write of its own whose
    inverse re-creates the element exactly from a snapshot taken under the
    writer's lock right before the delete (world_dev_undo recreate_*).
    Whatever such a snapshot could not restore exactly is refused up front."""
    seq = creating["seq"]
    line = f"deleted {_kind_label(kind)} {ident} (created in step #{seq}, {when.removeprefix('in ')})"
    if kind == "location":
        return _delete_location_row(step, ident, line, empty)
    if kind in _AREA_KINDS:
        return _delete_area_row(step, kind, ident, line)
    if kind == "world_prop":
        return _delete_world_prop_row(step, ident, line, creating=creating)
    if kind == "terrain_type":
        return _delete_earlier_terrain_type(step, ident, creating, line)
    # character
    from app.core.keyed_lock import keyed_lock
    from app.models.character import character_row_exists, delete_character
    # The refusals first (re-checked under the lock below), then the run's
    # media of the character go — outside the profile lock: the removal
    # takes it itself (profile keys) and may wait for a running render.
    if not character_row_exists(ident):
        raise ToolRefusal(f"character {ident!r} does not exist any more")
    refs = _references_to_character(ident)
    if refs:
        raise ToolRefusal(f"character {ident!r} is still named by: " + "; ".join(refs)
                          + " — delete or change those first")
    blockers = _character_delete_blockers(ident)
    if blockers:
        raise ToolRefusal(f"character {ident!r} cannot be deleted in a later turn "
                          "— a re-creation could not restore it exactly: "
                          + "; ".join(blockers))
    step.prepare()
    n_media = _remove_earlier_media(step, "character", ident)
    if n_media:
        line += f"; its media removed ({n_media} files)"
    with keyed_lock("character_profile", ident):
        if not character_row_exists(ident):
            raise ToolRefusal(f"character {ident!r} does not exist any more")
        refs = _references_to_character(ident)
        if refs:
            raise ToolRefusal(f"character {ident!r} is still named by: " + "; ".join(refs)
                              + " — delete or change those first")
        blockers = _character_delete_blockers(ident)
        if blockers:
            raise ToolRefusal(f"character {ident!r} cannot be deleted in a later turn "
                              "— a re-creation could not restore it exactly: "
                              + "; ".join(blockers))
        try:
            snap = wu.character_snapshot(ident)
        except ValueError as exc:
            raise ToolRefusal(f"character {ident!r} cannot be deleted: {exc}")
        if snap["file_bytes"] > wu.MAX_SNAPSHOT_FILE_BYTES:
            raise ToolRefusal(f"character {ident!r} has {snap['file_bytes'] // 1024} KB "
                              "of files (images, models) a deletion could not restore "
                              "— it stays")
        if len(json.dumps(snap["rows"], ensure_ascii=False)) > wu.MAX_SNAPSHOT_ROW_BYTES:
            raise ToolRefusal(f"character {ident!r} has too much stored state to be "
                              "restored exactly — it stays")
        inverse = {"op": "recreate_character", "name": ident, "snapshot": snap}
        step.begin("character", ident, inverse)

    def reconcile_char():
        return None if character_row_exists(ident) else (ident, inverse, None)

    # delete_character runs OUTSIDE the profile lock, as in the undo: its
    # detach steps take the party lock before it takes the profile lock
    # itself, and that order must not be inverted. The run keeps the world
    # frozen (no agent turns), and the detach steps find nothing to change
    # in the character's own rows — party, pair interaction and furniture
    # action were refused above — so the snapshot is the state it deletes.
    with step.writing(reconcile_char):
        if not delete_character(ident) and character_row_exists(ident):
            raise RuntimeError(f"character {ident!r} was not deleted")
    step.complete(None, line)
    return line


def _delete_earlier_terrain_type(step: _Step, ident: str, creating: Dict[str, Any],
                                 line: str) -> str:
    """delete_created of a terrain kind this run created in an earlier turn:
    refused while any area (its kind or its water bed) or place uses it, or
    when it was changed since; the inverse re-creates the exact world row.
    Like the areas, the catalog writer has no writer lock to share: the
    snapshot, the use check and the delete follow each other directly."""
    from app.core.terrain_types import delete_world_type
    step.prepare()
    row = wu.terrain_type_row(ident)
    if row is None:
        raise ToolRefusal(f"terrain kind {ident} does not exist any more")
    written = creating.get("written")
    if wu.terrain_type_changed(row, written):
        raise ToolRefusal(f"could not delete terrain kind {ident}: {wu.REASON_CHANGED}")
    users = wu.terrain_kind_users(ident)
    if users:
        raise ToolRefusal(f"terrain kind {ident} is still used by: "
                          + _kind_users_text(users) + " — change or delete those first")
    inverse = {"op": "recreate_terrain_type", "row": copy.deepcopy(row)}
    step.begin("terrain_type", ident, inverse)

    def reconcile():
        return None if wu.terrain_type_row(ident) is not None else (ident, inverse, None)

    with step.writing(reconcile):
        if not delete_world_type(ident) and wu.terrain_type_row(ident) is not None:
            raise RuntimeError(f"terrain kind {ident} was not deleted")
    step.complete(None, line)
    return line
