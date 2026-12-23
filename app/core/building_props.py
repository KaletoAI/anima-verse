"""Backdrop buildings (Paket 5 stage 3): houses nobody enters, without a place.

A backdrop building is an ordinary world prop whose library prop carries a
``building`` spec — a hull (style, outline, storeys) or a stack of living boxes.
Placement, blocking, undo and rain are the world prop's; per placement it adds
``building: {signs?, window_glow?}``.

The prop id is a hash of the spec: equal buildings share one prop (and one
model on the GPU), and an undo finds or rebuilds exactly the building it needs.
A hull stands at once as a server-written box (state "rough"); Blender's full
hull ("full") replaces it in the background. A stack is written complete.
"""
import copy
import hashlib
import json
import math
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core import building_far, building_mesh, stack_mesh, variant_base, write_gate
from app.core.log import get_logger

logger = get_logger(__name__)
TAG = "backdrop"
STOREYS = (1, 30)
STOREY_M = 3.0
SIDE_M = (3.0, 60.0)
POLYGON_MAX = 24
EDGE_MIN_M = 1.0
#: Seeds a building without one of its own draws from: neighbours differ, and a
#: quarter of sixty still shares its models.
AUTO_SEEDS = 4
STACK_GLOW = {"fraction": 0.35, "palette": "colorful"}
_FORMAT = 1


# ── The spec ────────────────────────────────────────────────────────────

def rectangle(width: float, depth: float) -> List[List[float]]:
    """Edge 0 = back (-z), 1 = +x, 2 = front (+z), 3 = -x."""
    x, z = round(width / 2, 3), round(depth / 2, 3)
    return [[-x, -z], [x, -z], [x, z], [-x, z]]


def check_outline(raw: Any) -> List[List[float]]:
    """STRICT: a simple polygon in metres around the building's point."""
    from app.core.world_geometry import polygon_self_intersects
    if not isinstance(raw, list) or not 3 <= len(raw) <= POLYGON_MAX:
        raise ValueError(f"'polygon' must be a list of 3…{POLYGON_MAX} [x, z] points")
    ring = []
    for point in raw:
        if (not isinstance(point, (list, tuple)) or len(point) != 2 or any(
                isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in point)):
            raise ValueError("'polygon' points must be [x, z] numbers")
        ring.append([round(float(v), 3) + 0.0 for v in point])
    if ring[0] == ring[-1]:
        ring.pop()
    if len(ring) < 3 or polygon_self_intersects(ring):
        raise ValueError("'polygon' must not cross itself")
    for i, a in enumerate(ring):
        if math.dist(a, ring[(i + 1) % len(ring)]) < EDGE_MIN_M:
            raise ValueError(f"'polygon' edge {i} is shorter than {EDGE_MIN_M:g} m")
    for axis in (0, 1):
        values = [p[axis] for p in ring]
        if not SIDE_M[0] <= max(values) - min(values) <= SIDE_M[1]:
            raise ValueError(f"'polygon' must measure {SIDE_M[0]:g}…{SIDE_M[1]:g} m along x and z")
        if min(values) > 0 or max(values) < 0:
            raise ValueError("'polygon' is in metres around x/z — the point must lie within its extent")
    return ring


def _whole(raw: Dict[str, Any], key: str, low: int, high: int) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"'{key}' must be a whole number {low}…{high}")
    return value


def check_stack(raw: Dict[str, Any], seed: int = 0) -> Dict[str, Any]:
    """STRICT: the canonical stack spec."""
    module = raw.get("module")
    if not isinstance(module, str) or module not in stack_mesh.MODULES:
        raise ValueError(f"'module' {module!r} is none of " + ", ".join(stack_mesh.MODULES))
    spec: Dict[str, Any] = {"kind": "stack", "module": module}
    for key, (low, high) in stack_mesh.LIMITS.items():
        spec[key] = _whole(raw, key, low, high)
    gap = raw.get("gap_m", 0.1)
    if isinstance(gap, bool) or not isinstance(gap, (int, float)) or not stack_mesh.GAP_M[0] <= gap <= stack_mesh.GAP_M[1]:
        raise ValueError(f"'gap_m' must be {stack_mesh.GAP_M[0]:g}…{stack_mesh.GAP_M[1]:g} m")
    spec["gap_m"] = round(float(gap), 3)
    for key in ("stairs", "walkways"):
        value = raw.get(key, False)
        if not isinstance(value, bool):
            raise ValueError(f"'{key}' must be true or false")
        spec[key] = value
    colors = raw.get("colors") or (stack_mesh.CAPSULE_COLORS if module == "capsule" else stack_mesh.COLORS)
    if (not isinstance(colors, list) or not 1 <= len(colors) <= 6 or not all(
            isinstance(c, str) and len(c) == 7 and c[0] == "#" and all(d in "0123456789abcdefABCDEF" for d in c[1:])
            for c in colors)):
        raise ValueError("'colors' must be a list of 1…6 colours #rrggbb")
    spec["colors"] = [c.lower() for c in colors]
    spec["seed"] = _whole(raw, "seed", 0, 2 ** 31 - 1) if raw.get("seed") is not None else seed
    return spec


