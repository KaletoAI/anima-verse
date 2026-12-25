"""Catalog editor routes — the two finite render-key axes.

`pose` and `expression` are the ONLY keys under which image variants are
cached and animation clips are resolved (plan-pose-katalog.md). Each axis has
TWO layers (``pose_catalog.STORES``): the curated, tracked JSON file
(``shared/templates/<axis>/<axis>_catalog.json``, ``pose_catalog.catalog_path``)
and the world's own layer in its ``world.db``, which overrides the file per
key and holds what must never be committed. This router is the write surface
behind the Poses admin tab: edit entries in either layer, approve/dismiss the
candidates the resolver recorded for free text it could not absorb, and clear
the rendered expression images after a prompt edit (the image cache is keyed
by the catalog KEY, so an edited prompt does not invalidate anything by
itself).

The pose axis carries a second, much smaller vocabulary in the same two
layers: the PLACE TYPES (``groups``) a marker speaks, edited through
``GET``/``PUT /poses/groups``. Every pose names exactly one of them.

Free text never creates an entry any more — the catalog grows only through the
approval flow here. The animation vocabulary is NOT hardcoded either: it is
whatever clips the world currently ships.
"""
import re
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi import Path as PathParam

from app.core import expression_pose_maps as epm
from app.core import pose_catalog
from app.core import pose_scene as _pose_scene
from app.core.auth_dependency import require_admin
from app.core.pose_catalog_edit import (
    CatalogEditError, after_write, alias_owner, catalog_txn, read_store,
    require_free_aliases, store_of, validate_group, validate_key,
    validate_synonyms, write_store,
)
from app.core.log import get_logger

# Compatibility for existing smoke imports; implementation lives in core.
_alias_owner = alias_owner

logger = get_logger(__name__)

router = APIRouter(prefix="/poses", tags=["poses"])
DEFAULT_ANIMATION_VARIANTS = 3
_TASK_ID_PATTERN = r"^task_[0-9a-f]+$"


@router.get("/expression-sets")
def list_expression_sets(_: Dict[str, Any] = Depends(require_admin)):
    from app.core.expression_sets import sets_payload
    from app.core.lora_library import entries
    # Every library LoRA with the backends that have it: a set is not bound
    # to a backend, the character's routing decides where it renders.
    loras = sorted(({"name": e.get("lora", ""), "backends": list(e.get("backends") or [])}
                    for e in entries() if e.get("lora")), key=lambda o: o["name"].lower())
    return {"sets": sets_payload(), "lora_options": loras}


@router.put("/expression-sets/{set_id}")
async def put_expression_set(set_id: str, request: Request,
                             _: Dict[str, Any] = Depends(require_admin)):
    import asyncio
    from app.core.expression_sets import replace_set
    body = await request.json()
    try:
        await asyncio.to_thread(replace_set, set_id, body, store=body.get("store", "world"))
    except CatalogEditError as exc:
        raise HTTPException(exc.status, exc.detail) from exc
    return {"status": "success", "set_id": set_id}


@router.post("/expression-sets/{set_id}/import")
async def import_expression_set_entries(set_id: str, request: Request,
                                        _: Dict[str, Any] = Depends(require_admin)):
    """Bulk-create expressions from pasted ``Label | prompt`` lines."""
    import asyncio
    from app.core.expression_sets import import_entries
    body = await request.json()
    try:
        result = await asyncio.to_thread(import_entries, set_id, str((body or {}).get("text") or ""))
    except CatalogEditError as exc:
        raise HTTPException(exc.status, exc.detail) from exc
    return {"status": "success", "set_id": set_id, **result}


@router.delete("/expression-sets/{set_id}")
def remove_expression_set(set_id: str, store: str = "world",
                          _: Dict[str, Any] = Depends(require_admin)):
    from app.core.expression_sets import delete_set
    try:
        delete_set(set_id, store=store)
    except CatalogEditError as exc:
        raise HTTPException(exc.status, exc.detail) from exc
    return {"status": "success", "set_id": set_id}


def _axis(axis: str) -> str:
    """Validated axis. An unknown value is a client error, never a 500 — the
    catalog helpers raise KeyError on anything but the two known axes."""
    value = (axis or "").strip().lower()
    if value not in pose_catalog.AXES:
        raise HTTPException(status_code=400, detail="unknown axis")
    return value


def _validated_store(raw: Any, fallback: str) -> str:
    """The store a write should target."""
    value = str(raw or "").strip().lower() or fallback
    if value not in pose_catalog.STORES:
        raise HTTPException(
            status_code=400,
            detail=f"store must be one of {', '.join(pose_catalog.STORES)}")
    return value


def _participants(raw: Any) -> int:
    """How many people a pose takes: 1 (solo, the default) up to
    ``pose_catalog.MAX_PARTICIPANTS`` — one clip role each."""
    if raw is None or raw == "":
        return 1
    top = pose_catalog.MAX_PARTICIPANTS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if isinstance(raw, bool) or not 1 <= value <= top:
        raise HTTPException(status_code=400, detail=f"participants must be 1..{top}")
    return value


def _places(raw: Any, participants: int) -> int:
    """Marker slots a multi-person pose consumes — 1 up to one per
    participant, and it must be SAID.

    There is no sensible default: two bodies 6 cm apart fit on one slot, two
    dancers sweeping the floor need two, and the difference is not something
    the server can guess. A silent fallback to 2 is how every pair pose in the
    catalog came to claim two slots, which made a bed marker of capacity 1
    refuse a pose whose figures lie 19 cm apart. The editor shows the clip's
    measured distance beside the field so the choice is informed.
    """
    if raw is None or raw == "":
        raise HTTPException(
            status_code=400,
            detail=f"places is required for a multi-person pose (1..{participants})")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if isinstance(raw, bool) or not 1 <= value <= participants:
        raise HTTPException(status_code=400, detail=f"places must be 1..{participants}")
    return value


