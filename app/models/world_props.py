"""World-plane props — single authored props OUTSIDE any location.

A landmark rock at a crossing, a signpost on a ridge, a bench in the
wilderness: one prop from the library, placed by hand at ONE point in world
metres. Until now the world plane only accepted DENSITY (``meta.scatter`` on
a painted terrain area, ``app/models/terrain.py``) — a scattered wood is a
statistic, and a statistic cannot say "this rock, here, turned that way".

The storage pattern is the painted area's, one table with the same
validate-on-write discipline: the readers downstream fail closed on malformed
numbers, so junk must never reach the DB. What differs is the geometry — a
placement is a POINT plus a yaw, not a polygon.

**Deco only, v1.** A world prop blocks nothing: it is not in the nav grid, it
does not push a figure aside and it never hides under fog — the payload block
is handed out unfiltered (decision E2.1). Something that must be walked around
is a location footprint or a painted area, not a prop.

**Soft cap** :data:`MAX_WORLD_PROPS`: a create beyond it is refused, and the
editor warns from :data:`WARN_WORLD_PROPS` on. Every placement is its own
draw call in both renderers (instancing the rest is parked), so the ceiling is
a rendering budget, not a storage one.

**Which mesh a placement shows** is :func:`resolved_variant` — the ONE rule:
the index an author pinned on the placement, or :func:`variant_index` (the
placement id's hash) when nobody pinned one. It is resolved on the server
exactly like the scattered copies of a room placement
(``props.scatter_variant_index``, § B2 addendum): the payload row, the ground
box and the editor listing all run through that one function. Renderers read
the number, they never derive it.
"""

import hashlib
import json
import math
import secrets
import threading
from copy import deepcopy
from typing import Any, Dict, List, Optional, Tuple

from app.core.db import get_connection, transaction
from app.core.timeutils import utc_now_iso


_generation_lock = threading.Lock()
_generation = 0


def world_props_generation() -> int:
    """Return the generation of committed authoring writes."""
    with _generation_lock:
        return _generation


def _bump_world_props_generation() -> None:
    global _generation
    with _generation_lock:
        _generation += 1
    from app.core import sync_topics
    sync_topics.notify("world", to=sync_topics.Everyone())


_payload_lock = threading.Lock()
_payload_cache = (None, [], "")


#: World coordinates a placement may carry, in metres — the same box the
#: painted areas live in (``terrain.MAX_COORD``).
MAX_COORD = 100_000.0
#: How far a placement may be lifted off (or sunk into) the ground it stands
#: on, in metres. A knob for a rock that should sit half-buried, not a second
#: elevation system — the terrain height under the point is sampled by the
#: renderer, never authored here.
MAX_OFFSET_Y = 50.0
#: How many world props ONE world may carry. A hard refusal, not a hint: each
#: placement is its own mesh in both renderers today.
MAX_WORLD_PROPS = 500
#: From here on the editor warns. Everything still works — this is the number
#: at which "a few landmarks" has turned into a budget question.
WARN_WORLD_PROPS = 200


def _finite(value: Any) -> Optional[float]:
    """``value`` as a finite float, or None — NaN/inf are junk, not numbers."""
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return num if math.isfinite(num) else None


def _coord(value: Any, what: str) -> float:
    """One world-metre coordinate, validated and rounded to centimetres.

    isfinite first: every NaN comparison is False, so a plain range check
    would wave NaN through and poison every later JSON response (Starlette
    encodes with allow_nan=False → 500)."""
    num = _finite(value)
    if num is None:
        raise ValueError(f"{what} must be a finite number")
    if abs(num) > MAX_COORD:
        raise ValueError(f"{what} out of range")
    return round(num, 2)