def check_hull(raw: Dict[str, Any]) -> Dict[str, Any]:
    """STRICT: the canonical hull spec from {style, storeys, outline, seed, overrides}."""
    from app.core import hull_styles
    styles = hull_styles.load_styles()
    style = raw.get("style")
    if not isinstance(style, str) or style not in styles:
        raise ValueError(f"unknown style {style!r} — one of: " + ", ".join(sorted(styles)))
    storeys = _whole(raw, "storeys", *STOREYS)
    ring = check_outline(raw.get("outline"))
    seed = _whole(raw, "seed", 0, 2 ** 31 - 1)
    overrides = dict(raw.get("overrides") or {})
    forms = (styles[style].get("roof") or {}).get("forms") or ["flat"]
    if overrides.get("roof_form") is not None and overrides["roof_form"] not in forms:
        raise ValueError(f"roof_form {overrides['roof_form']!r} is not allowed for style {style} — one of: "
                         + ", ".join(forms))
    overrides.setdefault("roof_form", forms[0])
    spec = {"kind": "hull", "style": style, "storeys": storeys, "outline": ring, "seed": seed, "overrides": overrides}
    stored = _description(spec)["overrides"]
    for key, value in overrides.items():
        kept = {k: stored.get(key, {}).get(k) for k in value} if isinstance(value, dict) else stored.get(key)
        if kept != value:
            raise ValueError(f"{key} {value!r} is not accepted for style {style}")
    return spec


def _description(spec: Dict[str, Any]) -> Dict[str, Any]:
    """The hull description the shared pipeline builds."""
    from app.core import hull_styles
    return hull_styles.validate_description(
        {"style": spec["style"], "seed": spec["seed"], "overrides": {
            **spec["overrides"], "storeys_total": spec["storeys"], "filler_windows": True, "blind_windows": True}},
        hull_styles.load_styles())


def prop_id_of(spec: Dict[str, Any]) -> str:
    """The id of a spec's prop. A style of the world counts with its content:
    after set_building_style the next update of a building shows the new look."""
    from app.core import hull_styles
    basis: List[Any] = [_FORMAT, spec]
    if spec["kind"] == "hull":
        basis.append(hull_styles.world_style(spec["style"]))
    return "bld-" + hashlib.sha256(json.dumps(basis, sort_keys=True).encode()).hexdigest()[:12]


def auto_seed(x: float, z: float) -> int:
    return int(hashlib.sha256(f"{x:.2f}:{z:.2f}".encode()).hexdigest()[:6], 16) % AUTO_SEEDS


# ── Reads ───────────────────────────────────────────────────────────────

def record(prop_id: str) -> Optional[Dict[str, Any]]:
    """{spec, state} of a building prop, None for every other prop."""
    from app.core import props
    meta = props.read_sidecar(prop_id, read_only=True) if props.safe_prop_id(prop_id) == prop_id else {}
    return of_meta(meta)