def _set_participants(entry: Dict[str, Any], participants: int, body: Any, *,
                      require_places: bool) -> None:
    """Write ``participants`` and the fields only a multi-person pose has.
    A solo pose stores none of them (1 is the default) — leaving the group
    fields behind would be a stray the catalog reports. ``require_places``:
    a create or approval must SAY the slot count; an update keeps the stored
    one when the body leaves it out (clamped to the new head count)."""
    if participants == 1:
        for field in ("participants", "places", "yaw_offset", "lead_role"):
            entry.pop(field, None)
        return
    entry["participants"] = participants
    # A lead role the new head count no longer has goes (lead_role_of falls
    # back to role "a").
    if entry.get("lead_role") not in (None, *pose_catalog.ROLES[:participants]):
        entry.pop("lead_role", None)
    if require_places or "places" in body:
        entry["places"] = _places(body.get("places"), participants)
    else:
        entry["places"] = min(participants, int(entry.get("places") or participants))
    if require_places or "yaw_offset" in body:
        entry["yaw_offset"] = _yaw_offset(body.get("yaw_offset"))


def _finale_animation(raw: Any) -> str:
    """A pose's optional closing clip kind — "" clears it. The catalog check
    (``validate_catalog``) reports a kind of the wrong shape; a missing file
    simply offers no finale."""
    if raw is not None and not isinstance(raw, str):
        raise HTTPException(status_code=400, detail="finale_animation must be a clip kind")
    value = (raw or "").strip().lower()
    if len(value) > 120 or any(c in value for c in "/\\"):
        raise HTTPException(status_code=400, detail="finale_animation must be a clip kind")
    return value


def _lead_role(raw: Any, participants: int) -> str:
    """A pose's optional lead role (``pose_catalog.lead_role_of``): one of
    the clip roles of a multi-person pose; "" clears it. A solo pose has
    none."""
    if raw is not None and not isinstance(raw, str):
        raise HTTPException(status_code=400, detail="lead_role must be a clip role")
    value = (raw or "").strip().lower()
    if value and value not in pose_catalog.ROLES[:participants if participants > 1 else 0]:
        raise HTTPException(
            status_code=400,
            detail=("lead_role is only for a multi-person pose" if participants < 2 else
                    f"lead_role must be one of {', '.join(pose_catalog.ROLES[:participants])}"))
    return value


def _requires_package(raw: Any) -> str:
    """The id of the package a pose belongs to (``pose_catalog.package_active``);
    "" = none. A package that is not installed here is fine: the pose waits
    for it."""
    if raw is not None and not isinstance(raw, str):
        raise HTTPException(status_code=400, detail="requires_package must be a package id")
    value = (raw or "").strip()
    if value and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
        raise HTTPException(status_code=400, detail="requires_package must be a package id")
    return value


def _follow_pose(raw: Any) -> Any:
    """A pose's optional follow pose (``pose_catalog.follow_pose_for``): a
    pose key, or ``{a, b, …}`` per clip role of a multi-person pose; ""
    clears it. Whether the keys name solo poses, and whether the pose has
    those roles, is the catalog check's (``validate_catalog``)."""
    if isinstance(raw, dict):
        if set(raw) - set(pose_catalog.ROLES) or any(v is not None and not isinstance(v, str) for v in raw.values()):
            raise HTTPException(status_code=400, detail="follow_pose must be a pose key or {a, b, …}")
    elif raw is not None and not isinstance(raw, str):
        raise HTTPException(status_code=400, detail="follow_pose must be a pose key or {a, b, …}")
    return pose_catalog.normalize_follow(raw)


def _yaw_offset(raw: Any) -> float:
    """Degrees the pair clip's frame turns against the marker facing."""
    try:
        return float(raw or 0.0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="yaw_offset must be a number")


# ── Place types: the vocabulary a marker speaks ──────────────────────────
# Registered BEFORE the /{key} routes on purpose — FastAPI matches in
# declaration order, so a later `/groups` would be swallowed by `PUT /{key}`.

def _normalize_group(raw: Any) -> Dict[str, Any]:
    """One place type as it is stored: a label, the root drop as a fraction of
    the figure height (clamped to 0..1), the pose a click on such a marker
    sets, and whether the group's poses need a marker at all. The layer it
    goes to (``store``) is read by the caller, never stored in the document.

    ``needs_place`` defaults to True — a place type normally demands a
    marker; only a body shape one can strike anywhere (standing, kneeling)
    says otherwise.
    """
    raw = raw if isinstance(raw, dict) else {}
    try:
        drop = round(max(0.0, min(1.0, float(raw.get("root_drop") or 0.0))), 3)
    except (TypeError, ValueError):
        drop = 0.0
    group = {"label": str(raw.get("label") or "").strip(),
             "root_drop": drop,
             "default": str(raw.get("default") or "").strip().lower(),
             "needs_place": bool(raw.get("needs_place", True))}
    # The follow pose of the group's poses (pose_catalog.follow_pose_for),
    # stored only when there is one.
    follow = str(raw.get("follow") or "").strip().lower()
    if follow:
        group["follow"] = follow
    return group


def _groups_problems(groups: Dict[str, Any], entries: Dict[str, Any]) -> List[str]:
    """Why a groups block may NOT be written: a group still named by a pose
    is missing, or a default is not a pose of its own group.

    A group with NO poses may carry an empty default — a place type has to
    exist before any pose can name it (``validate_group`` rejects an unknown one), so
    demanding a default from the start would make the block unable to grow.

    A group with ``needs_place: false`` is checked the same way: its poses
    still need a default, they just never get a marker.
    """
    problems: List[str] = []
    for key, entry in entries.items():
        g = str(entry.get("group") or "")
        if g and g not in groups:
            problems.append(f"place type '{g}' is still used by '{key}'")
    for g, spec in groups.items():
        d = spec.get("default", "")
        if not d and not any(str(e.get("group") or "") == g for e in entries.values()):
            continue
        if d not in entries or str(entries[d].get("group") or "") != g:
            problems.append(f"place type '{g}': default '{d}' is not a pose of this group")
    return problems


