"""Garment assembly — the served 3D model = bare outfit model + grafted
garment meshes (plan 2026-11-09-base-body-phase4-hair R11, R12).

The stored ``model3d/<sig>.glb`` stays BARE: every management path
(``find_model3d``, ``find_model3d_serving``, Blender steps, base-colour and
face checks, extension-rig rebuilds, LOD, weight repair) keeps seeing the file
without hair. The delivery is a derived file next to it::

    model3d/assembled/<sig>.glb      + .json   full tier
    model3d/assembled/low/<sig>.glb  + .json   distance tier

built by numpy (``glb_mesh.graft``) from the bare file of that tier plus the
garment node of every wanted fit. Its sidecar is the bare sidecar plus
``garments: {item_id: {kind, fsig, sha256}}`` (``sha256`` = the garment
source used for THAT tier) and ``bare_revision`` (stat records of the bare
file and its sidecar when the build captured them).

Only the byte/URL paths substitute the assembly (``served``), and only when
it is current: same ``bare_revision`` as the bare file on disk now, same
garments as wanted now. Anything else serves the bare file and asks for a
background build (``schedule``) — serving never waits. A build publishes
under ``model3d_publication`` only if the bare file is still the one it read
(generation-key rule), so a republished bare file can never be covered by an
assembly of its predecessor.

Which garment: the hair of the profile's ``equipped_mesh_pieces`` (outfit
independent) plus the own-mesh outfit pieces of THE SIGNATURE — the
pieces its bare sidecar recorded as left out of the texture
(``effective_mesh_items``: ``mesh_items.effective``, in outfit body mode mesh
``mesh_items.unpainted``; plan 2026-11-09-base-body-phase5-mesh-items, Task
4), never the current profile's pieces, so a stand-in or a
model of another outfit carries exactly the garments its texture lacks.
Per garment the fit ``garment_store.accepted_fit`` names on the CURRENT base
model (current fsig, else the newest accepted fit) — and only when the bare
model of the signature was built on that same base model
(``built_on_fit_base``: the bare full sidecar's ``base_model_sha256``, else
its ``base_signature``, equals the fit record's). An outfit model from an
older base (served as stale until rebuilt) has another body under the
garments: it is served bare, and no assembly is built for it. Off the
base-body pipeline, or with nothing wanted, the bare file is served
unchanged.

An outfit model on an OUTFIT BODY (mesh mode, plan
2026-11-10-outfit-body-mesh-mode, Task 2; bare sidecar ``body_id`` +
``body_sha256``) carries per garment its fit ON THAT BODY
(``garments.body_fit``: derived from the fit served on the base model, same
fsig, keyed ``(item, fsig, body id)``) — never a fit of the base model or of
another body (``built_on_fit_base``). ``served`` only reads: a body fit still
to be made is listed ``pending`` (the assembly is not current, a build is
asked for); the build (``assemble``) fits it first — CPU, no hub job. A fit
refused on the body is recorded there and the garment left off (the outfit
model's ``garment_warnings`` say so, ``body_fit_warning``).

Own-mesh pieces of the signature worn over each other (plan
2026-11-10-texture-body-reuse-and-layering, Task 2): an outer piece is
grafted from its LAYERED fit over the inner pieces of the set
(``garment_layers``; its sidecar entry adds ``over: <lsig>``). ``served``
only reads: a layered fit not built yet serves the body fit, the entry says
``pending`` and the build (``assemble``) makes the layered fit first — CPU
work, no hub job. A changed inner fit changes the ``lsig``, so the assembly
is no longer current and the outer piece is layered again.

A FOOTWEAR piece (spec 2026-11-10-footwear-rigid-shoes § 6.1, § 7.1, § 11)
is grafted as its shoe nodes ``garment_footwear_<item>_<side>`` — and a
boot's ``…_<side>_shaft`` nodes (fit version 6), the material as the fit GLB
carries it — read from its fit GLB (``garment_footwear.node_name``), and the bare body of that tier
gets the fit record's ``cut`` applied first (``footwear_cut.apply_cut`` per
body primitive, written back by ``glb_mesh.rewrite_body_primitives``) — the
foot inside the shoe is removed from the served file itself, the bare file
stays whole. On an outfit body the shoe is fitted on that body directly
(``garment_footwear.body_fit``: from the item's source, never from a base
fit). At most ONE footwear piece per outfit (slot ``feet`` is single
occupancy): the piece worn in the feet slot per the bare sidecar's
``pieces``, else the first by item id, is grafted; another is left off with
``FOOTWEAR_SECOND`` in the assembly sidecar's ``garment_warnings`` (the bare
sidecar's warnings first). The assembled sidecar then carries ``foot_pose``:
the record's payload with ``source {item_id, fsig, glb_sha256}`` of THAT
tier's assembled bytes (``served_foot_pose`` reads it for the routes; None
whenever the bare file is served — never a pose without its shoe).

Material (Ruling A36): a clothing or footwear piece is grafted with its
material preset (``piece_material``: ``outfit_piece.material``, ``auto``
guessed from the item's words) as ``material_overrides`` on both tiers; the
sidecar entry carries ``material`` (``piece_material.state_key``), so a
changed preset re-assembles on the CPU — never a refit. Without a preset a
clothing piece keeps the generator's roughness map: the tier source's, else
the full fit's, else — a fit grafted before the map was kept — that of the
prepared mesh it was fitted from (same UVs, ``_roughness_map``).

Covered body (Ruling A133): before grafting, the body faces the clothing
pieces of the tier fully cover are dropped from the assembly's body
(``body_cover``; a band at every opening stays), so the skin never pokes
through a piece in a bent pose. CPU, no hub job; the bare file stays whole.
Each clothing entry carries ``cover`` (``body_cover.VERSION``), the sidecar
``body_cover`` the stats.
"""
import json
import queue
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.log import get_logger

logger = get_logger("garment_assembly")

FULL = "full"
LOW = "low"
TIERS = (FULL, LOW)

_lock = threading.Lock()
# One build per (character, signature) at a time; a request while one runs
# makes it run once more afterwards (the wanted state may have moved on).
_building: set = set()
_again: set = set()
# (character, signature) -> the input key of a build that failed: the same
# inputs are not retried on every request (a new bare file, fit or equip is).
_failed: Dict[Tuple[str, str], str] = {}
# (character, signature) -> the error of that failed build (A181: the Build reports it).
_errors: Dict[Tuple[str, str], str] = {}
# Builds run on a small fixed pool of daemon workers (06B#4): a burst of requests for many characters queues
# here instead of starting one thread each. Nothing is dropped — a key stays in ``_building`` while it waits, so
# ``wait_for`` / ``wait_idle`` still see it and a repeat request only marks it ``_again``.
MAX_WORKERS = 2
_queue: "queue.Queue[Tuple[str, str]]" = queue.Queue()
_workers: List[threading.Thread] = []
_queued: set = set()          # keys waiting in ``_queue`` (not yet taken by a worker)
_worker_seq = [0]             # unique worker thread names

#: The ``garment_warnings`` entry of a second footwear piece in one outfit (spec § 11: a data error, left off).
FOOTWEAR_SECOND = "{item}: a second shoe piece in one outfit — left off"
#: A200: a template piece worn under the shoe (hosiery with pose shapes) is taken into the shoe with its morph
#: targets; in the assembly state of such a piece, so the assemblies that change are rebuilt once (CPU).
INTO_SHOE_VERSION = 1


# --- Paths and revisions ------------------------------------------------------

def _model3d():
    from app.core import model3d
    return model3d


def bare_path(directory: Path, signature: str, tier: str) -> Path:
    """The bare GLB of ``signature`` at ``tier`` in a model directory."""
    return directory / f"{signature}.glb" if tier == FULL else directory / tier / f"{signature}.glb"


def assembled_path(directory: Path, signature: str, tier: str) -> Path:
    """The assembled GLB of ``signature`` at ``tier`` in a model directory."""
    root = directory / _model3d().ASSEMBLED_DIR
    return root / f"{signature}.glb" if tier == FULL else root / tier / f"{signature}.glb"


def _stat_record(path: Path) -> Optional[List[int]]:
    try:
        st = path.stat()
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns, st.st_ino]


def bare_revision(path: Path) -> List[Optional[List[int]]]:
    """Stat records (size, mtime_ns, inode) of a bare model file and its
    sidecar — what an assembly was built from. No content is read."""
    path = Path(path)
    return [_stat_record(path), _stat_record(path.with_suffix(".json"))]


def carry_sidecar_keys(bare: Path, before: List[Optional[List[int]]], values: Dict[str, Any]) -> bool:
    """A bare sidecar write that is no assembly input — the keys ``values``
    the caller just published into it (``collision``: the capsule set,
    measured on the bare body; ``figure`` / ``mesh_items``: the bookkeeping of
    the figure it is served as) — carried into the assembly of that tier: an
    assembly that was current against ``before`` (``bare_revision`` captured
    right before the write) gets the keys and the new revision, so it stays
    served instead of being rebuilt for keys it merely copies. A key that IS an
    input (``mesh_items.intended`` decides the garments) is still judged by
    the assembly's own ``garments`` state. The caller holds
    ``model3d_publication`` of the model directory. True when re-stamped."""
    bare = Path(bare)
    if bare.parent.name == LOW:
        directory, tier = bare.parent.parent, LOW
    else:
        directory, tier = bare.parent, FULL
    assembled = assembled_path(directory, bare.stem, tier)
    if not assembled.is_file():
        return False
    meta = _read_json(assembled.with_suffix(".json"))
    if not meta or meta.get("bare_revision") != before:
        return False
    meta.update(values)
    meta["bare_revision"] = bare_revision(bare)
    _model3d()._publish_sidecar(assembled, meta)
    return True


def read_sidecar(path: Path) -> Dict[str, Any]:
    """The sidecar of an assembled (or bare) model file, {} when unreadable."""
    return _read_json(Path(path).with_suffix(".json"))


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _file_sha256(path: Optional[Path]) -> str:
    from app.core.base_body import file_sha256
    return file_sha256(path)


# --- What is wanted -----------------------------------------------------------

def built_on_fit_base(bare_meta: Dict[str, Any], record: Dict[str, Any]) -> bool:
    """Whether a bare outfit model (its sidecar ``bare_meta``) was built on
    the base model a fit (its ``record``) was fitted to: the sidecar's
    ``base_model_sha256`` equals the record's, or — a sidecar without the
    sha — its ``base_signature`` does. A sidecar with neither (a model from
    before the pipeline) matches nothing. A bare model on an OUTFIT BODY
    (sidecar ``body_id``, mesh mode) matches only a fit made on that body
    (record ``body_id``) on the same body bytes (``body_sha256``; plan
    2026-11-10-outfit-body-mesh-mode Task 2) — a fit of the base model or of
    another body is never grafted onto it, and a fit on an outfit body never
    onto a model of the base."""
    body = str(bare_meta.get("body_id") or "")
    if body:
        return (body == str(record.get("body_id") or "")
                and bool(bare_meta.get("body_sha256"))
                and str(bare_meta.get("body_sha256")) == str(record.get("body_sha256") or ""))
    if record.get("base_fit_sha256") and not record.get("base_model_sha256"):
        return False  # a fit on an outfit body
    sha = str(bare_meta.get("base_model_sha256") or "")
    if sha:
        from app.core.model_geometry import record_matches
        return record_matches(record, sha)  # Ruling A107: same body geometry, any texture
    bsig = str(bare_meta.get("base_signature") or "")
    return bool(bsig) and bsig == str(record.get("base_signature") or "")