def of_meta(meta: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    from app.core.props import VARIANTS_KEY
    entries = (meta or {}).get(VARIANTS_KEY) or []
    found = entries[0].get("building") if entries and isinstance(entries[0], dict) else None
    return found if isinstance(found, dict) and isinstance(found.get("spec"), dict) else None


def outline_of(spec: Dict[str, Any]) -> List[List[float]]:
    return stack_mesh.outline(spec) if spec["kind"] == "stack" else spec["outline"]


def storeys_of(spec: Dict[str, Any]) -> int:
    return spec["levels"] if spec["kind"] == "stack" else spec["storeys"]


def is_rectangle(ring: List[List[float]]) -> bool:
    """A rectangle centred on the building's point, along its axes."""
    if len(ring) != 4:
        return False
    return sorted(map(tuple, ring)) == sorted(map(tuple, rectangle(2 * abs(ring[0][0]), 2 * abs(ring[0][1]))))


def world_ring(spec: Dict[str, Any], x: float, z: float, yaw: float) -> List[Tuple[float, float]]:
    from app.core.world_geometry import local_to_world
    return [tuple(local_to_world(px, pz, x, z, yaw)) for px, pz in outline_of(spec)]


def reach_ring(spec: Dict[str, Any], x: float, z: float, yaw: float, inset: float = 0.0) -> List[Tuple[float, float]]:
    """The world box of a stack WITH its walkways and stairs, which hang over
    the outline that blocks; [] when nothing does."""
    from app.core.world_geometry import local_to_world
    box = stack_mesh.reach(spec) if spec["kind"] == "stack" else None
    if not box:
        return []
    x0, z0, x1, z1 = box[0] + inset, box[1] + inset, box[2] - inset, box[3] - inset
    return [tuple(local_to_world(px, pz, x, z, yaw)) for px, pz in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))]


def shell(spec: Dict[str, Any]) -> Dict[str, Any]:
    """The walls a sign hangs on (``facade_signs.shell``)."""
    from app.core import facade_signs, hull_styles
    from app.core.scene_recipe import _ring_ccw
    if spec["kind"] == "stack":
        height = stack_mesh.MODULES[spec["module"]][1]
        ring = outline_of(spec)
        levels = [{"level": n, "ring": ring, "ccw": _ring_ccw(ring), "outer": .06, "floor_y": n * height,
                   "top_y": (n + 1) * height} for n in range(spec["levels"])]
        return {"levels": levels, "roof_form": "flat", "parapet": False, "wall_m": 0.0, "roof_lift": 0.0,
                "walkway_edges": ([2] + ([0] if spec["rows"] > 1 else [])) if spec["walkways"] else []}
    style = hull_styles.get_style(spec["style"]) or {}
    ring = _wall_ring(spec, style)
    return facade_signs.shell(lambda _n: ring, spec["storeys"], STOREY_M, style, spec["overrides"]["roof_form"],
                              bool(spec["overrides"].get("shopfront")))


def _wall_ring(spec: Dict[str, Any], style: Dict[str, Any]) -> List[List[float]]:
    """The plan line whose OUTER wall face is the outline: neighbours touch. A
    party wall has no facade in front of the plan line."""
    from app.core.hull_walls import wall_offsets
    if not style:
        return spec["outline"]
    party = (spec.get("overrides") or {}).get("party_edges") or []
    return building_mesh.inset_edges(spec["outline"], [
        0.0 if i in party else wall_offsets(style, 0)[1] for i in range(len(spec["outline"]))])


def door_edge(spec: Dict[str, Any]) -> Optional[int]:
    """The wall with the house door: the one that faces the front most."""
    from app.core import facade_signs
    from app.core.scene_recipe import _ring_ccw
    ring = spec["outline"]
    party = set(spec["overrides"].get("party_edges") or [])
    free = [w for w in facade_signs.walls({"levels": [{"ring": ring, "ccw": _ring_ccw(ring)}]})
            if w["index"] not in party and w["length"] >= 2.0]
    return max(free, key=lambda w: (round(w["normal"][1], 3), w["length"]))["index"] if free else None


def describe(prop_id: str) -> str:
    """"beton_neon · 12 storeys · 12×10 m · party edges 1,3 · rough" for the listings."""
    found = record(prop_id)
    if not found:
        return ""
    spec, ring = found["spec"], outline_of(found["spec"])
    side = "×".join(f"{max(p[i] for p in ring) - min(p[i] for p in ring):.4g}" for i in (0, 1))
    if spec["kind"] == "stack":
        text = (f"stack of {spec['module']} {spec['columns']}×{spec['rows']}×{spec['levels']} · {side} m"
                + (" · walkways" if spec["walkways"] else "") + (" · stairs" if spec["stairs"] else ""))
    else:
        over = spec["overrides"]
        text = (f"{spec['style']} · {spec['storeys']} storeys · {side} m"
                + (f" ({len(ring)} corners)" if not is_rectangle(ring) else "")
                + (" · party edges " + ",".join(map(str, over["party_edges"])) if over.get("party_edges") else "")
                + (" · shop front" if over.get("shopfront") else ""))
    if found.get("state") == "rough":
        text += " · rough box" + (" (full hull is being built)" if prop_id in pending() else "")
        error = _errors.get(prop_id)
        if error:
            text += f" (build failed: {error})"
    return text