@router.get("/groups")
def list_groups(_: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """All place types, keyed by group id."""
    return {"groups": pose_catalog.get_groups()}


@router.put("/groups")
async def put_groups(request: Request,
                     _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Replaces the whole place-type block."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_put_groups_sync, body)


def _put_groups_sync(body: Any) -> Dict[str, Any]:
    """The blocking body of ``put_groups`` — runs in the threadpool.

    The EFFECTIVE block is replaced as a whole, so it is checked as a whole:
    dropping a type some pose still names, or pointing a default at a pose of
    another group, would leave the catalog invalid the moment it is written.
    Every group says which layer it goes to (``store``, default ``shared``):
    the world groups become the world layer as a whole; the shared file gets
    the shared groups — and keeps, untouched, its own version of a group the
    body moved to the world, because that version is the seed the world row
    overrides and comes back once the row is dropped.
    """
    try:
        raw = (body or {}).get("groups")
        if not isinstance(raw, dict) or not raw:
            raise HTTPException(status_code=400, detail="groups missing")
        by_store: Dict[str, Dict[str, Any]] = {s: {} for s in pose_catalog.STORES}
        for key, spec in raw.items():
            k = validate_key(key)
            store = _validated_store((spec or {}).get("store") if isinstance(spec, dict)
                                     else None, "shared")
            group = _normalize_group(spec)
            if not group["label"]:
                group["label"] = k
            by_store[store][k] = group
        with catalog_txn("pose"):
            data = read_store("pose")
            old_shared = data.get("groups") if isinstance(data.get("groups"), dict) else {}
            shared_block: Dict[str, Any] = dict(by_store["shared"])
            for k in by_store["world"]:
                if k in old_shared:
                    shared_block[k] = old_shared[k]
            effective = dict(shared_block)
            effective.update(by_store["world"])
            # Checked against the EFFECTIVE entries: a world pose may name a
            # world group, and a shared pose must still find its group.
            entries = {k: e for k, e in pose_catalog.get_catalog("pose").items()}
            problems = _groups_problems(effective, entries)
            if problems:
                raise HTTPException(status_code=400, detail="; ".join(problems))
            pose_catalog.replace_world_groups(by_store["world"])
            if shared_block != old_shared:
                data["groups"] = shared_block
                write_store("pose", data)
            else:
                after_write()
        return {"status": "success", "groups": pose_catalog.get_groups()}
    except CatalogEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e


def _entry_labels(body: Dict[str, Any]) -> Dict[str, str]:
    """Validate optional editor labels before changing a stored entry."""
    labels = {}
    for field in ("label", "label_de"):
        if field not in body:
            continue
        value = body[field]
        if not isinstance(value, str) or len(value.strip()) > 80:
            raise HTTPException(status_code=400,
                                detail=f"{field} must be a string of at most 80 characters")
        labels[field] = value.strip()
    return labels


@router.get("")
def list_entries(axis: str = Query("pose"),
                 _: Dict[str, Any] = Depends(require_admin), set_id: str = "") -> Dict[str, Any]:
    """All catalog entries of an axis + the animation kinds that have clips
    (pose only) + the integrity problems of the catalog."""
    from app.core.movement import MOVEMENT_POSES
    from app.core.pose_rename import CODE_NAMED_POSE_KEYS
    axis = _axis(axis)
    out: List[Dict[str, Any]] = []
    expression_groups = {}
    selected_members = None
    expression_shared_keys = set()
    if axis == "expression":
        from app.core.expression_sets import PACKAGE_STORE, catalog_snapshot, sets_payload
        snapshot = catalog_snapshot()
        expression_groups = sets_payload(snapshot)
        expression_shared_keys = set(read_store("expression", "shared")["entries"])
        if set_id:
            if set_id not in snapshot.sets:
                raise HTTPException(400, "Unknown expression set")
            selected_members = snapshot.sets[set_id].members
    entries = pose_catalog.get_catalog(axis)
    of_package = {}
    if axis == "expression":
        # What an active package adds lies in no store; an edit of it is saved as this world's own version.
        of_package = {key: entry for key, entry in snapshot.entries.items() if entry["_store"] == PACKAGE_STORE}
        entries = {**{key: {**entry, "synonyms": list(snapshot.entries[key]["synonyms"])} if key in snapshot.entries else entry
                      for key, entry in entries.items()},
                   **{key: {**entry, "_store": "world"} for key, entry in of_package.items()}}
    for key, entry in entries.items():
        if selected_members is not None and key not in selected_members:
            continue
        row = {
            "key": key,
            "prompt": entry.get("prompt", ""),
            "synonyms": entry.get("synonyms", []) or [],
            "animation": entry.get("animation", "") or "",
            "participants": int(entry.get("participants") or 1),
            "is_default": bool(entry.get("_default")),
            "axis": axis,
            # Which file this entry lives in. The editor writes it back where
            # it came from, and the list can show what would be committed.
            "store": entry.get("_store", "shared"),
        }
        if axis == "expression":
            row["label"] = entry.get("label") or key.replace("_", " ").title()
            row["is_default"] = any(g["default"] == key for g in expression_groups.values())
            row["renamable"] = key not in of_package
            row["resettable"] = row["store"] == "world" and key in expression_shared_keys
        row["movement"] = axis == "pose" and key in MOVEMENT_POSES
        row["deletable"] = (not row["is_default"] and not (row["movement"] and row["store"] == "shared")
                            and key not in of_package)
        if axis == "pose":
            row["label"] = entry.get("label", "")
            row["label_de"] = entry.get("label_de", "")
            row["label_de_missing"] = row["participants"] > 1 and not row["label_de"]
            # Place fields are POSE vocabulary — an expression has no place.
            # Read through the ACCESSORS, never off the entry: a solo pose has
            # no stored places/yaw_offset, and a raw `.get(..., 2)` would tell
            # the client 2 where the loader says 1.
            row["group"] = entry.get("group", "")
            row["places"] = pose_catalog.pose_places(key)
            row["yaw_offset"] = pose_catalog.pose_yaw_offset(key)
            row["finale_animation"] = entry.get("finale_animation", "")
            # What applies without an explicit field (a package's convention,
            # shape-checked); the editor shows it in place of "none".
            row["finale_auto"] = (_pose_scene.finale_kind(key)
                                  if not row["finale_animation"] else "")
            # The follow pose: the stored field, and what applies without it
            # (provider or place type) — per clip role for a multi-person pose.
            row["follow_pose"] = entry.get("follow_pose", "")
            # The stored lead role ("" = role a applies, multi-person only).
            row["lead_role"] = entry.get("lead_role", "")
            row["requires_package"] = entry.get("requires_package", "")
            row["follow_auto"] = ("" if row["follow_pose"] else
                                  pose_catalog.follow_pose_for(key) if row["participants"] == 1 else
                                  {r: pose_catalog.follow_pose_for(key, r)
                                   for r in pose_catalog.ROLES[:row["participants"]]})
            # Whether POST /poses/{key}/rename accepts this key — the editor
            # hides the button for the keys the server code names literally.
            row["renamable"] = key not in CODE_NAMED_POSE_KEYS
        out.append(row)
    out.sort(key=lambda p: p["key"])
    from app.core.animation_clips import clip_meta, pair_kinds, role_counts
    _pairs = pair_kinds() if axis == "pose" else []
    # How far apart the two figures stand at the anchor moment, per pair kind
    # — the clip's own measurement (`geometry.root_distance_m`). The editor
    # shows it beside the slot count so nobody has to guess how much room a
    # pair takes: 0.06 m is one body on top of another, 0.63 m is arm's
    # length. It is a MEASUREMENT, not the answer — a dance sweeps far more
    # floor than the distance between its dancers.
    _spans: Dict[str, float] = {}
    for _k in _pairs:
        _g = (clip_meta(_k) or {}).get("geometry") or {}
        _d = _g.get("root_distance_m")
        if isinstance(_d, (int, float)):
            _spans[_k] = round(float(_d), 3)
    return {
        "entries": out,
        "kinds": epm.available_animation_kinds() if axis == "pose" else [],
        # Kinds that exist as a PAIR clip (two halves, § A8a), and every
        # multi-person kind with its role count: a pose on such a clip takes
        # exactly that many participants.
        "pair_kinds": _pairs,
        "role_counts": role_counts() if axis == "pose" else {},
        "pair_spans": _spans,
        "groups": pose_catalog.get_groups() if axis == "pose" else expression_groups,
        "problems": pose_catalog.validate_catalog(axis),
    }


@router.post("")
async def create_entry(request: Request,
                       _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Creates a catalog entry on the given axis."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_create_entry_sync, _, body)


def _create_entry_sync(_: Dict[str, Any], body: Any) -> Dict[str, Any]:
    """The blocking body of ``create_entry`` — runs in the threadpool."""
    try:
        axis = _axis(body.get("axis") or "pose")
        if axis == "expression":
            from app.core.expression_sets import edit_entry
            key = edit_entry("create", str(body.get("key") or ""), body, set_id=str(body.get("set_id") or ""))
            return {"status": "success", "key": key, "axis": axis}
        key = validate_key(body.get("key"))
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            raise HTTPException(status_code=400, detail="prompt missing")
        animation = str(body.get("animation") or "").strip().lower()
        if axis == "pose" and not animation:
            raise HTTPException(status_code=400, detail="animation missing")
        labels = _entry_labels(body) if axis == "pose" else {}
        group = validate_group(body.get("group")) if axis == "pose" else ""
        # A new entry defaults to the TRACKED catalog; the importer of a licensed
        # clip asks for "world" so its name never reaches a committed file.
        store = _validated_store(body.get("store"), "shared")
        with catalog_txn(axis):
            data = read_store(axis, store)
            if key in pose_catalog.get_catalog(axis):
                raise HTTPException(status_code=409, detail="Entry already exists")
            synonyms = validate_synonyms(body.get("synonyms") or [])
            require_free_aliases(axis, [key] + synonyms)

            entry: Dict[str, Any] = {"prompt": prompt, "synonyms": synonyms}
            if axis == "pose":
                entry.update({field: value for field, value in labels.items() if value})
                entry["animation"] = animation
                entry["group"] = group
                _set_participants(entry, _participants(body.get("participants")), body,
                                  require_places=True)
                finale = _finale_animation(body.get("finale_animation"))
                if finale:
                    entry["finale_animation"] = finale
                follow = _follow_pose(body.get("follow_pose"))
                if follow:
                    entry["follow_pose"] = follow
                lead = _lead_role(body.get("lead_role"), int(entry.get("participants") or 1))
                if lead:
                    entry["lead_role"] = lead
                package = _requires_package(body.get("requires_package"))
                if package:
                    entry["requires_package"] = package
            data["entries"][key] = entry
            write_store(axis, data, store)
        return {"status": "success", "key": key, "axis": axis, "store": store}
    except CatalogEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e


# Fixed transition paths precede the dynamic pose-key routes.
@router.post("/transition-jobs/generate", status_code=202)
async def generate_transition(request: Request, _: Dict[str, Any] = Depends(require_admin)):
    import asyncio
    from app.core import pose_transition
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "invalid JSON body") from exc
    if not isinstance(body, dict):
        raise HTTPException(400, "body must be a JSON object")
    from app.imagegen.routing import NoRouteError
    try:
        return await asyncio.to_thread(pose_transition.submit, **body)
    except NoRouteError as exc:
        # A missing pose_transition chain is setup, not a server fault: say where to fix it.
        raise HTTPException(409, str(exc)) from exc
    except (ValueError, TypeError, pose_transition.clips.ClipLibraryError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/transition-jobs")
async def transition_jobs(limit: int = 20, _: Dict[str, Any] = Depends(require_admin)):
    import asyncio
    from app.core import pose_transition
    return {"jobs": await asyncio.to_thread(pose_transition.recent_jobs, max(1, min(limit, 100)))}


@router.get("/transition-jobs/backends")
async def transition_backends(_: Dict[str, Any] = Depends(require_admin)):
    import asyncio
    from app.imagegen.service import get_image_service
    return {"backends": await asyncio.to_thread(get_image_service().transition_backends)}


@router.get("/transition-misses")
async def transition_misses(_: Dict[str, Any] = Depends(require_admin)):
    """The switches avatars and their partners made without a bridge clip
    (``transition_misses.suggestions``) — the dialog's prefill per row."""
    import asyncio
    from app.core import transition_misses as misses
    return {"misses": await asyncio.to_thread(misses.suggestions)}


@router.post("/transition-misses/dismiss")
async def dismiss_transition_miss(request: Request, _: Dict[str, Any] = Depends(require_admin)):
    """Body ``{start_pose, target_pose, start_role?, target_role?, cset?}``:
    hides that suggestion for good; 404 when there is none."""
    import asyncio
    from app.core import transition_misses as misses
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "invalid JSON body") from exc
    fields = ("start_pose", "target_pose", "start_role", "target_role", "cset")
    if (not isinstance(body, dict) or not body.get("start_pose") or not body.get("target_pose")
            or any(not isinstance(body.get(f, ""), str) for f in fields)):
        raise HTTPException(400, "start_pose and target_pose (strings) required")
    if not await asyncio.to_thread(misses.dismiss, *(body.get(f, "") for f in fields)):
        raise HTTPException(404, "no such suggestion")
    return {"ok": True}


@router.get("/transition-jobs/affected-rule")
async def transition_affected_rule(start: str, target: str, start_role: str = '', target_role: str = '',
                                   _: Dict[str, Any] = Depends(require_admin)):
    import asyncio
    from app.core import pose_transition
    try:
        return await asyncio.to_thread(pose_transition.affected_rule, start, target, start_role, target_role)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/transition-jobs/{task_id}/candidates/{index}/clip.fbx")
def transition_candidate(task_id: str, index: int, _: Dict[str, Any] = Depends(require_admin)):
    from fastapi.responses import FileResponse
    from app.core import pose_transition
    try:
        return FileResponse(pose_transition.candidate_clip(task_id, index), media_type="application/octet-stream")
    except pose_transition.ChoiceError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.post("/transition-jobs/{task_id}/choose")
async def choose_transition(task_id: str, request: Request, _: Dict[str, Any] = Depends(require_admin)):
    import asyncio
    from app.core import pose_transition
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "invalid JSON body") from exc
    if not isinstance(body, dict) or not {"index", "kind", "expected_old_kind"} <= body.keys():
        raise HTTPException(400, "index, kind and expected_old_kind required")
    try:
        return await asyncio.to_thread(pose_transition.choose, task_id, body["index"],
                                      kind=body["kind"], expected_old_kind=body["expected_old_kind"])
    except pose_transition.ChoiceError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except (ValueError, pose_transition.clips.ClipLibraryError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/transition-jobs/{task_id}/discard")
async def discard_transition(task_id: str, _: Dict[str, Any] = Depends(require_admin)):
    import asyncio
    from app.core import pose_transition
    try:
        return await asyncio.to_thread(pose_transition.discard, task_id)
    except pose_transition.ChoiceError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.post("/transition-jobs/{task_id}/dismiss")
async def dismiss_transition(task_id: str, _: Dict[str, Any] = Depends(require_admin)):
    import asyncio
    from app.core import pose_transition
    try:
        return await asyncio.to_thread(pose_transition.dismiss, task_id)
    except pose_transition.ChoiceError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


# Fixed animation paths must precede the /{key} routes.
@router.post("/animations/generate", status_code=202)
async def generate_animation(request: Request,
                             _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Validate and enqueue a pose animation for the admin editor."""
    import asyncio
    from app.core import pose_animation

    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="body must be a JSON object")
    seed = body.get("seed")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        raise HTTPException(status_code=400, detail="seed must be an integer")
    backend = body.get("backend", "")
    if not isinstance(backend, str):
        raise HTTPException(status_code=400, detail="backend must be a string")
    variants = body.get("variants", DEFAULT_ANIMATION_VARIANTS)
    if isinstance(variants, bool) or not isinstance(variants, int):
        raise HTTPException(status_code=400, detail="variants must be an integer")
    try:
        task_id = await asyncio.to_thread(
            pose_animation.submit, body.get("mode", ""),
            key=body.get("key", ""), raw_text=body.get("raw_text", ""),
            text=body.get("text", ""), hint=body.get("hint", ""),
            seed=seed, backend=backend, variants=variants)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": task_id}


@router.get("/animations/jobs")
async def animation_jobs(request: Request,
                         _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Recent pose animation jobs for the admin editor."""
    import asyncio
    from app.core import pose_animation

    try:
        limit = int(request.query_params.get("limit", "20"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="limit must be a positive integer") from exc
    if limit < 1:
        raise HTTPException(status_code=400, detail="limit must be a positive integer")
    return {"jobs": await asyncio.to_thread(pose_animation.recent_jobs, min(limit, 100))}


@router.get("/animations/backends")
async def animation_backends(_: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """The models the generate dialog offers (the pose_animation chain)."""
    import asyncio
    from app.imagegen.service import get_image_service

    # The service singleton may build itself (availability probes): off the loop.
    from app.core import pose_animation
    backends = await asyncio.to_thread(lambda: get_image_service().animation_backends())
    # The place types a generated clip may serve — "Run all" counts only poses on these.
    return {"backends": backends, "default_variants": DEFAULT_ANIMATION_VARIANTS,
            "animatable_groups": pose_animation.animatable_groups()}


@router.get("/animations/{task_id}/candidates/{index}/clip.fbx")
def animation_candidate_clip(request: Request,
                             task_id: str = PathParam(..., pattern=_TASK_ID_PATTERN),
                             index: int = PathParam(..., ge=0, le=15),
                             _: Dict[str, Any] = Depends(require_admin)):
    """One candidate's FBX for the preview player."""
    from app.core import pose_animation
    from app.core.http_files import etag_file_response

    try:
        path = pose_animation.candidate_clip(task_id, index)
    except pose_animation.ChoiceError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    return etag_file_response(path, request, "application/octet-stream")


@router.post("/animations/{task_id}/choose")
async def choose_animation(request: Request,
                           task_id: str = PathParam(..., pattern=_TASK_ID_PATTERN),
                           _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Publish one candidate as the pose's clip and catalog entry."""
    import asyncio
    from app.core import pose_animation

    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="body must be a JSON object") from exc
    index = body.get("index") if isinstance(body, dict) else None
    if isinstance(index, bool) or not isinstance(index, int):
        raise HTTPException(status_code=400, detail="index must be an integer")
    try:
        return await asyncio.to_thread(pose_animation.choose, task_id, index)
    except pose_animation.ChoiceError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.post("/animations/{task_id}/discard")
async def discard_animation(task_id: str = PathParam(..., pattern=_TASK_ID_PATTERN),
                            _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Drop every candidate of a job waiting for a choice."""
    import asyncio
    from app.core import pose_animation

    try:
        return await asyncio.to_thread(pose_animation.discard, task_id)
    except pose_animation.ChoiceError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.post("/animations/{task_id}/dismiss")
async def dismiss_animation(task_id: str = PathParam(..., pattern=_TASK_ID_PATTERN),
                            _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Remove a failed or finished job from the list."""
    import asyncio
    from app.core import pose_animation

    try:
        return await asyncio.to_thread(pose_animation.dismiss, task_id)
    except pose_animation.ChoiceError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.put("/{key}")
async def update_entry(key: str, request: Request, axis: str = Query("pose"),
                       _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Updates prompt / synonyms / animation / participants of a catalog entry."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_update_entry_sync, key, axis, _, body)


def _update_entry_sync(key: str, axis: str, _: Dict[str, Any],
                       body: Any) -> Dict[str, Any]:
    """The blocking body of ``update_entry`` — runs in the threadpool."""
    from app.core.movement import MOVEMENT_POSES
    try:
        axis = _axis(axis)
        if axis == "expression":
            from app.core.expression_sets import edit_entry
            edit_entry("update", key, body, set_id=str(body.get("set_id") or ""))
            return {"status": "success", "key": key, "axis": axis}
        key = key.strip().lower()
        labels = _entry_labels(body) if axis == "pose" else {}
        with catalog_txn(axis):
            was = store_of(axis, key)
            # An entry may MOVE between the tracked catalog and the world layer
            # — that is how an entry which must not be committed gets out of the
            # tracked file again.
            store = _validated_store(body.get("store"), was)
            data = read_store(axis, was)
            entry = data["entries"].get(key)
            if entry is None:
                raise HTTPException(status_code=404, detail="Entry not found")
            for field, value in labels.items():
                if value:
                    entry[field] = value
                else:
                    entry.pop(field, None)
            if "prompt" in body:
                entry["prompt"] = str(body["prompt"] or "").strip()
            if "synonyms" in body:
                synonyms = validate_synonyms(body["synonyms"] or [])
                # The entry's OWN key is excluded: re-saving it with the synonyms
                # it already holds must stay legal.
                require_free_aliases(axis, synonyms, exclude_key=key)
                entry["synonyms"] = synonyms
            if "animation" in body and axis == "pose":
                anim = str(body["animation"] or "").strip().lower()
                if not anim:
                    raise HTTPException(status_code=400, detail="animation missing")
                entry["animation"] = anim
            if "group" in body and axis == "pose":
                entry["group"] = validate_group(body["group"])
            if axis == "pose" and ({"participants", "places", "yaw_offset"} & set(body)):
                people = (_participants(body["participants"]) if "participants" in body
                          else int(entry.get("participants") or 1))
                # A pose that just BECAME multi-person must say its slot count.
                _set_participants(entry, people, body,
                                  require_places=int(entry.get("participants") or 1) == 1
                                  and people > 1 and "places" not in entry)
            if "finale_animation" in body and axis == "pose":
                finale = _finale_animation(body["finale_animation"])
                if finale:
                    entry["finale_animation"] = finale
                else:
                    entry.pop("finale_animation", None)
            if "follow_pose" in body and axis == "pose":
                follow = _follow_pose(body["follow_pose"])
                if follow:
                    entry["follow_pose"] = follow
                else:
                    entry.pop("follow_pose", None)
            if "lead_role" in body and axis == "pose":
                lead = _lead_role(body["lead_role"], int(entry.get("participants") or 1))
                if lead:
                    entry["lead_role"] = lead
                else:
                    entry.pop("lead_role", None)
            if "requires_package" in body and axis == "pose":
                package = _requires_package(body["requires_package"])
                if package:
                    entry["requires_package"] = package
                else:
                    entry.pop("requires_package", None)
            if store == was:
                data["entries"][key] = entry
                write_store(axis, data, store)
            else:
                # Write the new home FIRST: a crash between the two writes then
                # leaves the entry in both layers (the world layer wins, so the
                # game still sees the edited one), never in neither.
                target = read_store(axis, store)
                target["entries"][key] = entry
                write_store(axis, target, store)
                # A movement pose keeps its shipped entry (the public clip, see
                # the DELETE guard): moving it into the world makes a world COPY.
                if not (axis == "pose" and was == "shared" and key in MOVEMENT_POSES):
                    data["entries"].pop(key, None)
                    write_store(axis, data, was)
        return {"status": "success", "key": key, "axis": axis, "store": store}
    except CatalogEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e


@router.delete("/{key}")
def delete_entry(key: str, axis: str = Query("pose"),
                 _: Dict[str, Any] = Depends(require_admin), set_id: str = "") -> Dict[str, Any]:
    """Deletes a catalog entry. The ``_default`` entry is not deletable — it
    is the target every unresolvable free text falls back to."""
    try:
        axis = _axis(axis)
        if axis == "expression":
            from app.core.expression_sets import edit_entry
            edit_entry("delete", key, {}, set_id=set_id)
            return {"status": "success", "key": key, "axis": axis}
        key = key.strip().lower()
        with catalog_txn(axis):
            store = store_of(axis, key)
            data = read_store(axis, store)
            entry = data["entries"].get(key)
            if entry is None:
                raise HTTPException(status_code=404, detail="Entry not found")
            from app.core.movement import MOVEMENT_POSES
            if axis == "pose" and key in MOVEMENT_POSES and (store == "shared" or entry.get("_default")):
                raise HTTPException(status_code=400, detail="fixed movement pose")
            if entry.get("_default"):
                raise HTTPException(status_code=400,
                                    detail="the default entry cannot be deleted")
            data["entries"].pop(key, None)
            write_store(axis, data, store)
            gone = axis == "pose" and key not in pose_catalog.get_catalog(axis)
        # After the catalog transaction, like the rename route: the rule
        # cleanup takes the clip-library lock, and that lock comes BEFORE a
        # pose catalog transaction, never inside one.
        transitions_removed = 0
        if gone:
            from app.core.animation_clips import drop_transition_pose
            transitions_removed = drop_transition_pose(key)
        return {"status": "success", "key": key, "axis": axis, "store": store,
                "transitions_removed": transitions_removed}
    except CatalogEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e


@router.post("/{key}/rename")
async def rename_entry(key: str, request: Request, axis: str = Query("pose"),
                       _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Renames the KEY of a pose entry; every stored reference follows."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_rename_entry_sync, key, axis, body)


def _renamed(entries: Dict[str, Any], old: str, new: str) -> Dict[str, Any]:
    """``entries`` with ``old`` renamed to ``new`` IN PLACE of the order (the
    tracked file keeps its layout), and ``new`` dropped from the entry's own
    synonyms — a key is never its own synonym."""
    out: Dict[str, Any] = {}
    for k, entry in entries.items():
        if k == old:
            entry = dict(entry)
            if new in (entry.get("synonyms") or []):
                entry["synonyms"] = [s for s in entry["synonyms"] if s != new]
            k = new
        out[k] = entry
    return out


def _rename_entry_sync(key: str, axis: str, body: Any) -> Dict[str, Any]:
    """The blocking body of ``rename_entry`` — runs in the threadpool.

    Pose axis only. The catalog is rewritten first, inside the catalog lock:
    the entry in EVERY layer that holds it (a world row may override a shared
    entry of the same key) and every place-type default naming it, in the raw
    layer documents. The world's references follow afterwards
    (``pose_rename.rewrite_references``) — pointing them at the new key before
    it exists would be the worse order. The ``_default`` flag travels with
    the entry. The old key is NOT kept as a synonym.
    """
    try:
        from app.core import pose_rename
        axis = _axis(axis)
        if axis == "expression":
            from app.core.expression_sets import edit_entry
            new = edit_entry("rename", key, body, set_id=str(body.get("set_id") or ""))
            return {"status": "success", "old_key": key, "key": new, "axis": axis}
        if axis != "pose":
            raise HTTPException(status_code=400, detail="only pose keys can be renamed")
        old = key.strip().lower()
        new = validate_key((body or {}).get("new_key"))
        if new == old:
            raise HTTPException(status_code=400, detail="the new key is the old key")
        if old in pose_rename.CODE_NAMED_POSE_KEYS:
            raise HTTPException(
                status_code=400,
                detail=f"'{old}' is named by the server code and cannot be renamed")
        with catalog_txn(axis):
            catalog = pose_catalog.get_catalog(axis)
            if old not in catalog:
                raise HTTPException(status_code=404, detail="Entry not found")
            if new in catalog:
                raise HTTPException(status_code=409, detail="Entry already exists")
            # The entry's OWN synonyms are free for it — renaming onto one of them
            # is how a synonym becomes the key.
            require_free_aliases(axis, [new], exclude_key=old)
            stores: List[str] = []
            shared = read_store(axis, "shared")
            groups = shared.get("groups") if isinstance(shared.get("groups"), dict) else {}
            shared_changed = old in shared["entries"]
            if shared_changed:
                shared["entries"] = _renamed(shared["entries"], old, new)
                stores.append("shared")
            for spec in groups.values():
                if isinstance(spec, dict) and spec.get("default") == old:
                    spec["default"] = new
                    shared_changed = True
            world = pose_catalog.world_entries(axis)
            if old in world:
                pose_catalog.replace_world_entries(axis, _renamed(world, old, new))
                stores.append("world")
            world_groups = pose_catalog.world_groups()
            if any(g.get("default") == old for g in world_groups.values()):
                for g in world_groups.values():
                    if g.get("default") == old:
                        g["default"] = new
                pose_catalog.replace_world_groups(world_groups)
            if shared_changed:
                write_store(axis, shared, "shared")
            else:
                after_write()
        references = pose_rename.rewrite_references(old, new)
        from app.core.animation_clips import rename_transition_pose
        transitions_rewritten = rename_transition_pose(old, new)
        return {"status": "success", "old_key": old, "key": new, "axis": axis,
                "stores": stores, "references": references,
                "transitions_rewritten": transitions_rewritten}
    except CatalogEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e


# ── Candidates: free text the catalog could not absorb ───────────────────

@router.get("/candidates")
def list_candidates(axis: str = Query("pose"), status: str = Query("open"),
                    _: Dict[str, Any] = Depends(require_admin), set_id: str = "") -> Dict[str, Any]:
    """Open candidates of an axis, MOST OFTEN SEEN FIRST, most recent as the
    tie-break (user ruling 2026-09-08 — the order ``list_candidates`` already
    returns).

    On the expression axis ``count`` counts the FIRST sighting per server
    process (the resolver memoizes there), so it reads as "seen" rather than
    as a hit count; on the pose axis every miss counts.
    """
    axis = _axis(axis)
    rows = pose_catalog.list_candidates(axis, status=status, set_id=set_id)
    return {"candidates": rows, "axis": axis}


@router.post("/candidates/approve")
async def approve_candidate(request: Request,
                            _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Absorbs a candidate into the catalog — either as a new entry
    (``key`` + ``prompt``, ``animation`` and ``group`` mandatory on the pose
    axis) or as a synonym of an existing entry (``as_synonym_of``, which
    inherits the target's place type and needs none of its own). The candidate row is
    deleted afterwards: it resolves now, and if it still does not, the miss
    has to show up again instead of hiding behind a terminal status.
    """
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_approve_candidate_sync, _, body)


def _approve_candidate_sync(_: Dict[str, Any], body: Any) -> Dict[str, Any]:
    """The blocking body of ``approve_candidate`` — runs in the threadpool."""
    try:
        axis = _axis(body.get("axis") or "pose")
        if axis == "expression":
            from app.core.expression_sets import approve_candidate
            return approve_candidate(body)
        raw_text = str(body.get("raw_text") or "").strip().lower()
        if not raw_text:
            raise HTTPException(status_code=400, detail="raw_text missing")
        with catalog_txn(axis):
            target = str(body.get("as_synonym_of") or "").strip().lower()
            # Attaching to an existing entry writes where THAT entry lives; a new
            # entry goes where the caller asks, tracked catalog by default.
            store = (store_of(axis, target) if target
                     else _validated_store(body.get("store"), "shared"))
            data = read_store(axis, store)

            if target:
                entry = data["entries"].get(target)
                if entry is None:
                    raise HTTPException(status_code=404, detail="Entry not found")
                owner = alias_owner(axis, raw_text)
                if owner and owner != target:
                    raise HTTPException(status_code=409,
                                        detail=f"'{raw_text}' already belongs to '{owner}'")
                synonyms = [str(s).strip().lower() for s in (entry.get("synonyms") or [])
                            if str(s).strip()]
                if raw_text != target and raw_text not in synonyms:
                    synonyms.append(raw_text)
                entry["synonyms"] = synonyms
                data["entries"][target] = entry
                key = target
            else:
                key = validate_key(body.get("key"))
                prompt = str(body.get("prompt") or "").strip()
                if not prompt:
                    raise HTTPException(status_code=400, detail="prompt missing")
                animation = str(body.get("animation") or "").strip().lower()
                # Only non-emptiness is checked: the kind vocabulary is
                # world-dependent (whatever clips exist), so an unknown kind is a
                # warning, not a wall.
                if axis == "pose" and not animation:
                    raise HTTPException(status_code=400, detail="animation missing")
                # A new pose entry is a new pose: same place-type rule as create,
                # or the catalog is invalid the moment the candidate is absorbed.
                group = validate_group(body.get("group")) if axis == "pose" else ""
                if key in pose_catalog.get_catalog(axis):
                    raise HTTPException(status_code=409, detail="Entry already exists")
                # The candidate text itself becomes a synonym unless it IS the key
                # — on top of whatever the admin typed into the form.
                synonyms: List[str] = []
                for alias in validate_synonyms(body.get("synonyms") or []) + [raw_text]:
                    if alias != key and alias not in synonyms:
                        synonyms.append(alias)
                require_free_aliases(axis, [key] + synonyms)
                entry = {"prompt": prompt, "synonyms": synonyms}
                if axis == "pose":
                    entry["animation"] = animation
                    entry["group"] = group
                    # Same as create: a multi-person pose carries its own slot
                    # count and clip rotation — dropping them here would
                    # silently approve every group candidate with defaults.
                    _set_participants(entry, _participants(body.get("participants")), body,
                                      require_places=True)
                    lead = _lead_role(body.get("lead_role"), int(entry.get("participants") or 1))
                    if lead:
                        entry["lead_role"] = lead
                    package = _requires_package(body.get("requires_package"))
                    if package:
                        entry["requires_package"] = package
                data["entries"][key] = entry

            write_store(axis, data, store)
        pose_catalog.delete_candidate(axis, raw_text)
        logger.info("candidate approved: %s/%r -> %r (%s)", axis, raw_text, key, store)
        return {"status": "success", "axis": axis, "key": key, "store": store}
    except CatalogEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e


@router.post("/candidates/dismiss")
async def dismiss_candidate(request: Request,
                            _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Marks a candidate as ``dismissed`` — it stays recorded but never shows
    up in the open list again."""
    import asyncio
    body = await request.json()
    return await asyncio.to_thread(_dismiss_candidate_sync, _, body)


def _dismiss_candidate_sync(_: Dict[str, Any], body: Any) -> Dict[str, Any]:
    """The blocking body of ``dismiss_candidate`` — runs in the threadpool."""
    axis = _axis(body.get("axis") or "pose")
    raw_text = str(body.get("raw_text") or "").strip().lower()
    if not raw_text:
        raise HTTPException(status_code=400, detail="raw_text missing")
    found = pose_catalog.set_candidate_status(axis, raw_text, "dismissed", set_id=str(body.get("set_id") or ""))
    if not found:
        raise HTTPException(status_code=404, detail="Candidate not found")
    return {"status": "success", "axis": axis}


@router.post("/candidates/dismiss_all")
async def dismiss_all_candidates(request: Request,
                                 _: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """Dismisses every open candidate of one axis at once — the reset after
    the producers changed what they record."""
    import asyncio
    body = await request.json()
    axis = _axis(body.get("axis") or "pose")
    n = await asyncio.to_thread(pose_catalog.dismiss_all_candidates, axis, set_id=str(body.get("set_id") or ""))
    return {"status": "success", "axis": axis, "dismissed": n}


# ── Rendered expression images ───────────────────────────────────────────

@router.get("/expression-images/count")
def count_expression_images_route(_: Dict[str, Any] = Depends(require_admin)) -> Dict[str, Any]:
    """How many rendered expression images "Clear" would delete — shown on the button before the click."""
    from app.core.expression_regen import count_expression_images
    from app.models.character import list_available_characters

    per: Dict[str, int] = {}
    for name in list_available_characters():
        try:
            per[name] = count_expression_images(name)
        except (OSError, ValueError) as e:
            logger.warning("count_expression_images(%s) failed: %s", name, e)
    return {"images": sum(per.values()), "characters": sum(1 for n in per.values() if n)}


@router.post("/expression-images/clear")
def clear_expression_images(_: Dict[str, Any] = Depends(require_admin)
                            ) -> Dict[str, Any]:
    """Deletes every cached expression image of every character.

    Belongs next to the catalog editor because the image cache is keyed by the
    catalog KEY, never by the prompt text: editing an entry's prompt leaves
    every image already rendered under that key stale forever. This is the
    reset for exactly that. Images are re-rendered on demand; the per-character
    variant of this lives in ``characters.py``.
    """
    from app.core.expression_regen import clear_expression_cache
    from app.models.character import list_available_characters

    from app.core.expression_regen import count_expression_images

    images = 0
    for name in list_available_characters():
        try:
            # The count names IMAGES (what the button promised), not image + sidecar files.
            n = count_expression_images(name)
            clear_expression_cache(name)
            images += n
        except Exception as e:
            logger.warning("clear_expression_cache(%s) failed: %s", name, e)
    logger.info("rendered expression images cleared: %d", images)
    return {"images_deleted": images}