def effective_mesh_items(bare_meta: Optional[Dict[str, Any]]) -> List[str]:
    """The own-mesh outfit pieces to graft onto a bare outfit model: the ones
    its figure wants outside the body (``base_body.mesh_items_intended``) —
    grafted and left off alike (Ruling A119): one without an accepted fit is
    simply not grafted until it has one, then the assembly puts it on (CPU,
    no rebuild of the bare model); sorted, [] when it records none."""
    from app.core.base_body import mesh_items_intended
    return sorted(set(mesh_items_intended(bare_meta or {})))


def garment_set_mode(item: Dict[str, Any]) -> str:
    """The item's mesh mode (``garment_set.mesh_mode_of``), "" for anything that is no outfit piece."""
    from app.core.garment_set import mesh_mode_of
    return mesh_mode_of(item) or ""


def _piece_kind(item: Dict[str, Any]) -> str:
    """The garment kind of an own-mesh outfit piece the bare model left out
    of its texture: ``garment_set.garment_kind_of`` — and for a piece whose
    flag was switched off since (the kind rule then answers None) the same
    slot rule: ``feet`` alone is footwear, anything else clothing."""
    from app.core.garment_set import CLOTHING, FOOTWEAR, FOOTWEAR_SLOT, garment_kind_of
    kind = garment_kind_of(item)
    if kind is not None:
        return kind
    piece = item.get("outfit_piece") if isinstance(item.get("outfit_piece"), dict) else {}
    slots = piece.get("slots") if isinstance(piece.get("slots"), (list, tuple)) else []
    return FOOTWEAR if {str(s) for s in slots} == {FOOTWEAR_SLOT} else CLOTHING