def variant_index(placement_id: str, count: Any) -> int:
    """WHICH active variant a placement with NO authored index shows:
    ``md5(placement_id)[:8] mod count``.

    The world-prop counterpart of ``props.scatter_variant_index`` and the same
    contract (§ B2 addendum, § A9a): the SERVER resolves the index, the
    renderers execute it — so the same rock shows the same mesh in the 3D
    client, in a smoke and after every reload.

    The placement id is the seed because it is the only stable number a
    single placement has (a scattered copy has its area seed plus its instance
    number; a hand-placed one has neither). It is drawn from the id's MD5
    rather than from ``hash()``, which is salted per process and would give
    the same rock a different mesh on every restart.

    ``count`` 0 or less has nothing to choose from and answers 0.
    """
    try:
        n = int(count)
    except (TypeError, ValueError):
        return 0
    if n <= 0:
        return 0
    digest = hashlib.md5(str(placement_id or "").encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % n


def resolved_variant(placement_id: str, stored: Any, count: Any) -> int:
    """WHICH published position a placement really shows — THE ONE RULE.

    Every consumer of a world prop asks the same question and must get the
    same number: the payload row (which mesh URL travels), the ground box
    (which size keeps the scatter out) and the editor listing (what the
    variant picker says "Auto" resolves to). It lived inline in two places
    until 2026-08-24; one formula in two bodies is one formula that drifts.

    The rule: an AUTHORED index wins (``placement.variant``), otherwise the
    hash of :func:`variant_index` picks. Either way the answer wraps MODULO
    ``count`` and is never clamped — an admin switching a mesh off moves every
    position below it, and a stored index must not make a placement vanish.
    A stored value that is not a number at all falls back to the formula: the
    sanitizer refuses junk on the way in, so this is the last line for a row
    that predates it or was written past it.

    ``count`` 0 or less has nothing to choose from and answers 0.
    """
    try:
        n = int(count)
    except (TypeError, ValueError):
        return 0
    if n <= 0:
        return 0
    if stored is None:
        return variant_index(placement_id, n)
    try:
        idx = int(stored)
    except (TypeError, ValueError):
        return variant_index(placement_id, n)
    # Python's modulo answers non-negative for a positive divisor, so a
    # negative index that slipped past the sanitizer still lands in the list.
    return idx % n


def sanitize_world_prop(raw: Any) -> Dict[str, Any]:
    """Whitelist + coerce one placement; raises ValueError on junk.

    ``prop_id`` must name a prop this world HAS — a dangling reference is an
    authoring mistake worth a 400, not a row that renders nothing forever.
    ``variant`` is optional: absent (or ``null``) means "let the formula
    decide" (:func:`variant_index`), a number means "this mesh, always".
    ``blocks`` is optional: absent (or ``null``) inherits the prop library's
    ``blocks`` flag, ``true`` / ``false`` overrides it per placement, and any
    other value raises ``ValueError``.
    """
    from app.core import props as prop_store
    if not isinstance(raw, dict):
        raise ValueError("world prop must be an object")
    prop_id = prop_store.safe_prop_id(str(raw.get("prop_id") or ""))
    if not prop_id or not prop_store.read_sidecar(prop_id):
        raise ValueError(f"unknown prop: {raw.get('prop_id')!r}")
    blocks = raw.get("blocks")
    if blocks is not None and not isinstance(blocks, bool):
        raise ValueError("blocks must be true, false or null")
    shelter = raw.get("shelter")
    if shelter is not None and not isinstance(shelter, bool):
        raise ValueError("shelter must be true, false or null")
    placement_id = str(raw.get("id") or "").strip() or f"wp_{secrets.token_hex(4)}"
    yaw = round((_finite(raw.get("yaw_deg")) or 0.0) % 360, 1)
    if yaw >= 360.0:
        # 359.96 rounds up to a full turn — which is 0, never 360.
        yaw = 0.0
    offset = _finite(raw.get("offset_y")) or 0.0
    out: Dict[str, Any] = {
        "id": placement_id,
        "prop_id": prop_id,
        "x": _coord(raw.get("x"), "x"),
        "z": _coord(raw.get("z"), "z"),
        # A full turn is the same turn: the yaw wraps instead of being
        # refused, so a chip that keeps adding 15° never runs into a 400.
        "yaw_deg": yaw,
        # Clamped rather than refused — a lift is a knob, not a form.
        "offset_y": round(min(max(offset, -MAX_OFFSET_Y), MAX_OFFSET_Y), 3),
        "variant": None,
        "blocks": blocks,
        "shelter": shelter,
    }
    variant = raw.get("variant")
    if variant is not None and f"{variant}".strip() != "":
        try:
            idx = int(variant)
        except (TypeError, ValueError):
            raise ValueError("variant must be an integer index")
        if idx < 0:
            raise ValueError("variant must be an integer index")
        out["variant"] = idx
    # A backdrop building's signs and lit windows (Paket 5). Absent = whatever
    # is stored stays (an editor that moves the row knows nothing of them).
    if "building" in raw:
        from app.core.building_props import clean_placement
        out["building"] = clean_placement(raw["building"])
    # This placement's own motion (Paket 6): null = the prop's, absent = keep.
    if "motion" in raw:
        from app.core import small_motion
        out["motion"] = small_motion.clean_placement(raw["motion"])
    return out


def _kept_json(entry: Dict[str, Any], key: str) -> Tuple[Optional[str], int]:
    """(stored text, 1 = write it / 0 = keep what is stored)."""
    value = entry.get(key)
    return (json.dumps(value, sort_keys=True) if value else None), int(key in entry)


def _row(r: Any) -> Dict[str, Any]:
    row = _plain_row(r)
    if r[9]:
        row["building"] = json.loads(r[9])
    if r[10]:  # …and one with a small motion of its own
        row["motion"] = json.loads(r[10])
    return row


def _plain_row(r: Any) -> Dict[str, Any]:
    return {"id": r[0], "prop_id": r[1],
            "x": float(r[2]), "z": float(r[3]),
            "yaw_deg": float(r[4] or 0.0), "offset_y": float(r[5] or 0.0),
            "variant": None if r[6] is None else int(r[6]),
            "blocks": None if r[7] is None else bool(r[7]),
            "shelter": None if r[8] is None else bool(r[8])}


def list_world_props() -> List[Dict[str, Any]]:
    """Every placement in authoring order (rowid = insert order, which an
    update keeps)."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, prop_id, x, z, yaw_deg, offset_y, variant, blocks, shelter, building, motion "
        "FROM world_props ORDER BY created_at ASC, rowid ASC").fetchall()
    return [_row(r) for r in rows]


def count_world_props() -> int:
    """How many placements the world carries — the number behind the cap and
    behind the editor's badge, without reading the rows."""
    conn = get_connection()
    row = conn.execute("SELECT COUNT(*) FROM world_props").fetchone()
    return int(row[0] if row else 0)


def world_prop_origin(placement_id: str) -> str:
    """``"play"`` for a placement play itself created, else "" (``core.play_origin``). Kept out of the rows of
    :func:`list_world_props`: they go to clients and packs, which must not see it."""
    row = get_connection().execute("SELECT origin FROM world_props WHERE id=?", (placement_id,)).fetchone()
    return str(row[0] or "") if row else ""


def save_world_prop(raw: Any, must_exist: bool = False, *, origin: str = "") -> Dict[str, Any]:
    """Create (no ``id``) or replace (with ``id``) one placement; returns the
    sanitized entry. Raises ValueError when it is not usable — including the
    cap, which is checked on CREATE only: moving or re-aiming an existing
    placement must stay possible in a world that is already at the ceiling.

    ``must_exist`` is the singular PUT's rule, spelled exactly as its terrain
    twin (:func:`app.models.terrain.save_area`): the WRITE refuses — an
    ``UPDATE`` matching no row raises ``core.bulk_edit.GoneError`` — so a stale
    PUT racing a DELETE cannot bring a removed placement back. It skips the cap
    for the same reason the existing-row branch does: replacing costs no slot.

    ``origin`` (:func:`world_prop_origin`) is stored with a NEW placement only; an existing one keeps its own.
    """
    entry = sanitize_world_prop(raw)
    db_blocks = None if entry["blocks"] is None else int(entry["blocks"])
    db_shelter = None if entry["shelter"] is None else int(entry["shelter"])
    db_building, has_building = _kept_json(entry, "building")
    db_motion, has_motion = _kept_json(entry, "motion")
    # Microsecond resolution, because this stamp is the batch save's version
    # token (:func:`world_prop_stamps`) — see ``terrain._edit_stamp``.
    now = utc_now_iso("microseconds")
    with transaction() as conn:
        if must_exist:
            cur = conn.execute(
                "UPDATE world_props SET prop_id=?, x=?, z=?, yaw_deg=?, "
                "offset_y=?, variant=?, blocks=?, shelter=?, "
                "building=CASE WHEN ? THEN ? ELSE building END, "
                "motion=CASE WHEN ? THEN ? ELSE motion END, updated_at=? WHERE id=?",
                (entry["prop_id"], entry["x"], entry["z"], entry["yaw_deg"],
                 entry["offset_y"], entry["variant"], db_blocks, db_shelter,
                 has_building, db_building, has_motion, db_motion, now,
                 entry["id"]))
            if not cur.rowcount:
                from app.core.bulk_edit import GoneError
                raise GoneError("world prop")
        else:
            row = conn.execute("SELECT 1 FROM world_props WHERE id=?",
                               (entry["id"],)).fetchone()
            if row is None:
                n = conn.execute("SELECT COUNT(*) FROM world_props").fetchone()[0]
                if int(n) >= MAX_WORLD_PROPS:
                    raise ValueError(
                        f"at most {MAX_WORLD_PROPS} world props per world")
            conn.execute(
                "INSERT INTO world_props (id, prop_id, x, z, yaw_deg, offset_y, "
                "variant, blocks, shelter, building, motion, origin, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET prop_id=excluded.prop_id, "
                "x=excluded.x, z=excluded.z, yaw_deg=excluded.yaw_deg, "
                "offset_y=excluded.offset_y, variant=excluded.variant, "
                "blocks=excluded.blocks, shelter=excluded.shelter, "
                "building=CASE WHEN ? THEN excluded.building ELSE world_props.building END, "
                "motion=CASE WHEN ? THEN excluded.motion ELSE world_props.motion END, "
                "updated_at=excluded.updated_at",
                (entry["id"], entry["prop_id"], entry["x"], entry["z"],
                 entry["yaw_deg"], entry["offset_y"], entry["variant"],
                 db_blocks, db_shelter, db_building, db_motion, origin, now, now, has_building, has_motion))
    _bump_world_props_generation()
    return entry


def delete_world_prop(placement_id: str) -> bool:
    """Remove one placement; False when there was nothing to delete."""
    with transaction() as conn:
        cur = conn.execute("DELETE FROM world_props WHERE id=?",
                           ((placement_id or "").strip(),))
        deleted = cur.rowcount > 0
    if deleted:
        _bump_world_props_generation()
    return deleted


def world_prop_stamps() -> Dict[str, str]:
    """``{id: updated_at}`` of every stored placement — the version tokens the
    batch save checks against (``core.bulk_edit``).

    Kept out of :func:`list_world_props` like its two twins
    (``terrain.area_stamps``): the rows are what :func:`world_props_sig`
    hashes, and a re-save that moves no prop must not move the signature.
    """
    conn = get_connection()
    return {r[0]: str(r[1] or "")
            for r in conn.execute(
                "SELECT id, updated_at FROM world_props").fetchall()}


def save_world_props_bulk(upserts: Any, deletes: Any) -> Dict[str, Any]:
    """Write a whole placement edit — many props, one transaction.

    The batch half of :func:`save_world_prop` / :func:`delete_world_prop`.
    The finished payload is invalidated once after the transaction. The cap
    is checked against the world the batch LEAVES BEHIND, so a batch
    that deletes ten props and places ten new ones fits even at the ceiling —
    which the per-object route could never do, since its deletes and its
    creates were separate requests in an order nobody controlled.

    Refusals are per object and never fail the request (``core.bulk_edit``).
    Returns ``{"saved": [{"temp_id", "world_prop"}], "deleted": [id],
    "rejected": [...]}``.
    """
    from app.core.bulk_edit import plan_batch
    prepared, delete_ids, rejected = plan_batch(
        upserts, deletes, world_prop_stamps(), sanitize_world_prop)
    now = utc_now_iso("microseconds")
    saved: List[Dict[str, Any]] = []
    with transaction() as conn:
        for placement_id in delete_ids:
            conn.execute("DELETE FROM world_props WHERE id=?", (placement_id,))
        room = MAX_WORLD_PROPS - int(
            conn.execute("SELECT COUNT(*) FROM world_props").fetchone()[0])
        for entry in prepared:
            if entry["is_new"]:
                if room <= 0:
                    rejected.append(
                        {"op": "upsert", "id": "",
                         "temp_id": entry["temp_id"],
                         "reason": f"at most {MAX_WORLD_PROPS} world props "
                                   "per world"})
                    continue
                room -= 1
            prop = entry["obj"]
            db_blocks = None if prop["blocks"] is None else int(prop["blocks"])
            db_shelter = None if prop["shelter"] is None else int(prop["shelter"])
            db_building, has_building = _kept_json(prop, "building")
            db_motion, has_motion = _kept_json(prop, "motion")
            conn.execute(
                "INSERT INTO world_props (id, prop_id, x, z, yaw_deg, "
                "offset_y, variant, blocks, shelter, building, motion, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET prop_id=excluded.prop_id, "
                "x=excluded.x, z=excluded.z, yaw_deg=excluded.yaw_deg, "
                "offset_y=excluded.offset_y, variant=excluded.variant, "
                "blocks=excluded.blocks, shelter=excluded.shelter, "
                "building=CASE WHEN ? THEN excluded.building ELSE world_props.building END, "
                "motion=CASE WHEN ? THEN excluded.motion ELSE world_props.motion END, "
                "updated_at=excluded.updated_at",
                (prop["id"], prop["prop_id"], prop["x"], prop["z"],
                 prop["yaw_deg"], prop["offset_y"], prop["variant"],
                 db_blocks, db_shelter, db_building, db_motion, now, now, has_building, has_motion))
            saved.append({"temp_id": entry["temp_id"], "world_prop": prop})
    if saved or delete_ids:
        _bump_world_props_generation()
    return {"saved": saved, "deleted": delete_ids, "rejected": rejected}


def delete_world_props_of(prop_id: str) -> int:
    """Remove every placement of ONE prop and report how many went — what a
    deleted prop leaves behind. A placement whose prop is gone renders nothing
    and can never be repaired; keeping it would only keep the cap busy."""
    from app.core import props as prop_store
    pid = prop_store.safe_prop_id(prop_id)
    if not pid:
        return 0
    with transaction() as conn:
        cur = conn.execute("DELETE FROM world_props WHERE prop_id=?", (pid,))
        deleted = int(cur.rowcount or 0)
    if deleted:
        _bump_world_props_generation()
    return deleted


# ── Payload ─────────────────────────────────────────────────────────────

def _prop_facts(prop_id: str) -> Dict[str, Any]:
    """What ONE prop contributes to every placement of it (§ A9a) — out of one
    library read: the scale number and the ground sink OF EACH ACTIVE VARIANT,
    the orientation fix and their tier maps.

    ``max_list[i]`` / ``sink_list[i]`` belong to the variant at payload
    position ``i``, and the row's ``max_m`` / ``ground_offset_m`` are the
    entries of the variant that row shows — the size and the sink are the
    VARIANT's since 2026-08-25, so both belong to the mesh, not to the record.
    Two lists in one order, because a row that took its scale from one variant
    and its sink from another would float. ``measure`` is ``xyz``,
    the very scale law the scene props run on (§ B2, ``place()``), so a bench
    outside a house is the same size as the same bench inside it. The mesh's
    own extent says nothing: normalisation destroyed it.

    ``{}`` when the prop is gone or carries no mesh at all — then there is
    nothing to render and the placement is dropped from the block.
    """
    from app.core import building_props, small_motion
    from app.core import props as prop_store
    from app.core.model_store import variant_urls
    meta = prop_store.read_sidecar(prop_id)
    if not meta:
        return {}
    entries = prop_store.active_variant_tiers(prop_id)
    if not entries:
        return {}
    base = f"/assets/props/{prop_id}/model"
    maps: List[Dict[str, str]] = []
    for pos, entry in enumerate(entries):
        idx = int(entry.get("variant") or 0)
        # The primary omits variant; the route selects its effective store
        # index before computing the content version (§ B2 addendum).
        maps.append(variant_urls(base if pos == 0 else f"{base}?variant={idx}",
                                 entry.get("tiers") or [], version_for_tier=lambda t:
                                 prop_store.model_version(prop_id, t, variant=None if pos == 0 else idx)))
    # ONE scale number per published variant, in the same order as the URL maps
    # (2026-08-24): a variant may override the prop's dims, and a placement
    # that shows the sapling variant must be scaled to the sapling. The
    # library resolved override-or-inherit when it built the entries.
    max_list = [round(max(_finite(entry.get("dims", {}).get(k)) or 0.0
                          for k in ("width_m", "height_m", "depth_m")) or 1.0, 3)
                for entry in entries]
    # …and ONE sink per published variant, in the same order (2026-08-25): how
    # deep the VARIANT stands in the ground, wherever it stands. The client
    # seats a world prop itself (`heightAt(x, z) + offset_y`), so this is the
    # third term of that sum and travels with the row — of the variant the row
    # really draws, exactly like its scale.
    sink_list = [_finite(entry.get("ground_offset_m")) or 0.0
                 for entry in entries]
    return {
        "name": str(meta.get("name") or prop_id),
        "max_list": max_list,
        "variant_maps": maps,
        "entries": entries,
        "bbox": meta.get("bbox"),
        "rotations": [prop_store.file_areas(prop_store.model_path(
            prop_id, variant=e["variant"]))["rotation"] for e in entries],
        "sink_list": sink_list,
        "shelter": bool(meta.get(prop_store.SHELTER_KEY)),
        "building": building_props.of_meta(meta),
        "motion": meta.get(small_motion.KEY),
    }


def _cached_payload():
    global _payload_cache
    from app.core.db import get_db_path
    from app.core.scene_recipe import prop_lib_token, season_token
    from app.core import facade_signs
    key = (str(get_db_path()), world_props_generation(), prop_lib_token(), season_token(), facade_signs.token())
    with _payload_lock:
        if _payload_cache[0] != key:
            rows = _build_payload_rows()
            basis = json.dumps(rows, sort_keys=True, default=str)
            sig = hashlib.md5(basis.encode()).hexdigest()[:10]
            _payload_cache = (key, rows, sig)
        return _payload_cache


def payload_snapshot() -> Tuple[List[Dict[str, Any]], str]:
    """Copy the finished rows and their matching cached signature together.

    For callers that may change what they get (the editor route). A caller
    that only serializes the rows uses ``payload_shared`` and skips the
    deep copy.
    """
    _, rows, sig = _cached_payload()
    return deepcopy(rows), sig


def payload_shared() -> Tuple[List[Dict[str, Any]], str]:
    """The cached finished rows WITHOUT a copy, plus their signature.

    READ-ONLY: the list and its dicts are the cache itself and are shared by
    every caller until the next generation; they exist for serializers (the
    worldmap poll encodes them and lets go). Anyone who wants to change a row
    takes ``payload_snapshot`` instead.
    """
    _, rows, sig = _cached_payload()
    return rows, sig


def payload_rows() -> List[Dict[str, Any]]:
    """Return independent copies of the cached finished placements."""
    return payload_snapshot()[0]


def _build_payload_rows() -> List[Dict[str, Any]]:
    """The ``world_props`` block of the worldmap payload (§ A9a) — one row per
    RENDERABLE placement, unfiltered by fog or knowledge (deco is always
    visible).

    Placements whose prop is gone or has no mesh are DROPPED: a row with no
    model is a hole in every renderer's loop, and the editor's own list
    (``GET /world/world-props``) is where a dangling placement shows up as
    something to fix.

    Facts about the PROP (scale, orientation fix, tier maps) are derived here
    instead of being frozen into the DB, exactly like the scatter entries
    next door (``terrain.with_scatter_props``): a corrected size or a newly
    generated low mesh reaches a client on the next poll. One library read per
    DISTINCT prop, however many placements name it.
    """
    cache: Dict[str, Dict[str, Any]] = {}
    out: List[Dict[str, Any]] = []
    from app.core import facade_signs
    for row in [*list_world_props(), *facade_signs.derived_rows()]:
        pid = row["prop_id"]
        if pid not in cache:
            cache[pid] = _prop_facts(pid)
        facts = cache[pid]
        if not facts:
            continue
        maps: List[Dict[str, str]] = facts["variant_maps"]
        # THE ONE rule (:func:`resolved_variant`) — authored index or hash,
        # wrapped modulo the published count.
        idx = resolved_variant(row["id"], row["variant"], len(maps))
        spec: Dict[str, Any] = {
            "id": row["id"],
            "prop_id": pid,
            "name": facts["name"],
            "x": row["x"], "z": row["z"],
            "yaw_deg": row["yaw_deg"],
            "offset_y": row["offset_y"],
            # The scale of the variant THIS row shows (2026-08-24) — same
            # index, same list, so a placement can never be scaled to a mesh
            # it is not drawing.
            "max_m": facts["max_list"][idx],
            "measure": "xyz",
            "fix_euler": {a: _finite(facts["rotations"][idx].get(a)) or 0.0
                          for a in ("x", "y", "z")},
            # The PRIMARY variant's tier map — unchanged for every prop that
            # has one variant, which is every prop until an admin adds a
            # second one.
            "variants": maps[0],
        }
        from app.core import small_motion
        from app.core.room_recipe import compose_prop_light
        entry = facts["entries"][idx]
        dims = entry.get("dims") or {}
        light = compose_prop_light(
            entry.get("light"), bbox=facts["bbox"],
            rotation=facts["rotations"][idx],
            dims=[_finite(dims.get(k)) or 1.0 for k in
                  ("width_m", "depth_m", "height_m")],
            placement_yaw=row["yaw_deg"])
        if light:
            spec["light"] = light
        # Paket 6: a screen, hologram or effect, else the placement's or the prop's motion.
        motion = small_motion.payload(entry.get("motion"), facts.get("motion"), row.get("motion"), row["id"],
                                      _finite(dims.get("height_m")) or 1.0)
        if motion:
            spec["motion"] = motion
        from app.core import props as prop_store
        from app.core.model_water import compose_regions, read_water
        mp = prop_store.model_path(pid, variant=entry["variant"])
        water = compose_regions(read_water(mp, facts["rotations"][idx]), {
            **spec, "anchor": [row["x"], row["z"]],
            "bottom_y": row["offset_y"] + facts["sink_list"][idx]})
        if water:
            spec["water"] = water
        # Only a prop that really HAS more than one variant says so: a
        # one-element list beside an identical `variants` map would be the
        # same fact twice in every payload of every world.
        if len(maps) > 1:
            spec["model_variants"] = maps
            spec["variant"] = idx
        # The sink of the variant THIS row shows, and only when it is not the
        # default 0.0 (the payload law of the scatter entries next door):
        # absent = stands on the ground. `offset_y` above stays the
        # per-placement trim.
        if facts["sink_list"][idx]:
            spec["ground_offset_m"] = facts["sink_list"][idx]
        # A rain shelter (Paket 4) says so — the placement's override first,
        # else the library's flag; absent = no shelter (the payload law).
        if (facts.get("shelter") if row.get("shelter") is None else row["shelter"]):
            spec["shelter"] = True
        # A sign on a facade (Paket 5): it stands on the ground of its
        # BUILDING, not on the ground below the wall it hangs on.
        if row.get("attached"):
            spec["base"] = row["base"]
            spec["attached"] = row["attached"]
        # A backdrop building (Paket 5): what a client needs beside the model.
        if facts.get("building"):
            from app.core import building_props
            built = facts["building"]
            spec["building"] = {"kind": built["spec"]["kind"], "storeys": building_props.storeys_of(built["spec"]),
                                "state": built["state"]}
            glow = building_props.glow_of(built["spec"], (row.get("building") or {}).get("window_glow"), row["id"])
            if glow:
                spec["window_glow"] = glow
        out.append(spec)
    return out


#: How much clear ground a placed prop keeps around its own edges, in metres —
#: added to BOTH half-extents of every box. A bench whose slats end exactly
#: where the grass begins reads as a bench in a hedge; a hand's width of bare
#: ground around it reads as a bench. It is deliberately ONE number for every
#: prop: a per-prop margin would be a second size dial next to the real dims,
#: authored nowhere and explainable to nobody.
PROP_BOX_MARGIN_M = 0.25


def prop_boxes() -> List[Dict[str, Any]]:
    """The GROUND BOX of every placed prop — what the scatter must not stand
    in (§ A9b, user finding 2026-08-23).

    A landmark rock, a signpost, a bench in the wilderness is placed by hand at
    one point, and until now the scatter grew straight through it: the sampler
    knew placed LOCATIONS (``scatter.ScatterFootprint``) and nothing else. One
    row per placement, and the renderers turn it into the very same footprint
    shape a location contributes — no new rule in the sampler, only a new
    source.

    One row is ``{id, x, z, yaw_deg, half_w, half_d}``: the placement's own
    anchor and turn, plus half the REAL width and depth of the VARIANT this
    placement shows (``props.prop_ground_extent``, resolved through the same
    :func:`resolved_variant` the payload row runs on) with
    :data:`PROP_BOX_MARGIN_M` on top. A variant may override the prop's dims
    (2026-08-24), and the ground a placement keeps clear is the ground its own
    mesh covers — the sapling variant of a pine claims less than the grown one.
    The half-extents run along the PROP's axes, so the box is a rotated
    rectangle and the consumers map its four corners through the one § A1.1
    transform.

    TWO KINDS OF PLACEMENT ARE LEFT OUT:

    * one whose prop this world has no record for — it has no size and renders
      nothing, so there is no box to keep clear. A prop that HAS a record but
      no mesh yet does get its box: the author placed it, and the ground it
      will stand on is already spoken for.
    * one standing inside a placed location's boundary — that outline already
      excludes the scatter over its whole area (``boundary_contains``), and a
      second, smaller shape inside it would be the same answer twice in every
      payload of every world.

    Scattered copies are never in here. Only what somebody placed by hand is
    "placed": every area's instances, its own and its neighbours', are sampled
    around these boxes.
    """
    from app.core.props import active_variant_tiers, prop_ground_extent
    from app.core.world_geometry import boundary_contains
    from app.models.world import list_locations

    rows = list_world_props()
    if not rows:
        return []
    locations = list_locations()
    # Per prop: the store indices it publishes (in payload position order) and
    # the primary extent. A prop with a record but NO mesh publishes nothing
    # and keeps its ground clear at the primary size — the author placed it,
    # and the mesh is what is still missing, not the claim on the ground.
    published: Dict[str, List[int]] = {}
    extents: Dict[Tuple[str, Optional[int]], Dict[str, float]] = {}
    out: List[Dict[str, Any]] = []
    for row in rows:
        pid = row["prop_id"]
        if pid not in published:
            published[pid] = [int(e.get("variant") or 0)
                              for e in active_variant_tiers(pid)]
        store = published[pid]
        if store:
            # Same one rule as the payload row, so a box can never belong to a
            # mesh the placement is not drawing (:func:`resolved_variant`).
            pos = resolved_variant(row["id"], row["variant"], len(store))
            variant: Optional[int] = store[pos]
        else:
            variant = None
        if (pid, variant) not in extents:
            extents[(pid, variant)] = prop_ground_extent(pid, variant)
        dims = extents[(pid, variant)]
        if not dims:
            continue
        x = row["x"]
        z = row["z"]
        if any(boundary_contains(loc, x, z) for loc in locations):
            continue
        out.append({
            "id": row["id"],
            "x": x,
            "z": z,
            "yaw_deg": row["yaw_deg"],
            "half_w": round(dims["width_m"] / 2 + PROP_BOX_MARGIN_M, 3),
            "half_d": round(dims["depth_m"] / 2 + PROP_BOX_MARGIN_M, 3),
        })
    return out


def world_props_sig(rows: Optional[List[Dict[str, Any]]] = None) -> str:
    """10-char signature over the FINISHED block — bumps whenever a placement
    moves, a prop is re-sized or a new mesh lands, and never otherwise.

    Hashed over the emitted rows rather than over the table, because the rows
    carry the derived half too: a low mesh generated in the background changes
    no DB row and still has to reach a running client.
    """
    if rows is None:
        return _cached_payload()[2]
    basis = json.dumps(rows,
                       sort_keys=True, default=str)
    return hashlib.md5(basis.encode()).hexdigest()[:10]