#: How many different patterns of lit windows the buildings of a world show.
GLOW_PATTERNS = 8


def glow_of(spec: Dict[str, Any], own: Any, placement_id: str) -> Optional[Dict[str, Any]]:
    """The payload's ``window_glow`` block of one placed building."""
    from app.core import hull_styles, window_glow
    base = STACK_GLOW if spec["kind"] == "stack" else (hull_styles.get_style(spec["style"]) or {}).get("window_glow")
    # A handful of patterns, not one per house: equal glass shares its material in the client.
    glow = window_glow.resolve(base, own, f"building:{sum(placement_id.encode()) % GLOW_PATTERNS}")
    if glow:
        glow["cells"] = True
    return glow


def clean_placement(raw: Any) -> Optional[Dict[str, Any]]:
    """FORGIVING: what one placement stores beside its row, None = nothing."""
    from app.core import facade_signs, window_glow
    if not isinstance(raw, dict):
        return None
    out: Dict[str, Any] = {}
    signs = facade_signs.sanitize(raw.get("signs"))
    if signs:
        out["signs"] = signs
    glow = window_glow.sanitize(raw.get("window_glow"))
    if glow:
        out["window_glow"] = glow
    return out or None


def placed() -> List[Dict[str, Any]]:
    """[{row, spec, state}] of every backdrop building of the world."""
    from app.models.world_props import list_world_props
    cache: Dict[str, Any] = {}
    out = []
    for row in list_world_props():
        pid = row["prop_id"]
        if pid not in cache:
            cache[pid] = record(pid)
        if cache[pid]:
            out.append({"row": row, **cache[pid]})
    return out