def _wanted(character_name: str, profile: Optional[Dict[str, Any]] = None, *,
            bare_meta: Optional[Dict[str, Any]] = None, build_layers: bool = False,
            left_off: Optional[Dict[str, str]] = None,
            warnings: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """The garments to graft, sorted by item id: ``{item_id, kind, fsig, fit,
    low, record}`` per garment with an accepted fit on the current base
    model — the hair of the profile's ``equipped_mesh_pieces``, and with
    ``bare_meta`` (the bare model's sidecar) the signature's effective mesh
    set (``effective_mesh_items``), restricted to fits on the base model that
    bare model was built on (``built_on_fit_base``). [] off the pipeline or
    with nothing wanted.

    Own-mesh pieces worn over each other (plan 2026-11-10 Task 2,
    ``garment_layers``): an outer piece's ``fit`` / ``low`` are its layered
    fit over the inner pieces of the set, and it carries ``over: {lsig,
    items, pending, without}``; a layered fit not built yet serves the body
    fit with ``pending`` True. ``build_layers`` (the assembly build, never
    serving) builds the missing ones first.

    A bare model on an outfit body (``body_id``): per garment its fit on that
    body (``garments.body_fit``) instead of the base fit; one still to be made
    is listed with ``fit`` None and ``pending`` True (serving), made first
    with ``build_layers``. ``left_off`` (a dict) collects item -> reason of the
    garments with a base fit that this body does not carry.

    Footwear (module docstring): its kind by ``_piece_kind``; at most one
    piece — the one worn in the feet slot per ``bare_meta['pieces']``, else
    the first by item id — any other is left off and named in ``warnings``
    (a list, ``FOOTWEAR_SECOND``). On an outfit body a footwear piece is
    fitted there from its source (``garment_footwear.body_fit``); no base
    fit is read for it."""
    if profile is None:
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
    worn = profile.get("equipped_mesh_pieces")
    hair = {str(v) for v in worn.values() if v} if isinstance(worn, dict) else set()
    clothing = set(effective_mesh_items(bare_meta)) - hair
    if not hair and not clothing:
        return []
    from app.core import base_body, garment_store
    from app.core.garment_set import ACCESSORY, CLOTHING, FOOTWEAR, FOOTWEAR_SLOT
    from app.models.inventory import get_item
    base = base_body.current_base(character_name, profile=profile)
    if not base or not base[1]:
        return []
    body_id = str((bare_meta or {}).get("body_id") or "")
    on_body = bare_meta is not None and garment_store.is_body_id(body_id)
    items = {item_id: get_item(item_id) or {} for item_id in hair | clothing}
    # The bare model was built without these in the texture: graft them even
    # when the flag was switched off since (that state has a signature of its
    # own; this model needs its garment).
    kinds = {item_id: _piece_kind(items[item_id]) for item_id in clothing
             if items[item_id].get("category") == "outfit_piece" and garment_set_mode(items[item_id]) != ACCESSORY}
    feet = sorted(item_id for item_id, kind in kinds.items() if kind == FOOTWEAR)
    worn_feet = str(((bare_meta or {}).get("pieces") or {}).get(FOOTWEAR_SLOT) or "")
    chosen_feet = worn_feet if worn_feet in feet else (feet[0] if feet else "")
    out: List[Dict[str, Any]] = []
    for item_id in sorted(hair | clothing):
        item = items[item_id]
        if item_id in clothing and garment_set_mode(item) == ACCESSORY:
            # Ruling A118: an accessory built on the CPU from the plain body (``accessory_build``) — grafted on the
            # plain body and on an outfit body alike (it was built against the plain body; it hides nothing). Not
            # current: its previously delivered build for this body (A224, ruling 4), else left off.
            from app.core import accessory_build
            acc = accessory_build.accessory_state(character_name, item_id, profile=profile, item=item)
            record = acc["record"] if acc["state"] == "current" else acc.get("previous")
            if record:
                out.append({"item_id": item_id, "kind": ACCESSORY, "fsig": str(record.get("asig") or ""),
                            "fit": accessory_build.npz_path(character_name, item_id, record),
                            "low": None, "record": record, "accessory": True})
            elif left_off is not None:
                left_off[item_id] = acc["reason"]
            continue
        if item_id in clothing:
            kind = kinds.get(item_id)
            if kind is None:
                continue
            if kind == FOOTWEAR and item_id != chosen_feet:
                if warnings is not None:
                    warnings.append(FOOTWEAR_SECOND.format(item=str(item.get("name") or item_id)))
                continue
        else:
            kind = str((item.get("garment") or {}).get("kind") or "")
            if item.get("category") != "garment" or kind not in garment_store.GARMENT_VERSION:
                continue
        if item_id in clothing and garment_set_mode(item) == "template":
            # Ruling A138: a draped template (``garment_template``) — its drape on the current base model, grafted
            # like an own-mesh clothing piece on the plain body and on an outfit body alike (it was draped against
            # the plain body; the body faces it covers are hidden, Ruling A133). Not ready: left off.
            from app.core import garment_template
            drape = garment_template.drape_state(character_name, item_id, base_sha=base[1],
                                                 lower=garment_template.lower_layers(clothing, item_id), item=item)
            if drape["state"] != "ready":
                # A228 (review M5): a shaping change not draped yet serves the previous drape meanwhile
                from app.core import bust_shaping
                params = garment_template.params_of(item)
                under = garment_template.lower_layers(clothing, item_id)
                previous = bust_shaping.previous_drape(
                    character_name, item_id, item, base_sha=base[1], params=params, lower=under) if params else None
                if previous is None and params:
                    # a drape due only for a new version stays on the figure until the next Build
                    previous = garment_template.outdated_drape(
                        character_name, item_id, base_sha=base[1], params=params, lower=under, now=drape["tsig"],
                        lift=bust_shaping.key_lift(character_name, item_id, item, under))
                if previous is not None:
                    drape = {**previous, "state": "ready"}
            if drape["state"] == "ready":
                out.append({"item_id": item_id, "kind": CLOTHING, "fsig": drape["tsig"], "fit": drape["path"],
                            "low": None, "record": drape["record"], "template": True})
            elif left_off is not None:
                left_off[item_id] = drape["reason"]
            continue
        if on_body and kind == FOOTWEAR:
            # Derived on the outfit body from the shoe's accepted base fit
            # (``garment_footwear.derive_compute``, Ruling A35).
            from app.core import garment_footwear
            entry = garment_footwear.body_fit(character_name, item_id, body_id=body_id,
                                              body_sha=str(bare_meta.get("body_sha256") or ""),
                                              profile=profile, build=build_layers)
            fit = None
        else:
            # The fit of the CURRENT method (garment_store.accepted_fit): a switched
            # hair method serves that method's fit, or no hair before it has one.
            fit = garment_store.accepted_fit(character_name, item_id, base_model_sha=base[1], profile=profile)
            parsed = garment_store.parse_name(fit[0]) if fit else None
            if not parsed:
                continue
            entry = None
        if on_body:
            if entry is None:
                from app.core import garments
                entry = garments.body_fit(character_name, item_id, body_id=body_id,
                                          body_sha=str(bare_meta.get("body_sha256") or ""), base_fit=fit,
                                          profile=profile, build=build_layers)
            if entry["pending"]:
                out.append({"item_id": item_id, "kind": kind, "fsig": entry["fsig"], "fit": None, "low": None,
                            "record": {}, "pending": True})
                continue
            if entry["fit"] is None or not built_on_fit_base(bare_meta, entry["record"]):
                if left_off is not None:
                    left_off[item_id] = entry["error"] or "not fitted on this outfit body"
                continue
            out.append({"item_id": item_id, "kind": kind, "fsig": entry["fsig"], "fit": entry["fit"],
                        "low": entry["low"], "record": entry["record"]})
            continue
        if bare_meta is not None and not built_on_fit_base(bare_meta, fit[1]):
            continue
        fsig = parsed[1]
        low = garment_store.garment_path(character_name, item_id, fsig, "low")
        out.append({"item_id": item_id, "kind": kind, "fsig": fsig, "fit": fit[0],
                    "low": low if low.is_file() else None, "record": fit[1]})
    for g in out:
        g["item"] = items[g["item_id"]]     # its material (``_material``) is read from the same item
    _stamp_boot_tucked(out, profile)
    layered = [g for g in out if g["kind"] == CLOTHING and g["fit"] is not None and not g.get("template")]
    # The boot hem (``outfit_options``, boots spec § 8): the worn ``bottom`` piece of the signature over the
    # chosen boot's shaft — the mode is read from the PROFILE (an assembly input, never a signature input).
    hem: Optional[Dict[str, Any]] = None
    if bare_meta is not None and layered:
        from app.core import outfit_options
        boot = next((g for g in out if g["kind"] == FOOTWEAR and g["fit"] is not None
                     and outfit_options.is_boot_record(g["record"])), None)
        trousers_id = str(((bare_meta or {}).get("pieces") or {}).get(outfit_options.TROUSERS_SLOT) or "")
        trousers = next((g for g in layered if g["item_id"] == trousers_id), None)
        if boot is not None and trousers is not None \
                and outfit_options.hem_eligible(boot["record"], trousers["record"])[0]:
            hem = {"boot": boot["item_id"], "fit": boot["fit"], "trousers": trousers_id,
                   "mode": outfit_options.boot_hem(profile)}
    # A192: a ready template drape is a layer an own-mesh piece over it is fitted over (``garment_layers`` fixed)
    drapes = {g["item_id"]: {"source": g["fit"], "fsig": g["fsig"]} for g in out if g.get("template")}
    if bare_meta is not None and layered and (len(layered) > 1 or hem is not None or drapes):
        from app.core import garment_layers
        from app.core.base_body import mesh_items_intended
        args = dict(base_sha=str(bare_meta.get("body_sha256") or "") if on_body else base[1], profile=profile,
                    intended=mesh_items_intended(bare_meta),
                    fits={g["item_id"]: (g["fit"], g["record"]) for g in layered},
                    **({"body": body_id} if on_body else {}), hem=hem, fixed=drapes)
        items = [g["item_id"] for g in layered]
        layers = (garment_layers.ensure if build_layers else garment_layers.plan)(character_name, items, **args)
        for g in layered:
            entry = layers.get(g["item_id"])
            if entry and entry["lsig"]:
                g.update(fit=entry["source"], low=entry["low"],
                         over={"lsig": entry["lsig"], "items": sorted(entry["inner"]),
                               "pending": entry["pending"], "without": entry["without"]})
                if entry.get("hem"):
                    g["hem"] = {"boot": entry["hem"]["boot"], "mode": entry["hem"]["mode"],
                                "fallback": entry["hem"]["fallback"]}
    return out


def bare_meta_of(character_name: str, directory: Path, signature: str) -> Dict[str, Any]:
    """The FULL sidecar of the bare model of ``signature`` in ``directory`` — for the PLAIN BODY (a base
    signature) while it is the figure served for the worn outfit (Ruling A119: the outfit model of the figure
    delivered now is not built yet, ``model3d.find_model3d_serving`` match ``"base"``), with the delivered
    figure's ready own-mesh pieces as its ``mesh_items.intended``, its ``pieces`` and the base model it is: the
    assembly puts them on on the CPU like on any outfit model. Nothing is painted on it. Any other base, or one
    the delivered figure does not stand on, keeps its own sidecar (nothing wanted)."""
    meta = _read_json(bare_path(directory, signature, FULL).with_suffix(".json"))
    from app.core import base_body
    if not base_body.is_base_signature(signature):
        return meta
    try:
        from app.core import figure
        fig = figure.delivered_figure_cached(character_name)
        sha = base_body.base_model_sha256(character_name, signature)
    except Exception:  # noqa: BLE001 — nothing grafted, never a failure of serving
        logger.debug("Worn plain body of %s not judged", character_name, exc_info=True)
        return meta
    if fig.shape != signature or not sha:
        return meta
    return {**meta, "base_signature": signature, "base_model_sha256": sha, "pieces": dict(fig.pieces),
            "mesh_items": {"intended": sorted({*fig.own, *fig.accessory}),
                           "effective": sorted({*fig.own, *fig.accessory})}}


def _wanted_for(character_name: str, directory: Path, signature: str, *,
                build_layers: bool = False) -> List[Dict[str, Any]]:
    """``_wanted`` for the bare model of ``signature`` in ``directory``: its
    FULL sidecar (``bare_meta_of``) names the base it was built on (the low
    tier is derived from the full file)."""
    return _wanted(character_name, bare_meta=bare_meta_of(character_name, directory, signature),
                   build_layers=build_layers)


def body_fit_warning(character_name: str, bare_meta: Dict[str, Any], *,
                     profile: Optional[Dict[str, Any]] = None) -> str:
    """The outfit model build on an outfit body (``bare_meta``: its sidecar,
    ``body_id`` + ``body_sha256``, not published yet): fit every garment it
    carries onto the body now (``_wanted`` with ``build_layers`` — CPU, no
    hub job; the eager assembly then finds them) and return
    ``base_body.NOT_FITTED_ON_BODY`` naming the garments left off with the
    reason (a refused fit on that body), "" when none is. "" for a model on
    the base body."""
    from app.core.base_body import NOT_FITTED_ON_BODY
    from app.models.inventory import get_item
    left_off = body_fit_left_off(character_name, bare_meta, profile=profile)
    if not left_off:
        return ""
    names = [f"{(get_item(i) or {}).get('name') or i} ({reason})" for i, reason in sorted(left_off.items())]
    return NOT_FITTED_ON_BODY.format(items=", ".join(names))


def body_fit_left_off(character_name: str, bare_meta: Dict[str, Any], *,
                      profile: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """``body_fit_warning``'s garments left off the outfit body (item -> the reason), after fitting every garment
    the model carries onto it; {} for a model on the base body. The publication refuses a model that would lack
    a piece its figure grafts (Ruling A23 a, ``base_body``)."""
    from app.core import garment_store
    if not garment_store.is_body_id(str(bare_meta.get("body_id") or "")):
        return {}
    left_off: Dict[str, str] = {}
    _wanted(character_name, profile, bare_meta=bare_meta, build_layers=True, left_off=left_off)
    return left_off


def wanted_garments(character_name: str, *,
                    profile: Optional[Dict[str, Any]] = None) -> Dict[str, Tuple[Path, Optional[Path], dict]]:
    """item_id -> (fit GLB, low GLB or None, fit record) of every garment the
    served model should carry (R11); {} off the pipeline / with no equipped
    mesh piece / without an accepted fit on the current base model."""
    return {g["item_id"]: (g["fit"], g["low"], g["record"]) for g in _wanted(character_name, profile)}


def hem_state(character_name: str, signature: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The boot hem the assembly of the outfit model ``signature`` (default: the one worn now) applies (boots
    spec § 8): ``{boot, trousers, mode, fallback, pending}`` — ``mode`` the profile's choice, ``fallback`` the
    stored layered fit's (``too_wide``: a tucked pair that did not fit into the shaft; ``shaft_too_low``: a shaft
    that ends too close to the ankle to tuck into — both worn over it), ``pending``
    while that layered fit is still to be built (``fallback`` then None). None when no hem applies to that model
    (no boot with own-mesh trousers, no bare model yet). Read-only (``garment_layers.plan``); never raises."""
    try:
        from app.core.model3d import get_model3d_dir
        if signature is None:
            from app.core.model_refs import current_outfit_state
            signature = current_outfit_state(character_name)[2]
        if not signature:
            return None
        for g in _wanted_for(character_name, get_model3d_dir(character_name), signature):
            hem = g.get("hem")
            if hem:
                return {"boot": hem["boot"], "trousers": g["item_id"], "mode": hem["mode"],
                        "fallback": hem.get("fallback"), "pending": bool((g.get("over") or {}).get("pending"))}
    except Exception:  # noqa: BLE001 — a status read never breaks its caller
        logger.exception("Garment assembly %s: hem state unreadable", character_name)
    return None


def _source(garment: Dict[str, Any], tier: str) -> Path:
    """The GLB a tier takes the garment node from: the low tier's own garment
    when it was built, else the full fit (never a bald distance figure)."""
    return garment["low"] if tier == LOW and garment["low"] is not None else garment["fit"]


def _hair_image(garment: Dict[str, Any], tier: str) -> Tuple[bytes, str]:
    """``(image bytes, mime)`` of a hair garment's base colour: the tier source's, else — a distance tier whose
    Blender decimation dropped the image — the full fit's, so the far tier never turns opaque or white
    (strand-hair spec § 6.1). Empty for a fit without an image (a fit from before the strip atlas)."""
    from app.core import glb_mesh
    source = _source(garment, tier)
    mesh = glb_mesh.garment_arrays(source.read_bytes())
    if mesh.image or source == garment["fit"]:
        return mesh.image, mesh.mime
    full = glb_mesh.garment_arrays(garment["fit"].read_bytes())
    return full.image, full.mime


def _roughness_map(character_name: str, garment: Dict[str, Any], tier: str, mesh: Any) -> None:
    """Give a clothing ``mesh`` (read from the tier source) the generator's roughness map when it lacks one: the
    full fit's (a distance tier whose decimation dropped it), else that of the prepared mesh of the same item and
    fsig — the fit's UVs are the prepared mesh's (``garment_fit._garment_out``), so a fit grafted before A36 gets
    its map back without a refit. Nothing found: the mesh stays as it is."""
    from app.core import glb_mesh
    from app.core.garment_store import garment_path
    if mesh.mr_image:
        return
    if _source(garment, tier) != garment["fit"]:
        full = glb_mesh.garment_arrays(garment["fit"].read_bytes())
        if full.mr_image:
            mesh.mr_image, mesh.mr_mime = full.mr_image, full.mr_mime
            return
    prepared = garment_path(character_name, garment["item_id"], garment["fsig"], "prepared")
    if prepared.is_file():
        mesh.mr_image, mesh.mr_mime = glb_mesh.static_mr_image(prepared.read_bytes())


def _material(garment: Dict[str, Any]) -> Tuple[str, Optional[Dict[str, Any]]]:
    """``(state key, graft overrides)`` of a clothing / footwear piece's material (``piece_material``), from the
    item ``_wanted`` read (else read now)."""
    from app.core import piece_material
    item = garment.get("item")
    if item is None:
        from app.models.inventory import get_item
        item = get_item(garment["item_id"])
    return piece_material.state_key(item), piece_material.overrides(piece_material.resolve(item)[1])


def _template_params(garment: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A204: the CURRENT parameters of a template piece (the item's, not the drape record's — the opacity is not part
    of the drape key, so the record may hold an older one); None for any other piece."""
    if not garment.get("template"):
        return None
    from app.core import garment_template
    item = garment.get("item")
    if item is None:
        from app.models.inventory import get_item
        item = get_item(garment["item_id"])
    return garment_template.params_of(item) or (garment.get("record") or {}).get("params")


def _cloth(garment: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The cloth motion block of a grafted piece (``cloth_fabrics.cloth_of``): clothing only — never footwear, hair,
    an accessory or a whole boot worn as clothing (``garment_shaft.leg_cut_of``); None for one that stays skinned."""
    from app.core.garment_set import CLOTHING
    if garment["kind"] != CLOTHING or garment.get("accessory"):
        return None
    from app.core import cloth_fabrics, garment_shaft, piece_material
    if garment_shaft.leg_cut_of(garment.get("record")):
        return None
    item = garment.get("item")
    if item is None:
        from app.models.inventory import get_item
        item = get_item(garment["item_id"])
    return cloth_fabrics.cloth_of(_template_params(garment), piece_material.resolve(item)[1],
                                  mesh_mode=garment_set_mode(item or {}))


def _fabric_key(garment: Dict[str, Any]) -> str:
    """A204 / A214: the template fabric's material identity (sheer opacity, leather finish), "" for the plain ones."""
    from app.core import garment_template
    return garment_template.material_key(_template_params(garment))


def _is_sheer(garment: Dict[str, Any]) -> bool:
    """A204: a see-through template piece hides nothing under it (body faces, inner pieces)."""
    from app.core import garment_template
    return garment_template.sheer_opacity(_template_params(garment)) is not None


def _hides_under(garment: Dict[str, Any]) -> bool:
    """Whether ``garment`` hides covered body and inner-piece faces in the T-pose assembly: True for own-mesh clothing,
    ``garment_template.hides_under`` for a template piece (False for a sheer piece and for a cape draped in
    ``arms_down``, whose sides the T-posed arms pass through at bind time)."""
    if not garment.get("template"):
        return True
    from app.core import garment_template
    return garment_template.hides_under(_template_params(garment))


def _texture_key(character_name: str, garment: Dict[str, Any]) -> str:
    """The state's ``texture`` of a template piece: "cut:<csig>" while its cut atlas is in use
    (``garment_template.cut_info``), else "projection" — so a texture switch or a new cut atlas re-assembles on the
    CPU (the drape GLB and the material key do not change). Without a character name nothing can be looked up."""
    if not character_name:
        return "projection"
    from app.core import garment_template
    info = garment_template.cut_info(character_name, garment["item_id"], garment.get("record"),
                                     item=garment.get("item"))
    if info["texture"] != "cut":
        return "projection"
    from app.core import cut_texture_post
    # a sheer piece's cut atlas is keyed into alpha at assembly (``_apply_cut_atlas``): its version re-assembles
    lace = f":lace{cut_texture_post.LACE_VERSION}" if _is_sheer(garment) else ""
    # plan group B, C3: a placket is painted onto the atlas at assembly (``_apply_cut_atlas``)
    from app.core import garment_cut_texture
    return f"cut:{info['csig']}{lace}{garment_cut_texture.placket_key(garment['item_id'], character_name, info['csig'])}"


def _apply_cut_atlas(character_name: str, garment: Dict[str, Any], mesh: Any) -> Dict[str, Any]:
    """Plan 2026-11-20-template-cut-uv-texture: a template piece whose texture is "cut" is grafted with its cut atlas
    in place of the drape GLB's projection image (the projection stays in the GLB as the fallback). Returns the
    ``cut_info``."""
    from app.core import garment_template
    atlas, info = garment_template.atlas_for(character_name, garment["item_id"], garment.get("record"),
                                             item=garment.get("item"))
    if atlas is None:
        return info
    from app.core import garment_cut_texture
    atlas, placket = garment_cut_texture.placket_atlas(character_name, garment["item_id"], atlas)
    if placket is not None:
        info = {**info, "placket": placket}
    opacity = garment_template.sheer_opacity(_template_params(garment))
    if opacity is not None:
        atlas, info = _lace_keyed(atlas, opacity, info)
    mesh.image, mesh.mime = atlas, "image/png"
    return info


#: The material keys of a lace-keyed sheer piece (``_lace_keyed``): the base colour factor 1 (the keyed atlas's alpha
#: holds the sheer opacity, the factor must not multiply it a second time), and no sheen, clear coat or specular — the
#: threads read as the atlas's own colour. Measured 2026-11-22 on Kira's lace tights (Blender ``figure_front``, the
#: uniform white world, legs 0.55..0.85 of the height): with the cotton preset's sheen (roughness 0.95) the threads
#: (20th luminance percentile) came out (94, 92, 92) and the gaps (80th) a grey (134, 127, 126) for the atlas's
#: thread (36, 31, 32) — the reported grey veil and light rim; sheen dropped (51, 49, 49) / (116, 91, 83); sheen and
#: specular dropped (35, 31, 32) / (113, 85, 76) — the thread exactly, the gap at 0.57 / 0.52 / 0.59 of the bare torso
#: skin (200, 162, 129), the item picture's gaps at 0.57 / 0.56 / 0.59 of its bare thigh. Double-sided stays: drawn
#: single-sided the gaps were (142, 106, 93), lighter than the item's.
LACE_SURFACE: Dict[str, Any] = {
    "pbrMetallicRoughness": {"baseColorFactor": [1.0, 1.0, 1.0, 1.0]},
    "extensions": {"KHR_materials_sheen": None, "KHR_materials_clearcoat": None,
                   "KHR_materials_specular": {"specularFactor": 0.0}},
}


def _lace_keyed(atlas: bytes, opacity: float, info: Dict[str, Any]) -> Tuple[bytes, Dict[str, Any]]:
    """Live 2026-11-22 (Kira's lace tights): a SHEER piece's cut atlas that shows skin in the lace's gaps
    (``cut_texture_post.lace_alpha``) is keyed into an RGBA atlas — the gaps the sheer base cloth at ``opacity``, the
    threads opaque — and ``info["lace"]`` carries the key's numbers; the graft then sets the base colour's alpha to 1
    (the texture's alpha holds the opacity). Without lace the atlas and the uniform opacity stay as they were."""
    import io

    import numpy as np
    from PIL import Image

    from app.core import cut_texture_post, garment_template
    with Image.open(io.BytesIO(atlas)) as im:
        rgb = np.asarray(im.convert("RGB"))
    rgba, lace = cut_texture_post.lace_alpha(rgb, opacity, garment_template.skin_mask)
    if rgba is None:
        return atlas, {**info, "lace": None}
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, format="PNG")
    return buf.getvalue(), {**info, "lace": lace}


def _merge_overrides(base: Optional[Dict[str, Any]], extra: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """``base`` with ``extra`` laid over it (the merged material keys key by key)."""
    if not extra:
        return base
    out = dict(base or {})
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = {**out[key], **value}
        else:
            out[key] = value
    return out


def _state(wanted: List[Dict[str, Any]], tier: str, *,
           alpha_cutoff: Optional[float] = None, character_name: str = "") -> Dict[str, Dict[str, Any]]:
    """The sidecar ``garments`` map an assembly of ``tier`` must carry — a
    layered piece adds ``over`` (its ``lsig``) and, while its layered fit is
    missing, ``pending`` (so the assembly is rebuilt once it exists); trousers
    over a boot add ``hem`` ``{mode, lsig, fallback}`` (boots spec § 8.2); a hair
    piece adds ``alpha_cutoff`` — the world's ``base_body.hair_alpha_cutoff``
    (``hair_cards.alpha_cutoff``, read live; ``alpha_cutoff`` = the value a build
    grafted with), so a changed setting re-assembles on the CPU (spec § 6.1);
    on the full tier a hair piece also adds ``strands`` — the sha256 of its
    fit's current strand record (``hair_strands.current_sha``, with the
    collision scales of ``character_name`` when given; "" without one), the
    record whose per-vertex binding the build grafts (spec § 6.2.3). Every
    other piece adds ``material`` (``piece_material.state_key``, Ruling A36), a clothing piece also
    ``cover`` (``body_cover.VERSION``, Ruling A133), a template piece worn under a shoe ``into_shoe``
    (``INTO_SHOE_VERSION``, A200) and every template piece ``texture`` ("projection" / "cut:<csig>",
    ``_texture_key``) and ``shape_under`` (``shape_under_template.VERSION``: a body shape under it is pulled onto
    the base it was draped on). A hair adds ``scalp_tint`` (``hair_scalp_tint.VERSION``)."""
    from app.core import body_cover
    from app.core.garment_set import CLOTHING, FOOTWEAR, HAIR, under_footwear
    out: Dict[str, Dict[str, Any]] = {}
    shod = any(g["kind"] == FOOTWEAR and g["fit"] is not None for g in wanted)
    scales: Optional[Dict[str, float]] = None
    for g in wanted:
        if g["fit"] is None:
            # A fit on an outfit body still to be made (``garments.body_fit``).
            out[g["item_id"]] = {"kind": g["kind"], "fsig": g["fsig"], "sha256": "", "pending": True}
            continue
        entry: Dict[str, Any] = {"kind": g["kind"], "fsig": g["fsig"], "sha256": _file_sha256(_source(g, tier))}
        over = g.get("over")
        if over:
            entry["over"] = over["lsig"]
            if over["pending"]:
                entry["pending"] = True
        hem = g.get("hem")
        if hem:
            # the boot hem (``outfit_options``): a toggle or a fallback changes the state, so ``_current`` rebuilds
            entry["hem"] = {"mode": hem["mode"], "lsig": over["lsig"] if over else "", "fallback": hem.get("fallback")}
        if g.get("accessory"):
            # Ruling A118: the metal is the accessory's material — a change re-assembles on the CPU
            from app.core import accessory_build
            entry["material"] = accessory_build.material_key(g.get("item"))
            out[g["item_id"]] = entry
            continue
        if g["kind"] != HAIR:
            entry["material"] = _material(g)[0]
            fabric = _fabric_key(g)
            if fabric:
                # A204 / A214: a sheer opacity or a leather finish re-assembles on the CPU
                entry["material"] += "+" + fabric
        if g["kind"] == CLOTHING:
            # the body faces this piece covers are dropped from the delivered body (``body_cover``, Ruling A133)
            entry["cover"] = body_cover.VERSION
            # how its cloth moves in the client (``cloth_fabrics``): a new fabric or rule re-assembles on the CPU
            from app.core import cloth_fabrics
            entry["cloth"] = cloth_fabrics.state_key(_cloth(g))
            if g.get("template") and shod and _under_shoe(g):
                # A200: a draped piece under the shoe is taken into it (``_into_shoe``) since INTO_SHOE_VERSION 1
                entry["into_shoe"] = INTO_SHOE_VERSION
            if g.get("template"):
                # the texture source (projection / the cut atlas of one csig): a switch re-assembles on the CPU
                entry["texture"] = _texture_key(character_name, g)
                # the body shape under it is pulled onto its drape's base (``shape_under_template``)
                from app.core import shape_under_template
                entry["shape_under"] = shape_under_template.VERSION
        if g["kind"] == HAIR:
            # the scalp tint under it (``hair_scalp_tint.VERSION``): a changed rule re-assembles on the CPU
            from app.core import hair_scalp_tint
            entry["scalp_tint"] = hair_scalp_tint.VERSION
            if alpha_cutoff is None:
                from app.core import hair_cards
                alpha_cutoff = hair_cards.alpha_cutoff()
            entry["alpha_cutoff"] = alpha_cutoff
            if tier == FULL:
                from app.core import hair_strands
                if scales is None and character_name:
                    from app.core.collision import character_scales
                    scales = character_scales(character_name)
                entry["strands"] = hair_strands.current_sha(g["fit"], fit_sha256=entry["sha256"], scales=scales)
        out[g["item_id"]] = entry
    return out


def _current(assembled: Path, bare: Path, state: Dict[str, Any], hidden: Optional[List[str]] = None) -> bool:
    if not assembled.is_file():
        return False
    meta = _read_json(assembled.with_suffix(".json"))
    return (meta.get("bare_revision") == bare_revision(bare) and meta.get("garments") == state
            and list(meta.get("hidden_parts") or []) == list(hidden or []))


def _hidden_parts(character_name: str, bare_meta: Optional[Dict[str, Any]]) -> List[str]:
    """The attached-part groups an assembly of ``bare_meta`` drops (``fit_attempts.covered_part_groups_of`` over its
    ``pieces``): the plain body served for a worn outfit (Ruling A119, ``bare_meta_of``) carries the part of every
    slot with a separate mesh part (Ruling A49), and a covering piece — grafted or in the body alike — must
    hide it. A model without that part node is left as it is (``without_covered_parts``). [] on any failure."""
    pieces = (bare_meta or {}).get("pieces")
    if not isinstance(pieces, dict) or not pieces:
        return []
    try:
        from app.core.fit_attempts import covered_part_groups_of
        from app.models.character import get_character_profile
        return covered_part_groups_of(pieces, get_character_profile(character_name) or {})
    except Exception:  # noqa: BLE001 — nothing hidden, never a failure of serving
        logger.exception("Covered parts of %s unreadable", character_name)
        return []


# --- Serving ------------------------------------------------------------------

def served(character_name: str, path: Optional[Path], tier: str) -> Optional[Path]:
    """The file to deliver for the bare model ``path`` at ``tier``: its
    assembly when that is current (``bare_revision`` and ``garments`` equal
    the wanted state), else ``path`` itself — then a background build is
    asked for. ``path`` unchanged when nothing is wanted. Never raises."""
    if path is None:
        return path
    try:
        path = Path(path)
        tier = tier or FULL
        if path.suffix.lower() != ".glb" or tier not in TIERS:
            return path
        if tier == FULL:
            directory = path.parent
        elif path.parent.name == tier:
            directory = path.parent.parent
        else:
            return path
        signature = path.stem
        assembled = assembled_path(directory, signature, tier)
        bare_meta = bare_meta_of(character_name, directory, signature)
        wanted = _wanted(character_name, bare_meta=bare_meta)
        if not wanted:
            if assembled.exists():
                schedule(character_name, signature)  # takes the leftover away
            return path
        if _current(assembled, path, _state(wanted, tier, character_name=character_name),
                    _hidden_parts(character_name, bare_meta)):
            return assembled
        schedule(character_name, signature)
        return path
    except Exception:  # noqa: BLE001 — serving falls back to the bare file
        logger.exception("Garment assembly %s: serving check failed", character_name)
        return path


def served_foot_pose(character_name: str, path: Optional[Path], tier: str = FULL) -> Optional[Dict[str, Any]]:
    """The ``foot_pose`` of the file ``served`` for the bare model ``path``
    at ``tier`` (spec § 6.1): the assembly sidecar's record when the
    assembly is served, else None — the bare file (an assembly still
    building, or none wanted) carries no pose, and an assembly without a
    footwear piece none either. Read under the publication lock, so the
    sidecar belongs to the file that is served. Never raises."""
    if path is None:
        return None
    try:
        from app.core.keyed_lock import keyed_lock
        path = Path(path)
        with keyed_lock("model3d_publication", str(path.parent.parent if path.parent.name == LOW else path.parent)):
            file = served(character_name, path, tier)
            if file is None or Path(file) == path:
                return None
            pose = read_sidecar(file).get("foot_pose")
        return pose if isinstance(pose, dict) else None
    except Exception:  # noqa: BLE001 — a missing pose never breaks the info
        logger.exception("Garment assembly %s: foot pose unreadable", character_name)
        return None


# --- Building -----------------------------------------------------------------

def _remove(directory: Path, signature: str, tier: str) -> bool:
    """Unlink one tier's assembly under the publication lock; True if any."""
    from app.core.keyed_lock import keyed_lock
    target = assembled_path(directory, signature, tier)
    removed = False
    with keyed_lock("model3d_publication", str(directory)):
        for p in (target, target.with_suffix(".json")):
            if p.exists():
                p.unlink(missing_ok=True)
                removed = True
    return removed


def _cut_body(blob: bytes, garment: Dict[str, Any], tier: str) -> bytes:
    """``blob`` (a bare tier) with the footwear fit record's ``cut`` applied
    to every body primitive (spec § 7.1: the foot inside the shoe goes from
    the served file; ``footwear_cut.apply_cut`` per primitive — a
    multi-primitive body is slimmed per primitive, as the fit does —
    written back by ``glb_mesh.rewrite_body_primitives``). ValueError for a
    record without a cut (a fit of another version is never grafted)."""
    from app.core import footwear_cut, glb_mesh
    record = garment.get("record") or {}
    cut = record.get("cut")
    if not isinstance(cut, dict) or not cut.get("sides"):
        raise ValueError(f"footwear fit {garment['item_id']} {garment['fsig']} carries no cut")
    joints = glb_mesh.joint_bind_matrices(blob)
    replaced: Dict[int, glb_mesh.Prim] = {}
    totals = {"removed_faces": 0, "bisected_faces": 0, "new_vertices": 0}
    for i, prim in enumerate(glb_mesh.body_primitive_arrays(blob)):
        replaced[i], stats = footwear_cut.apply_cut(prim, cut, joints)
        for key in totals:
            totals[key] += int(stats[key])
    logger.info("Garment assembly: %s (%s) cut the %s body — %d faces removed / %d bisected / %d new vertices",
                garment["item_id"], garment["fsig"], tier, totals["removed_faces"], totals["bisected_faces"],
                totals["new_vertices"])
    return glb_mesh.rewrite_body_primitives(blob, replaced)


def _hide_covered_body(blob: bytes, clothing: List[Dict[str, Any]], tier: str, *,
                       keep_under: bool = False) -> Tuple[bytes, Dict[str, Any]]:
    """``blob`` without the body faces the own-mesh ``clothing`` pieces fully cover (``body_cover.hide_under``,
    Ruling A133: no skin pokes through a piece in a bent pose; a band at every opening stays) and the stats for the
    sidecar's ``body_cover`` ({} without clothing). Only the assembly's copy loses faces — the bare file stays
    whole, so another worn set re-assembles from it. Footwear has its own cut, hair hides nothing.

    ``keep_under`` (the full tier with a piece whose cloth moves): the hidden faces go into the undrawn mesh
    ``glb_mesh.BODY_UNDER``, which the client shows while the cloth moves off the skin (stats ``under_faces``)."""
    if not clothing:
        return blob, {}
    import time
    from app.core import body_cover, glb_mesh
    started = time.perf_counter()
    pieces = []
    for garment in clothing:
        mesh = glb_mesh.garment_arrays(_source(garment, tier).read_bytes())
        pieces.append((mesh.positions, mesh.indices))
    prims = glb_mesh.body_primitive_arrays(blob)
    replaced, stats = body_cover.hide_under(prims, pieces)
    if replaced:
        under = _hidden_faces(prims, replaced) if keep_under else None
        if under:
            stats["under_faces"] = int(sum(len(f) for f in under.values()))
        blob = glb_mesh.rewrite_body_primitives(blob, replaced, under=under)
    stats["seconds"] = round(time.perf_counter() - started, 3)
    logger.info("Garment assembly: %d of %d %s body faces hidden under %d clothing piece(s) in %.2f s",
                stats["hidden_faces"], stats["faces"], tier, len(pieces), stats["seconds"])
    return blob, stats


def _hidden_faces(prims: List[Any], replaced: Dict[int, Any]) -> Dict[int, Any]:
    """Per replaced body primitive the faces it lost (``hide_under`` keeps the rest in order): ``{i: (k, 3)}``."""
    import numpy as np
    out: Dict[int, Any] = {}
    for i, prim in replaced.items():
        before = np.ascontiguousarray(np.asarray(prims[i].faces, np.int64).reshape(-1, 3))
        after = np.ascontiguousarray(np.asarray(prim.faces, np.int64).reshape(-1, 3))
        row = np.dtype((np.void, before.dtype.itemsize * 3))
        gone = ~np.isin(before.view(row).ravel(), after.view(row).ravel())
        if gone.any():
            out[i] = before[gone]
    return out


def _shape_under_templates(character_name: str, data: bytes, clothing: List[Dict[str, Any]],
                           tier: str) -> Tuple[bytes, Dict[str, Any]]:
    """``data`` (the bare body) with its skin under the template ``clothing`` pulled onto the base body the pieces
    were draped on (``shape_under_template``, user report 2026-12-17: a meshed body shape stood through Ragna's
    dress) and the stats ({} when nothing applies: no template piece, the bare body IS that base, or the base file
    is gone / another one than the drape's record names — logged)."""
    templates = [g for g in clothing if g.get("template")]
    if not templates:
        return data, {}
    import hashlib
    import time
    from app.core import glb_mesh, shape_under_template
    from app.core.base_body import file_sha256
    from app.models.character import get_character_dir
    record = templates[0].get("record") or {}
    bsig, want = str(record.get("base_signature") or ""), str(record.get("base_model_sha256") or "")
    if not bsig or not want or hashlib.sha256(data).hexdigest() == want:
        return data, {}
    path = get_character_dir(character_name) / "model3d" / f"{bsig}.glb"
    if file_sha256(path) != want:
        logger.warning("Garment assembly %s: the drape base %s is not the stored one — the body shape stays as it is",
                       character_name, bsig)
        return data, {}
    started = time.perf_counter()
    pieces = []
    for garment in templates:
        mesh = glb_mesh.garment_arrays(_source(garment, tier).read_bytes())
        pieces.append((mesh.positions, mesh.indices))
    replaced, stats = shape_under_template.pull_prims(glb_mesh.body_primitive_arrays(data),
                                                      glb_mesh.body_primitive_arrays(path.read_bytes()), pieces)
    if replaced:
        data = glb_mesh.rewrite_body_primitives(data, replaced)
    stats["seconds"] = round(time.perf_counter() - started, 3)
    logger.info("Garment assembly %s: %d %s body vertices pulled under %d template piece(s) onto %s (max %.1f mm) "
                "in %.2f s", character_name, stats["moved"], tier, len(pieces), bsig, stats["max_mm"],
                stats["seconds"])
    return data, stats


#: A182: the normalised joints of a leg whose weights mark a body vertex as that leg's
LEG_CHAIN = ("upleg", "leg", "foot", "toebase", "toe_end")


def cut_legs(prims: List[Any], cuts: Dict[str, float]) -> Tuple[Dict[int, Any], Dict[str, Any]]:
    """A182 — the body primitives (``glb_mesh.Prim``) with each whole boot's leg cut off inside it: per side in
    ``cuts`` (``{side: y}``, bind space, ``garment_shaft.leg_cut_of``) every face whose three vertices lie below
    ``y`` AND belong to that leg (more than half their skin weight on the side's ``LEG_CHAIN``) is dropped; the
    vertices stay (only the index list shrinks, as ``body_cover.hide_under``). The skin left therefore ends at most
    one edge below the cut, inside the boot. Returns ``(replaced {index: Prim}, stats)``."""
    import numpy as np
    from dataclasses import replace
    from app.core.rig_contract import norm_bone_name
    out: Dict[int, Any] = {}
    per_side = {s: {"cut_y_m": round(float(y), 5), "removed_faces": 0, "removed_vertices": 0, "skin_end_y_m": None}
                for s, y in cuts.items()}
    total = 0
    for i, prim in enumerate(prims):
        P = np.asarray(prim.positions, np.float64)
        F = np.asarray(prim.faces, np.int64).reshape(-1, 3)
        total += len(F)
        if not len(F) or not len(prim.joint_names) or not len(prim.joints):
            continue
        names = [norm_bone_name(n) for n in prim.joint_names]
        J = np.asarray(prim.joints, np.int64)
        W = np.asarray(prim.weights, np.float64)
        drop = np.zeros(len(F), bool)
        for s, y in cuts.items():
            cols = np.array([j for j, n in enumerate(names) if n in {f"{s}{c}" for c in LEG_CHAIN}], np.int64)
            if not len(cols):
                continue
            share = (W * np.isin(J, cols)).sum(1)
            on = (share > 0.5) & (P[:, 1] < float(y))
            gone = on[F].all(1) & ~drop
            if not gone.any():
                continue
            drop |= gone
            rec = per_side[s]
            rec["removed_faces"] += int(gone.sum())
            kept_v = np.zeros(len(P), bool)
            kept_v[F[~drop].ravel()] = True
            lost = np.zeros(len(P), bool)
            lost[F[gone].ravel()] = True
            rec["removed_vertices"] += int((lost & ~kept_v).sum())
            leg_kept = kept_v & (share > 0.5)
            if leg_kept.any():
                low = float(P[leg_kept, 1].min())
                rec["skin_end_y_m"] = round(low if rec["skin_end_y_m"] is None else min(rec["skin_end_y_m"], low), 5)
        if drop.any():
            out[i] = replace(prim, faces=F[~drop])
    return out, {"sides": per_side, "faces": total,
                 "removed_faces": sum(r["removed_faces"] for r in per_side.values())}


def _cut_whole_boot_legs(blob: bytes, clothing: List[Dict[str, Any]], tier: str) -> Tuple[bytes, Dict[str, Any]]:
    """A182: ``blob`` with the leg cut off inside every whole boot among the ``clothing`` pieces (``cut_legs``; the
    cut heights ride with the fit record, ``garment_shaft.leg_cut_of``) and the stats per item ({} without one).
    Only the assembly's copy loses faces; the bare file stays whole."""
    from app.core import garment_shaft, glb_mesh
    stats: Dict[str, Any] = {}
    for garment in clothing:
        cuts = garment_shaft.leg_cut_of(garment.get("record"))
        if not cuts:
            continue
        replaced, rec = cut_legs(glb_mesh.body_primitive_arrays(blob), cuts)
        if replaced:
            blob = glb_mesh.rewrite_body_primitives(blob, replaced)
        stats[garment["item_id"]] = rec
        logger.info("Garment assembly: %s cut the %s body leg inside the boot — %s", garment["item_id"], tier,
                    {s: (r["removed_faces"], r["cut_y_m"]) for s, r in rec["sides"].items()})
    return blob, stats


def _uppers(grafted: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Per grafted piece, the pieces worn OVER it whose cover hides its faces under them
    (``body_cover.covered_under``): every piece a template piece is draped over (``garment_template.inner_pieces``:
    a jacket over a top, Ruling A144; A200: by ``LAYER_STACKS``, own-mesh pieces too — a draped jacket over a
    generated top), and — A192 — every piece layered over it (its ``over.items``, ``garment_layers``: an
    own-mesh jacket over a draped top, jeans over a shell)."""
    from app.core import garment_template
    from app.core.garment_set import CLOTHING
    by_id = {g["item_id"]: g for g in grafted}
    clothing = [g["item_id"] for g in grafted if g["kind"] == CLOTHING]
    out: Dict[str, List[Dict[str, Any]]] = {}
    for g in grafted:
        if not g.get("template") or not _hides_under(g):  # A204: an inner piece stays visible under sheer / a cape
            continue
        kind = str(((g.get("record") or {}).get("params") or {}).get("kind") or "")
        templates, own = garment_template.inner_pieces(g["item_id"], kind, clothing)
        for inner, _it in templates + own:
            if inner in by_id and g not in out.setdefault(inner, []):
                out[inner].append(g)
    for g in grafted:
        over = g.get("over") or {}
        if over.get("pending"):
            continue
        if not _hides_under(g):
            continue
        for inner in over.get("items") or []:
            if inner in by_id and g not in out.setdefault(inner, []):
                out[inner].append(g)
    return out


def _stamp_boot_tucked(out: List[Dict[str, Any]], profile: Optional[Dict[str, Any]]) -> None:
    """A237: template trousers whose leg hangs over the shoe, worn with a boot while the boot hem is ``tucked``
    (``outfit_options.boot_hem``), are taken into the boot like hosiery (``_into_shoe``: the boot's body cut draws
    the leg in at the shaft's top). ``over`` drapes the leg over the shaft (the boot is a drape collider,
    ``garment_template.boot_collider``)."""
    from app.core import garment_template, outfit_options
    from app.core.garment_set import FOOTWEAR
    boot = any(g["kind"] == FOOTWEAR and g.get("fit") is not None and outfit_options.is_boot_record(g.get("record"))
               for g in out)
    if not boot or outfit_options.boot_hem(profile) != "tucked":
        return
    for g in out:
        params = garment_template.params_of(g.get("item")) if g.get("template") else None
        if params and params.get("kind") == "trousers" and not garment_template.tucked_into_shoes(params):
            g["boot_tucked"] = True


def _under_shoe(g: Dict[str, Any]) -> bool:
    """Whether the garment ``g`` is taken into the worn shoe: ``garment_set.under_footwear`` or (A237) template
    trousers tucked into a boot (``_stamp_boot_tucked``)."""
    from app.core.garment_set import under_footwear
    return bool(g.get("boot_tucked")) or under_footwear(g.get("item"))


def _into_shoe(mesh: Any, garment: Dict[str, Any], shoe: Dict[str, Any], body_blob: bytes) -> Optional[Tuple[Any, Dict[str, Any]]]:
    """A192: a piece worn under the shoe (``garment_set.under_footwear``: hosiery) is taken into the shoe the way
    the foot is — the shoe's fit record ``cut`` applied to the piece (``footwear_cut.apply_cut``: what stands
    outside the shoe's inside is drawn in, what lies inside the shoe is removed), so the stocking ends at the shoe's
    opening instead of standing through its upper. The shoe keeps its fit. A200: a template's morph targets (its pose
    shapes) are cut with it — a bisected edge's new vertex takes the lerp of its ends' deltas — and fade out by the
    Foot + ToeBase weight inside a closed shoe. None for a piece that
    is not worn under the shoe, carries extra vertex attributes or lacks the foot joints; else ``(mesh, stats)``."""
    import numpy as np
    from app.core import footwear_cut, garment_set, glb_mesh
    from app.core.garment_layers import _mesh_prim, _prim_mesh
    cut = (shoe.get("record") or {}).get("cut")
    if (not _under_shoe(garment) or mesh.extra_attributes
            or not isinstance(cut, dict)):
        return None
    try:
        prim, stats = footwear_cut.apply_cut(_mesh_prim(mesh), cut, glb_mesh.joint_bind_matrices(body_blob))
    except ValueError as e:
        logger.info("Garment assembly: %s is not taken into the shoe %s: %s", garment["item_id"], shoe["item_id"], e)
        return None
    out = {"shoe": shoe["item_id"], "removed_faces": int(stats["removed_faces"]),
           "bisected_faces": int(stats["bisected_faces"]), "new_vertices": int(stats["new_vertices"])}
    if prim.targets and not footwear_cut.is_open(cut):
        # A200: the shoe is rigid — what is left of the piece in it follows the foot alone, so its pose shapes fade
        # out by the vertex's Foot + ToeBase weight (else a shape pushes the drawn-in cloth back through the upper)
        from app.core.rig_contract import norm_bone_name
        share = sum(footwear_cut._weight_of(prim, norm_bone_name(f"mixamorig:{side}{bone}"))
                    for side in ("Left", "Right") for bone in ("Foot", "ToeBase"))
        keep = 1.0 - np.clip(share, 0.0, 1.0)
        for target in prim.targets:
            target["POSITION"] = np.asarray(target["POSITION"], np.float64) * keep[:, None]
        out["shapes_damped"] = int((keep < 1.0).sum())
    logger.info("Garment assembly: %s taken into the shoe %s — %d faces removed / %d bisected", garment["item_id"],
                shoe["item_id"], out["removed_faces"], out["bisected_faces"])
    return _prim_mesh(prim, mesh), out


def _hide_under_upper(mesh: Any, body_blob: bytes, uppers: List[Dict[str, Any]], tier: str) -> Dict[str, Any]:
    """Drop the faces of the lower template piece ``mesh`` (in place) that the ``uppers`` cover; returns the stats.
    Vertices and morph targets stay (only the index list shrinks)."""
    import numpy as np
    from app.core import body_cover, glb_mesh
    body = glb_mesh.body_arrays(body_blob)
    pieces = []
    for u in uppers:
        um = glb_mesh.garment_arrays(_source(u, tier).read_bytes())
        pieces.append((um.positions, um.indices))
    covered, stats = body_cover.covered_under(mesh.positions, body.positions, pieces)
    drop = body_cover.hidden_faces(mesh.indices, covered)
    mesh.indices = np.asarray(mesh.indices)[~drop]
    stats.update({"hidden_faces": int(drop.sum()), "faces": int(len(drop))})
    return stats


def _tint_scalp(blob: bytes, mesh, garment: Dict[str, Any], tier: str, tints: Dict[str, Any]) -> bytes:
    """``blob`` with the scalp under the hair ``mesh`` tinted in the body texture (``hair_scalp_tint``; the bare
    and base files stay untouched — this is the assembly's copy). A failure keeps the untinted body: the tint is a
    finish, never a reason to withhold the assembly."""
    from app.core.hair_scalp_tint import tint_scalp
    try:
        tinted, report = tint_scalp(blob, mesh)
    except Exception as e:  # noqa: BLE001 — a finishing step; the assembly goes on without it
        logger.warning("Garment assembly: scalp tint under %s (%s, %s) failed: %s", garment["item_id"],
                       garment["fsig"], tier, e)
        tints[garment["item_id"]] = {"error": str(e)}
        return blob
    tints[garment["item_id"]] = {k: report[k] for k in ("skipped", "covered_cells", "images", "colour_srgb")
                                 if k in report}
    return tinted


def _attach_strands(character_name: str, garment: Dict[str, Any], source: bytes, mesh) -> None:
    """The full tier's hair carries its strand binding (strand-hair spec § 6.2.3): the strand record of the fit
    (``hair_strands.record_for_fit``, built on the CPU when missing) and its per-vertex ``_STRAND_CARD`` /
    ``_STRAND_U`` (``hair_strands.vertex_arrays``) go onto ``mesh`` — only when the record was made of these very
    fit bytes and has one entry per vertex, so a record that does not belong to the mesh never scrambles it.
    Without a record the hair stays as today (static on its skin); never a reason to fail the assembly."""
    import hashlib
    from app.core import hair_strands
    fit = garment["fit"]
    try:
        record = hair_strands.record_for_fit(character_name, fit)
        arrays = hair_strands.vertex_arrays(fit) if record is not None else None
    except Exception as e:  # noqa: BLE001 — a finish for the 3D client's sim, never a failed assembly
        logger.warning("Garment assembly: strand record of %s (%s) failed: %s", garment["item_id"], garment["fsig"], e)
        return
    if record is None or arrays is None:
        return
    n = len(mesh.positions)
    if record.get("fit_sha256") != hashlib.sha256(source).hexdigest() or len(arrays["card"]) != n:
        logger.warning("Garment assembly: strand record of %s (%s) does not match the grafted hair (%d vertices)",
                       garment["item_id"], garment["fsig"], n)
        return
    names = hair_strands.VERTEX_ATTRIBUTES
    mesh.extra_attributes = {names["card"]: arrays["card"], names["u"]: arrays["u"]}


def _build(character_name: str, directory: Path, bare: Path,
           wanted: List[Dict[str, Any]], tier: str,
           warnings: Optional[List[str]] = None, *,
           hidden: Optional[List[str]] = None, validate: bool = True) -> Tuple[bytes, Dict[str, Any], list]:
    """Read the bare file + its sidecar under the publication lock (so bytes
    and revision belong together), cut the body for a footwear piece, graft
    every garment (a footwear piece as its shoe nodes — the two foot nodes,
    and a boot's two shaft nodes, each read by its exact name), validate.
    ``warnings``: the assembly's own ``garment_warnings`` (``_wanted``),
    appended to the bare sidecar's in the assembled sidecar. ``hidden``: the
    attached-part groups a covering worn piece hides (``_hidden_parts``),
    dropped from the body and recorded as ``hidden_parts``. ``validate`` False (a picture only, never published:
    the template dialog's dressed front, A195) skips the rig validation. Returns (bytes,
    sidecar, captured revision)."""
    import hashlib
    from app.core import glb_mesh
    from app.core.garment_set import CLOTHING, FOOTWEAR, HAIR
    from app.core.keyed_lock import keyed_lock
    from app.core.model_validate import rig_frames_preserved
    from app.core.timeutils import utc_now_iso
    from app.core import hair_cards
    model3d = _model3d()
    # One read of the world setting per build: the grafts and the sidecar state carry the same value.
    cutoff = hair_cards.alpha_cutoff()
    # A198 (review 06 #2 / 06B #1): the sidecar's input state is captured BEFORE any garment file is read — a fit
    # republished mid-build (same path) then leaves the sidecar naming the OLD sha, so ``_current`` reads the new
    # file as "not current" and rebuilds, instead of pairing old geometry with the new sha for good.
    state = _state(wanted, tier, alpha_cutoff=cutoff, character_name=character_name)
    with keyed_lock("model3d_publication", str(directory)):
        revision = bare_revision(bare)
        data = bare.read_bytes()
        meta = _read_json(bare.with_suffix(".json"))
    # The plain body is dressed only as the worn figure (Ruling A119, ``bare_meta_of``; ``served`` asks for it).
    if meta.get("rig") != "mixamo":
        raise ValueError(f"bare model {bare.name} is no rigged outfit model (rig {meta.get('rig')!r})")
    grafted = [g for g in wanted if g["fit"] is not None]  # never a pending one (``_wanted`` with build_layers fits first)
    # 2026-12-17: a body shape under the template pieces takes the skin of the base they were draped on
    body, shape_under = _shape_under_templates(character_name, data, [g for g in grafted if g["kind"] == CLOTHING],
                                               tier)
    blob = body
    if hidden:
        from app.core.fit_attempts import without_covered_parts
        blob = without_covered_parts(blob, list(hidden))
    # A228: a worn shaping piece shows the body it was draped on (``bust_shaping``) — before the cover cut
    from app.core import bust_shaping
    shaping = bust_shaping.worn_record(grafted)
    shaped = body
    if shaping:
        blob = bust_shaping.shape_glb(blob, shaping)
        shaped = bust_shaping.shape_glb(body, shaping)     # the body the upper layers' cover reads (review M2)
    foot_pose: Optional[Dict[str, Any]] = None
    shoe: Optional[Dict[str, Any]] = None
    for garment in grafted:
        if garment["kind"] != FOOTWEAR:
            continue
        pose = (garment.get("record") or {}).get("foot_pose")
        if not isinstance(pose, dict):
            raise ValueError(f"footwear fit {garment['item_id']} {garment['fsig']} carries no foot_pose")
        blob = _cut_body(blob, garment, tier)
        shoe = garment
        # The BARE body's rest measurements ride with the record (``footwear_rest``, Task 20b): the served
        # body is cut under the shoe, so the renderers' bind-pose anchor and rest soles must not read it.
        # Measured on ``data`` — the very bare file this assembly is built from — and overriding what the fit
        # measured on its own (the same) body.
        from app.core.footwear_rest import rest_measurement
        foot_pose = {**pose, "rest": rest_measurement(data),
                     "source": {"item_id": garment["item_id"], "fsig": garment["fsig"], "glb_sha256": ""}}
    # A182: a whole boot's leg goes first, then what the clothing still covers
    blob, leg_cut = _cut_whole_boot_legs(blob, [g for g in grafted if g["kind"] == CLOTHING], tier)
    # A204: a sheer piece hides no body face (the legs show through a chiffon skirt); neither does an arms_down cape
    blob, cover = _hide_covered_body(blob, [g for g in grafted if g["kind"] == CLOTHING and _hides_under(g)], tier,
                                     keep_under=tier == FULL and any(_cloth(g) for g in grafted))
    under = _uppers(grafted)
    scalp_tints: Dict[str, Any] = {}
    for garment in grafted:
        if garment.get("accessory"):
            # Ruling A118: the accessory's node from its CPU build, with the item's current metal.
            # A225: with its pendant node when the build carries one.
            from app.core import accessory_build
            blob = accessory_build.graft_accessory(blob, character_name, garment["item_id"], garment["record"],
                                                   garment["fsig"], garment.get("item"), kind=garment["kind"],
                                                   low=tier == LOW)
            continue
        source = _source(garment, tier).read_bytes()
        extras = {"kind": garment["kind"], "item_id": garment["item_id"], "fsig": garment["fsig"]}
        material_overrides = _material(garment)[1] if garment["kind"] != HAIR else None
        if garment["kind"] == FOOTWEAR:
            from app.core.footwear_fit import SIDES
            from app.core.garment_footwear import PARTS, node_name
            for side_name in SIDES:
                for part in PARTS:
                    name = node_name(garment["item_id"], side_name, part)
                    try:
                        # exact: the foot node's name is a prefix of the shaft node's
                        mesh = glb_mesh.garment_arrays(source, node_prefix=name, exact=True)
                    except ValueError:
                        if part == "foot":
                            raise
                        continue              # a shoe has no shaft node
                    node_extras = {**extras, "side": side_name, "part": part}
                    if part == "shaft":
                        # the collar's bind height (footwear_fit step 9): the shaft's top for the GLB's readers
                        side_rec = ((garment.get("record") or {}).get("sides") or {}).get(side_name) or {}
                        node_extras["collar_bind_m"] = (side_rec.get("split") or {}).get("collar_bind_m")
                    blob = glb_mesh.graft(blob, mesh, name=name, extras=node_extras,
                                          material_overrides=material_overrides)
            continue
        mesh = glb_mesh.garment_arrays(source)
        if shoe is not None and garment["kind"] == CLOTHING:
            taken = _into_shoe(mesh, garment, shoe, blob)
            if taken is not None:
                mesh = taken[0]
                cover.setdefault("under_shoe", {})[garment["item_id"]] = taken[1]
        if under.get(garment["item_id"]):
            cover.setdefault("under", {})[garment["item_id"]] = _hide_under_upper(mesh, shaped, under[garment["item_id"]],
                                                                                   tier)
        overrides = material_overrides
        if garment["kind"] != HAIR and overrides is None:
            _roughness_map(character_name, garment, tier, mesh)
        if garment.get("template"):
            from app.core import garment_template
            overrides = _merge_overrides(overrides, garment_template.material_overrides(_template_params(garment)))
            if _apply_cut_atlas(character_name, garment, mesh).get("lace"):
                overrides = _merge_overrides(overrides, LACE_SURFACE)
        if garment["kind"] == HAIR:
            blob = _tint_scalp(blob, mesh, garment, tier, scalp_tints)
            # Alpha cards (spec § 6.1): MASK at the world cutoff; a tier source without its image takes the
            # full fit's.
            if not mesh.image:
                mesh.image, mesh.mime = _hair_image(garment, tier)
            overrides = hair_cards.alpha_overrides(cutoff)
            mesh.extra_attributes = {}           # only the full tier carries the strand binding
            if tier == FULL:
                _attach_strands(character_name, garment, source, mesh)
        if garment.get("over") and not garment["over"]["pending"]:
            extras["over"] = garment["over"]["items"]
        cloth = _cloth(garment)
        if cloth:
            # how the piece's cloth moves in the client (``cloth_fabrics``, contract § A3a)
            extras["cloth"] = cloth
        shapes = (garment.get("record") or {}).get("pose_shapes") if garment.get("template") else None
        if shapes and mesh.targets:
            # Ruling A141: the drape's pose shapes and their driver; the renderers blend the morph targets by the
            # leg directions (``packages/scene-render/src/poseShapes.ts``).
            extras["pose_shapes"] = shapes
        blob = glb_mesh.graft(blob, mesh, name=f"garment_{garment['kind']}_{garment['item_id']}", extras=extras,
                              material_overrides=overrides)
    verdict = model3d._validator_for("mixamo", character_name)(blob) if validate else {"ok": True}
    if not verdict.get("ok"):
        raise ValueError("assembled model failed validation: " + "; ".join(verdict.get("errors") or []))
    frames = rig_frames_preserved(data, blob) if validate else {"ok": True}
    if not frames.get("ok"):
        raise ValueError("assembled model rewrote the rig frames: " + "; ".join(frames.get("errors") or []))
    side = {**meta, "garments": state,
            "bare_revision": revision, "hidden_parts": list(hidden or []),
            "assembled_at": utc_now_iso()}
    if shaping:
        # A228 (review M3): the sidecar says how the shown body is shaped, and its collision capsules follow it
        side["shaping"] = shaping
        if isinstance(meta.get("collision"), dict):
            side["collision"] = bust_shaping.shape_collision(meta["collision"], shaping)
    if scalp_tints:
        side["scalp_tint"] = scalp_tints
    if shape_under:
        side["shape_under"] = shape_under
    if cover:
        side["body_cover"] = cover
    if leg_cut:
        side["leg_cut"] = leg_cut
    if foot_pose is not None:
        foot_pose["source"]["glb_sha256"] = hashlib.sha256(blob).hexdigest()
        side["foot_pose"] = foot_pose
    if warnings:
        side["garment_warnings"] = [*(meta.get("garment_warnings") or []), *warnings]
    return blob, side, revision


def assemble(character_name: str, signature: str, *,
             tiers: Tuple[str, ...] = (FULL, LOW)) -> Dict[str, Any]:
    """Build (or remove) the assembled delivery files of ``signature``.

    Per tier: the bare revision and the wanted garments are captured FIRST;
    the result is published under ``model3d_publication`` only while the
    bare file is still the captured one. Nothing wanted (or no bare file of
    that tier) removes an existing assembly. An assembly that is already
    current is left alone. Works inside a staged model operation too (the
    model directory is then the stage; its publication carries the result).

    Returns ``{ok, tiers: {tier: status}, error?}`` with status
    ``assembled`` / ``current`` / ``removed`` / ``none`` / ``stale`` /
    ``failed``."""
    from app.core import sync_topics
    from app.core.keyed_lock import keyed_lock
    model3d = _model3d()
    if not isinstance(signature, str) or not signature or any(c in signature for c in ("/", "\\", "\0")) \
            or signature in (".", ".."):
        raise ValueError("Invalid model signature")
    directory = model3d.get_model3d_dir(character_name)
    # The layered fits of pieces worn over each other are built here (CPU, no hub job), never while serving.
    warnings: List[str] = []
    bare_meta = bare_meta_of(character_name, directory, signature)
    wanted = _wanted(character_name, bare_meta=bare_meta, build_layers=True, warnings=warnings)
    hidden = _hidden_parts(character_name, bare_meta)
    statuses: Dict[str, str] = {}
    errors: List[str] = []
    changed = False
    for tier in tiers:
        if tier not in TIERS:
            raise ValueError(f"unknown model tier {tier!r}")
        bare = bare_path(directory, signature, tier)
        target = assembled_path(directory, signature, tier)
        if not wanted or not bare.is_file():
            removed = _remove(directory, signature, tier) if target.exists() or target.with_suffix(".json").exists() \
                else False
            changed |= removed
            statuses[tier] = "removed" if removed else "none"
            continue
        if _current(target, bare, _state(wanted, tier, character_name=character_name), hidden):
            statuses[tier] = "current"
            continue
        try:
            blob, side, revision = _build(character_name, directory, bare, wanted, tier, warnings, hidden=hidden)
        except Exception as e:  # noqa: BLE001 — one tier's failure is reported, the bare file keeps serving
            logger.warning("Garment assembly %s/%s (%s) failed: %s", character_name, signature, tier, e)
            statuses[tier] = "failed"
            errors.append(f"{tier}: {e}")
            continue
        with keyed_lock("model3d_publication", str(directory)):
            if bare_revision(bare) != revision:
                statuses[tier] = "stale"  # the bare file moved on meanwhile
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                model3d._publish_model_bytes(target, blob)
                model3d._publish_sidecar(target, side)
            except FileNotFoundError:
                statuses[tier] = "none"  # model directory deleted meanwhile
                continue
        changed = True
        statuses[tier] = "assembled"
        logger.info("Garment assembly %s: %s (%s, %d garment(s), %d bytes)", character_name,
                    target.name, tier, len(wanted), len(blob))
    if changed and character_name not in getattr(model3d._staging, "directories", {}):
        sync_topics.changed_at(character_name)
    out: Dict[str, Any] = {"ok": not errors, "tiers": statuses}
    if errors:
        out["error"] = "; ".join(errors)
    return out


def _input_key(character_name: str, signature: str) -> str:
    """What a build of ``signature`` would read now (both tiers' bare
    revisions + wanted garments) — the failure memo's key."""
    directory = _model3d().get_model3d_dir(character_name)
    bare_meta = bare_meta_of(character_name, directory, signature)
    wanted = _wanted(character_name, bare_meta=bare_meta)
    return json.dumps([[bare_revision(bare_path(directory, signature, t)),
                        _state(wanted, t, character_name=character_name),
                        _hidden_parts(character_name, bare_meta)] for t in TIERS], sort_keys=True)


def schedule(character_name: str, signature: Optional[str] = None, *, retry: bool = False) -> bool:
    """Ask for a background (re)build of the assembled model of ``signature``
    (None = the model the current outfit serves, else the current outfit
    signature). One build per (character, signature) at a time — a request
    while one runs makes it run once more. Inside a staged model operation
    the request waits for that operation's publication. A build that failed
    is not retried with unchanged inputs unless ``retry`` (a manual Build, A181). True if started (or
    deferred). While a World Dev turn defers the character (``world_dev_media``)
    nothing is scheduled — False, recorded for the turn's end."""
    try:
        from app.core import world_dev_media
        # Recorded WITHOUT the signature: a later write of the same turn may have
        # changed the outfit, so the replay re-resolves the serving model.
        if world_dev_media.suppress_if_deferred(character_name, "garment_assembly.schedule",
                                                (None,), {"retry": retry}):
            return False
        model3d = _model3d()
        if signature is None:
            path = model3d.find_model3d_serving(character_name)[0]
            if path is None:
                from app.core.model_refs import current_outfit_state
                signature = current_outfit_state(character_name)[2]
            else:
                signature = path.stem
        if not isinstance(signature, str) or not signature or any(c in signature for c in ("/", "\\", "\0")) \
                or signature in (".", ".."):
            return False
        if character_name in getattr(model3d._staging, "directories", {}):
            requests = getattr(model3d._staging, "assembly_requests", {}).get(character_name)
            if requests is None:
                return False
            requests.add(signature)
            return True
        key = (character_name, signature)
        if retry:
            _failed.pop(key, None)
            _errors.pop(key, None)
        directory = model3d.get_model3d_dir(character_name)
        if not _wanted_for(character_name, directory, signature) and not any(
                p.exists() for t in TIERS
                for p in (assembled_path(directory, signature, t),
                          assembled_path(directory, signature, t).with_suffix(".json"))):
            return False  # nothing to build and nothing to take away: no thread
        if key in _failed and _failed.get(key) == _input_key(character_name, signature):
            return False
        with _lock:
            if key in _building:
                _again.add(key)
                _ensure_workers_locked()
                return False
            _building.add(key)
        _submit(key)
        return True
    except Exception:  # noqa: BLE001 — a schedule request never breaks its caller
        logger.exception("Garment assembly %s: schedule failed", character_name)
        return False


def _ensure_workers_locked() -> None:
    """Start workers while fewer than ``MAX_WORKERS`` are alive (a worker that died is replaced). Holds ``_lock``."""
    _workers[:] = [w for w in _workers if w.is_alive()]
    while len(_workers) < MAX_WORKERS:
        _worker_seq[0] += 1
        w = threading.Thread(target=_worker, daemon=True, name=f"garment-assembly-{_worker_seq[0]}")
        _workers.append(w)
        w.start()


def _submit(key: Tuple[str, str]) -> None:
    """Queue ``key`` for the worker pool and make sure the pool runs."""
    with _lock:
        _queued.add(key)
        _queue.put(key)
        _ensure_workers_locked()


def _worker() -> None:
    while True:
        key = _queue.get()
        with _lock:
            _queued.discard(key)
        try:
            _run(key)
        except Exception:  # noqa: BLE001 — _run already left the in-flight set; the worker keeps serving
            logger.exception("Garment assembly %s: worker error", key[0])
        finally:
            _queue.task_done()


def _run(key: Tuple[str, str]) -> None:
    character_name, signature = key
    try:
        while True:
            with _lock:
                _again.discard(key)
            try:
                inputs = _input_key(character_name, signature)
                result = assemble(character_name, signature)
            except Exception as e:  # noqa: BLE001
                logger.warning("Garment assembly %s/%s failed: %s", character_name, signature, e)
                result, inputs = {"ok": False, "error": str(e)}, ""
            if result.get("ok"):
                _failed.pop(key, None)
                _errors.pop(key, None)
            elif inputs:
                _failed[key] = inputs
                _errors[key] = str(result.get("error") or "failed")
            with _lock:
                # Leave the in-flight set in the same critical section that
                # saw no new request, so no request falls between the two.
                if key not in _again:
                    _building.discard(key)
                    return
    except BaseException:
        with _lock:
            _building.discard(key)
            _again.discard(key)
        raise


def wait_for(character_name: str, signature: str, timeout: float = 300.0) -> bool:
    """Block until no background build of ``(character_name, signature)`` runs. True when it is done. The
    ``timeout`` counts from when a worker takes the build: time spent waiting in the pool's queue behind other
    characters' builds does not use it up."""
    import time
    key = (character_name, signature)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with _lock:
            if key not in _building:
                return True
            if key in _queued:
                deadline = time.monotonic() + timeout
        time.sleep(0.05)
    return False


def failure(character_name: str, signature: str) -> str:
    """The error of the last build of ``signature`` when it failed and its inputs are still the same, else ""
    (A181: the Build's assembly step reports it instead of a silent bare figure). Never raises."""
    key = (character_name, signature)
    try:
        if key in _failed and _failed.get(key) == _input_key(character_name, signature):
            return _errors.get(key, "failed")
    except Exception:  # noqa: BLE001
        logger.debug("Garment assembly %s: failure not read", character_name, exc_info=True)
    return ""


def wait_idle(timeout: float = 30.0) -> bool:
    """Block until no background build runs (smokes, shutdown). True when idle."""
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with _lock:
            if not _building:
                return True
        time.sleep(0.02)
    return False