def with_clear(spec: Dict[str, Any], signs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The spec whose hull hangs no fitting where a sign covers the wall."""
    from app.core import facade_signs
    spec = {k: v for k, v in spec.items() if k != "clear"}
    if spec["kind"] == "hull":
        spans = facade_signs.clear_spans(signs, shell(spec))
        if spans:
            spec["clear"] = [{k: round(v, 2) if isinstance(v, float) else v for k, v in s.items()} for s in spans]
    return spec


def save(data: Dict[str, Any], placement_id: Optional[str] = None) -> Dict[str, Any]:
    """The map editor's write: ``{spec, x, z, yaw_deg, blocks, signs, window_glow}``
    → the stored row. ValueError for a bad value, GoneError for a removed one."""
    from app.core import facade_signs, window_glow
    from app.models.world_props import delete_world_prop, list_world_props, save_world_prop
    raw = data.get("spec")
    if not isinstance(raw, dict):
        raise ValueError("'spec' must be an object")
    for key in ("x", "z"):
        if isinstance(data.get(key), bool) or not isinstance(data.get(key), (int, float)) or not math.isfinite(data[key]):
            raise ValueError(f"'{key}' must be a number")
    seed = auto_seed(data["x"], data["z"])
    spec = (check_stack(raw, seed) if raw.get("kind") == "stack"
            else check_hull({**raw, "seed": seed if raw.get("seed") is None else raw["seed"]}))
    if data.get("window_glow"):
        window_glow.check(data["window_glow"])
    signs = [facade_signs.check_entry(s) for s in data.get("signs") or []]
    if len(signs) > facade_signs.MAX_SIGNS:
        raise ValueError(f"at most {facade_signs.MAX_SIGNS} signs on one building")
    before = next((r for r in list_world_props() if r["id"] == placement_id), None) if placement_id else None
    pid, _new = ensure(with_clear(spec, facade_signs.with_ids(signs)))
    row = save_world_prop({**({"id": placement_id} if placement_id else {}), "prop_id": pid, "x": data["x"], "z": data["z"],
                           "yaw_deg": data.get("yaw_deg") or 0, "offset_y": (before or {}).get("offset_y", 0),
                           "blocks": data.get("blocks"), "shelter": (before or {}).get("shelter"),
                           "building": {"signs": signs, "window_glow": data.get("window_glow")}},
                          must_exist=bool(placement_id))
    if before and before["prop_id"] != pid:
        sweep_idle([before["prop_id"]])
    request_full([pid])
    return row


def sweep_idle(prop_ids: Optional[List[str]] = None) -> List[str]:
    """``sweep`` outside World Dev: an open run's undo may still need a model."""
    from app.core import world_dev_runs
    return [] if world_dev_runs.open_run() else sweep(prop_ids)


# ── Build ───────────────────────────────────────────────────────────────

def ensure(spec: Dict[str, Any]) -> Tuple[str, bool]:
    """(prop id, created) — the library prop of a CHECKED spec, built rough (a
    stack: complete) when the world has none yet."""
    from app.core import props
    pid = prop_id_of(spec)
    if record(pid):
        return pid, False
    what = ("Stack " + spec["module"] if spec["kind"] == "stack"
            else f"Building {spec['style']} {spec['storeys']} storeys")
    if not props.read_sidecar(pid, read_only=True):
        props.create_prop(name=what, category="buildings", tags=["building", TAG], description=what,
                          source="building_build", mount="floor", prop_id=pid, width_m=1, depth_m=1, height_m=1)
    try:
        if spec["kind"] == "stack":
            _publish(pid, spec, "full", *_stack_tiers(spec))
        else:
            _publish(pid, spec, "rough", *_rough_tiers(spec))
    except Exception:
        props.delete_prop(pid)
        raise
    return pid, True


def _stack_tiers(spec: Dict[str, Any]):
    with tempfile.TemporaryDirectory(prefix="av-stack-") as temporary:
        materials = stack_mesh.materials(spec, Path(temporary))
        tiers = {tier: stack_mesh.build_parts(spec, full=tier == "full") for tier in ("full", "low")}
        box = building_mesh.extents([p for parts in tiers.values() for part in parts for p in part["vertices"]])
        return {tier: building_mesh.pack(parts + building_mesh.keepers(box, "frame"), materials, name="stack")
                for tier, parts in tiers.items()}, box


def _rough_tiers(spec: Dict[str, Any]):
    from app.core import hull_styles
    parts, materials = building_mesh.rough_hull(
        spec["outline"], spec["storeys"], STOREY_M, hull_styles.get_style(spec["style"]), spec["overrides"], door_edge(spec))
    box = building_mesh.extents([p for part in parts for p in part["vertices"]])
    blob = building_mesh.pack(parts + building_mesh.keepers(box, "wall"), materials, name="rough")
    return {"full": blob, "low": blob}, box


@write_gate.writing()
def _publish(prop_id: str, spec: Dict[str, Any], state: str, blobs: Dict[str, bytes], box) -> None:
    from app.core import props
    from app.core.scene_recipe import invalidate_prop_lib_token
    hx, hz, floor, top = box
    low = building_far.without_relief(blobs["low"])
    blobs = {"full": blobs["full"], "low": low, "far": building_far.far(low)}
    props.save_building(prop_id, {"spec": copy.deepcopy(spec), "state": state}, blobs,
                        {"width_m": 2 * hx, "depth_m": 2 * hz, "height_m": top - floor}, floor)
    invalidate_prop_lib_token()


def full_job(spec: Dict[str, Any], tex_dir: Path) -> Dict[str, Any]:
    """The Blender job of the full hull: the shared hull pipeline over a place
    that exists only here, plus the skirt and the box both tiers share."""
    from app.core import hull_model, hull_styles
    style = hull_styles.get_style(spec["style"])
    edge = door_edge(spec)
    map3d: Dict[str, Any] = {"outline": _wall_ring(spec, style), "storey_height_m": STOREY_M,
                             "hull_openings": [] if edge is None else [
                                 {"type": "door", "level": 0, "edge": edge, "at": .5, "width_m": 1.0, "height_m": 2.1}]}
    if spec.get("clear"):
        map3d["sign_spans"] = spec["clear"]
    job = hull_model.build_job("backdrop", _description(spec), tex_dir=tex_dir, location={
        "id": "backdrop", "name": "backdrop", "map3d": map3d,
        "rooms": [{"id": "__floor__0", "level": 0, "name": "", "description": "", "activities": []}]})
    if not job.get("ok", True):
        raise ValueError(job.get("error") or "hull build failed")
    slot = next((m["name"] for m in job["materials"] if m["name"] == "wall_ground"), "wall")
    extra = building_mesh.skirt(spec["outline"], slot)
    points = [[x, z, -y] for tier in job["tiers"].values() for mesh in tier["meshes"] for x, y, z in mesh["vertices"]]
    points += [p for part in extra for p in part["vertices"]]
    job["box"] = building_mesh.extents(points)
    for tier, payload in job["tiers"].items():
        for part in extra + building_mesh.keepers(job["box"], slot):
            payload["meshes"].append({
                "name": f"hull_{tier}_{part['tag']}", "material": slot, "faces": part["faces"], "uvs": part["uvs"],
                "colors": part["colors"], "vertices": [[x, -z, y] for x, y, z in part["vertices"]]})
    return job


def build_full(prop_id: str) -> None:
    """Build and publish the full hull (blocking). Raises with the reason."""
    from app.blender import runner
    from app.core.hull_util import timeout_s
    found = record(prop_id)
    if not found:
        raise ValueError("the building is gone")
    if found["spec"]["kind"] != "hull":
        return
    if not runner.is_available():
        raise ValueError("Blender is not available")
    with tempfile.TemporaryDirectory(prefix="av-building-") as temporary:
        directory = Path(temporary)
        job = full_job(found["spec"], directory / "textures")
        job_file, out = directory / "job.json", directory / "out"
        job_file.write_text(json.dumps(job, sort_keys=True), encoding="utf-8")
        out.mkdir()
        result = runner.run("hull_build", inputs={"job": job_file, **job["textures"]}, out_dir=out, timeout_s=timeout_s())
        files = {tier: Path((result.get("outputs") or {}).get(tier) or "") for tier in ("full", "low")}
        if not result.get("ok") or not all(f.is_file() for f in files.values()):
            raise ValueError(str(result.get("error") or "no model was produced"))
        with write_gate.writing():
            if record(prop_id):  # a discarded run may have removed it meanwhile
                _publish(prop_id, found["spec"], "full", {t: f.read_bytes() for t, f in files.items()}, job["box"])


_queue: List[str] = []
_errors: Dict[str, str] = {}
_lock = threading.Lock()
_active: Optional[str] = None
_working = False


def pending() -> List[str]:
    with _lock:
        return [*([_active] if _active else []), *_queue]


def request_full(prop_ids: List[str], *, by_hand: bool = False) -> List[str]:
    """Queue the full hull of every rough building named; one worker builds
    them one after the other. Returns what was queued. A building a variant
    carries is left out unless somebody asks for the hulls (``by_hand``):
    the base's comes with a sync."""
    global _working
    wanted = [p for p in dict.fromkeys(prop_ids) if (record(p) or {}).get("state") == "rough"
              and (by_hand or not variant_base.carried("prop", p))]
    with _lock:
        fresh = [p for p in wanted if p not in _queue and p != _active]
        _queue.extend(fresh)
        for pid in fresh:
            _errors.pop(pid, None)
        start = bool(_queue) and not _working
        _working = _working or start
    if start:
        threading.Thread(target=_work, name="building-hulls", daemon=True).start()
    return fresh


def _work() -> None:
    global _active, _working
    from app.core.task_queue import get_task_queue
    while True:
        with _lock:
            if not _queue:
                _active, _working = None, False
                return
            _active = _queue.pop(0)
        task_id, error = "", ""
        if not record(_active):
            continue
        try:
            task_id = get_task_queue().track_start("model3d_generation", f"Building: {describe(_active)}", start_running=True)
        except Exception:  # noqa: BLE001 — the queue row is only a display
            pass
        try:
            build_full(_active)
        except Exception as exc:  # noqa: BLE001 — reported in the listings
            error = str(exc) or type(exc).__name__
            logger.warning("Full hull of %s failed: %s", _active, error)
        with _lock:
            if error:
                _errors[_active] = error
        if task_id:
            try:
                get_task_queue().track_finish(task_id, error=error)
            except Exception:  # noqa: BLE001
                pass


def sweep(prop_ids: Optional[List[str]] = None) -> List[str]:
    """Remove building props no placement of this world shows any more."""
    from app.core import props
    from app.models.world_props import list_world_props
    used = {r["prop_id"] for r in list_world_props()}
    names = prop_ids if prop_ids is not None else [p["id"] for p in props.list_props(read_only=True)]
    gone = [p for p in dict.fromkeys(names) if p not in used and record(p)]
    for pid in gone:
        props.delete_prop(pid)
    if gone:
        from app.core.scene_recipe import invalidate_prop_lib_token
        invalidate_prop_lib_token()
    return gone
