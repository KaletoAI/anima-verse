"""Build declarative hull jobs, run Blender and report saved-plan staleness."""
import json
import secrets
from pathlib import Path
import tempfile
from typing import Any, Dict, Iterable, Optional

from app.core import hull_styles, surface_textures, write_gate
from app.core.hull_facts import hull_facts, with_storeys
from app.core.hull_geometry import build_hull, fit_budget
from app.core.hull_mesh import rng
from app.core.boot_steps import step_failed
from app.core.log import get_logger
from app.core.hull_util import timeout_s, tone_to_linear
from app.core.scene_recipe import scene_mesh_placement

logger = get_logger(__name__)
FALLBACK_TONES: Dict[str, str] = {
    "wall": "#a99c86", "wall_ground": "#948774", "plinth": "#68635d",
    "roof": "#675b52", "trim": "#59432e", "door": "#654b32", "chimney": "#82776b",
    "facade_module": "#b8babc",
}


def material_kinds(style: Dict, desc: Dict, location: Dict, levels: list[int]) -> Dict:
    """Resolve floor-plan precedence and stable material slots without mutation."""
    slots = {key: style["materials"][key] for key in hull_styles.MATERIAL_KEYS}
    overrides = desc.get("overrides", {}).get("materials", {})
    slots.update({key: overrides[key] for key in ("roof", "trim", "plinth", "door") if overrides.get(key)})
    plan = location.get("map3d") or {}
    upper = plan.get("wall_kind") or slots["wall"]
    slots["wall"] = upper
    storey_slot, walls = {}, {}
    for n in levels:
        kind = ((plan.get("level_walls") or {}).get(str(n)) or plan.get("wall_kind")
                or (style["materials"]["wall_ground"] if n == 0 else "") or style["materials"]["wall"])
        slot = "wall" if kind == upper else "wall_ground" if n == 0 else f"wall_l{n}"
        slots[slot] = kind
        storey_slot[n], walls[str(n)] = slot, kind
    return {"slots": slots, "storey_slot": storey_slot, "walls": walls}


def resolved_materials(style: Dict) -> frozenset[str]:
    """Return material slots whose non-empty kind resolves to a file on disk."""
    return frozenset(key for key in style["materials"]
                     if style["materials"][key]
                     and (source := surface_textures.base_texture_file(style["materials"][key]))
                     and source.is_file())


def _materials(style: Dict, desc: Dict, tex_dir: Path, resolved: frozenset[str], facts=None) -> tuple:
    """Tint texture copies deterministically and retain their physical UV sizes."""
    from PIL import Image
    materials, textures, sizes = [], {}, {}
    tex_dir.mkdir(parents=True, exist_ok=True)
    for material in style["materials"]:
        if material == "door":
            continue
        if material == "facade_module" and not style["materials"][material]:
            continue
        source = (surface_textures.base_texture_file(style["materials"][material])
                  if material in resolved else None)
        key = None
        color = tone_to_linear(FALLBACK_TONES["wall" if material.startswith("wall_l") else material])
        if source and source.is_file():
            sizes[material] = surface_textures.texture_size_m(source)
            generator = rng(desc["seed"], "tint:wall" if material == "facade_module" or material.startswith("wall_l") else f"tint:{material}")
            tint = (desc["overrides"].get("roof_tint") if material == "roof" else None) or desc["overrides"].get("tint", "#ffffff")
            tint = tint.lstrip("#")
            factors = [int(tint[i:i + 2], 16) / 255 *
                       (1 + generator.uniform(-style["tint_jitter"], style["tint_jitter"]))
                       for i in (0, 2, 4)]
            if style.get("pbr"):
                # One brightness for all channels: three draws would dye bare concrete.
                level = factors[0] / max(1e-6, int(tint[0:2], 16) / 255)
                factors = [int(tint[i:i + 2], 16) / 255 * level for i in (0, 2, 4)]
                materials.append(_pbr_material(material, source, factors, tex_dir, textures))
                continue
            with Image.open(source) as image:
                channels = image.convert("RGB").split()
                tinted = Image.merge("RGB", tuple(channel.point(
                    [max(0, min(255, round(value * factor))) for value in range(256)])
                    for channel, factor in zip(channels, factors)))
                target = tex_dir / f"{material}.png"
                tinted.save(target, format="PNG")
            key = f"texture_{material}"
            textures[key] = str(target)
            color = [1.0, 1.0, 1.0]
        elif style["materials"][material]:
            # An empty kind (an optional slot like wall_ground) is not a defect.
            logger.warning("Hull material %s: missing texture kind %s; using fallback colour",
                           material, style["materials"][material])
        materials.append({"name": material, "texture": key, "color": color,
                          "roughness": 0.8, "alpha": 1.0})
    for material in ("glass", "interior", "blind"):
        materials.append({"name": material, "texture": None,
                          "color": tone_to_linear(style["palette"]["glass" if material == "blind" else material]),
                          "roughness": 0.1 if material in ("glass", "blind") else 0.8,
                          "alpha": 0.6 if material == "glass" else 1.0})
    for material, key in (("window_frame", "frame"), ("shop", "shop"), ("awning", "awning")):
        color = desc["overrides"].get(key + "_color") or style["palette"][key]
        materials.append({"name": material, "texture": None,
                          "color": tone_to_linear(color), "roughness": 0.6, "alpha": 1.0})
    if style.get("fittings"):
        from app.core.hull_fittings import material_specs
        materials.extend(material_specs(style))
    from app.core.door_models import _materials as door_materials
    from app.core.door_styles import load_door_styles
    from app.core.hull_walls import used_door_styles
    catalog = load_door_styles()
    ids = used_door_styles(facts, style, desc) if facts is not None else [style.get('door_style', 'panel')]
    for style_id in ids:
        door = dict(catalog[style_id])
        painted = door['leaf_material'].startswith('#')
        # Only a building's own door texture replaces the door style's leaf: every
        # shipped hull style names a door kind, which would flatten all door styles.
        door['leaf_material'] = (desc.get('overrides', {}).get('materials', {}).get('door')
                                 or door['leaf_material'])
        directory = tex_dir / style_id
        directory.mkdir(parents=True, exist_ok=True)
        entries, images, scales = door_materials(
            door, desc.get('overrides', {}).get('door_color') if painted else None, directory)
        for entry in entries:
            if entry['name'] == 'glass':
                continue  # All door glazing uses the hull's glass slot.
            role = entry['name']
            entry['name'] = f'{role}_{style_id}'
            if entry['texture']:
                old = entry['texture']
                entry['texture'] = f'{old}_{style_id}'
                textures[entry['texture']] = str(images[old])
            if role in scales:
                sizes[entry['name']] = scales[role]
            materials.append(entry)
    return materials, textures, sizes


#: Edge length of the texture copies a ``pbr`` style embeds: a quarter stands
#: in one view, and 512 px over a 2–4 m tile is what its walls can show.
PBR_TEXTURE_PX = 512


def _pbr_material(material: str, source: Path, factors: list, tex_dir: Path, textures: Dict) -> Dict:
    """One material of a ``pbr`` style (Paket 5). The picture stays untinted — the
    tint goes into the vertex colours — so every building of a quarter embeds the
    same bytes and a client can share one texture; normal and roughness/metal
    maps come along where the library has them."""
    from PIL import Image
    entry = {"name": material, "texture": f"texture_{material}", "color": [1.0, 1.0, 1.0],
             "roughness": 0.8, "alpha": 1.0,
             "tint": [round(max(0.0, factor) ** 2.2, 5) for factor in factors]}
    maps = surface_textures.version_maps(source.name)
    for role, file, suffix in (("texture", source, "jpg"), ("normal", maps.get("normal"), "png"),
                               ("orm", maps.get("orm"), "png")):
        if file is None:
            continue
        key = f"{role}_{material}"
        target = tex_dir / f"{key}.{suffix}"
        with Image.open(file) as image:
            image = image.convert("RGB").resize((PBR_TEXTURE_PX, PBR_TEXTURE_PX), Image.LANCZOS)
            image.save(target, **({"quality": 88} if suffix == "jpg" else {}))
        textures[key] = str(target)
        entry[role] = key
    return entry


def _meshes(parts: list, tier: str) -> list:
    """Merge parts by material without losing face-corner attributes."""
    merged = {}
    for part in parts:
        material = part["material"]
        mesh = merged.setdefault(material, {"name": f"hull_{tier}_{material}",
            "material": material, "vertices": [], "faces": [], "uvs": [], "colors": []})
        offset = len(mesh["vertices"])
        mesh["vertices"].extend([[x, -z, y] for x, y, z in part["vertices"]])
        mesh["faces"].extend([[index + offset for index in face] for face in part["faces"]])
        mesh["uvs"].extend(part["uvs"])
        mesh["colors"].extend(part["colors"])
        if material in GLOW_MATERIALS:
            # Paket 3: every corner of a window's glass carries the centre of
            # its night-glow cell in UV2; glass that is no window (door
            # glazing) the never-lit cell.
            from app.core.hull_walls import WINDOW_CELL_NONE, WINDOW_CELLS
            cell = int(part.get("window_cell", WINDOW_CELL_NONE))
            u = (cell + 0.5) / WINDOW_CELLS
            mesh.setdefault("uvs2", []).extend([[u, 0.5] for _ in face] for face in part["faces"])
    return [merged[key] for key in sorted(merged)]


#: The hull materials whose faces glow at night (``window_glow``).
GLOW_MATERIALS = ("glass", "blind")


def build_job(location_id: str, description: Any, location: Optional[Dict] = None,
              *, tex_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Return finished Blender meshes and tinted inputs for both hull tiers."""
    if location is None:
        from app.models.world import get_location_by_id
        location = get_location_by_id(location_id)
    if location is None:
        return {"ok": False, "error": "not_found"}
    styles = hull_styles.load_styles()
    raw_style = description.get("style") if isinstance(description, dict) else None
    style_ok = raw_style is None or (isinstance(raw_style, str) and raw_style in styles)
    desc = hull_styles.validate_description(description, styles) if style_ok else None
    # The facts of THIS hull: its style picks the doors it draws (and fingerprints).
    facts = hull_facts(location, location_id, description=desc)
    if not facts["ok"]:
        return facts
    if not style_ok:
        return {"ok": False, "error": "unknown_style"}
    style = styles.get(desc["style"])
    if style is None:
        return {"ok": False, "error": "unknown_style"}
    directory = Path(tex_dir) if tex_dir is not None else Path(tempfile.mkdtemp(prefix="av-hull-textures-"))
    if style.get("fittings") and (location.get("map3d") or {}).get("facade_signs"):  # what keeps clear of them
        from app.core import facade_signs
        facts["sign_spans"] = facade_signs.clear_spans(
            location["map3d"]["facade_signs"],
            facade_signs.location_shell({**location, "map3d": {**location["map3d"], "hull_description": desc}}))
    elif (location.get("map3d") or {}).get("sign_spans"):  # a backdrop building knows its spans already
        facts["sign_spans"] = location["map3d"]["sign_spans"]
    levels = with_storeys(facts, desc["overrides"].get("storeys_total", 0))["levels"]
    kinds = material_kinds(style, desc, location, [level["level"] for level in levels])
    style = {**style, "materials": kinds["slots"], "storey_slot": kinds["storey_slot"]}
    resolved = resolved_materials(style)
    materials, textures, sizes = _materials(style, desc, directory, resolved, facts)
    try:
        fitted = fit_budget(facts, style, desc, uv_sizes=sizes, resolved=resolved)
    except ValueError as error:
        if str(error) == "hull too large":
            return {"ok": False, "error": "too_large"}
        raise
    tiers, placement = {}, {}
    for tier in ("full", "low"):
        geometry = build_hull(facts, style, fitted, tier=tier, uv_sizes=sizes, resolved=resolved)
        tiers[tier] = {"meshes": _meshes(geometry["parts"], tier)}
        placement[tier] = scene_mesh_placement(location, geometry["bounds"]["min"],
                                               geometry["bounds"]["max"])
        if tier == "full":
            padding = geometry["padding_m"]
    return {"kind": "hull", "location_id": location_id, "description": desc,
            "ornament_density_used": fitted["overrides"]["ornament_density"],
            "style_id": desc["style"], "fingerprint": facts["fingerprint"],
            "tiers": tiers, "materials": materials, "textures": textures,
            "extras": {"interior_cutout_padding_m": padding},
            "export": {"full": "hull_full.glb", "low": "hull_low.glb"},
            "placement": placement, "walls": kinds["walls"]}


def generate_hull(location_id: str, description: Any, *,
                  keep: Iterable[str] = ()) -> Dict[str, Any]:
    """Build and pin both gallery tiers synchronously without changing the location.

    Earlier hull builds are removed, except the files named in ``keep``."""
    from app.blender import runner
    from app.core.location_model3d import hull_builds, save_hull_model
    if not runner.is_available():
        return {"ok": False, "error": "blender_unavailable"}
    changed = write_gate.watch(lambda: hull_builds(location_id))
    with tempfile.TemporaryDirectory(prefix="av-hull-") as temporary:
        directory = Path(temporary)
        job = build_job(location_id, description, tex_dir=directory / "textures")
        if not job.get("ok", True):
            return job
        job_file = directory / "job.json"
        job_file.write_text(json.dumps(job, sort_keys=True), encoding="utf-8")
        out_dir = directory / "out"
        out_dir.mkdir()
        result = runner.run("hull_build", inputs={"job": job_file, **job["textures"]},
                            out_dir=out_dir, timeout_s=timeout_s())
        if not result.get("ok"):
            return {"ok": False, "error": str(result.get("error") or "build failed")}
        outputs = result.get("outputs") or {}
        files = {tier: Path(outputs.get(tier) or "") for tier in ("full", "low")}
        if not all(file.is_file() for file in files.values()):
            return {"ok": False, "error": "no glb produced"}
        with write_gate.writing():
            if changed():
                return {"ok": False, "error": "the hull was replaced during the build"}
            meta = save_hull_model(location_id, files["full"].read_bytes(), files["low"].read_bytes(),
                placement_full=job["placement"]["full"], placement_low=job["placement"]["low"],
                description=job["description"], fingerprint=job["fingerprint"], style_id=job["style_id"], walls=job["walls"], keep=keep)
    return {"ok": True, "error": "", "meta": meta}


def trigger_hull_generation(location_id: str, description: Any) -> bool:
    """Launch one tracked daemon build using the gallery job guard."""
    import threading
    from app.core.location_model3d import claim_job, release_job
    if not claim_job(location_id, kind="hull"):
        return False

    def _run() -> None:
        task_id, error = "", ""
        try:
            from app.core.task_queue import get_task_queue
            from app.models.world import get_location_by_id
            label = str((get_location_by_id(location_id) or {}).get("name") or location_id)
            try:
                task_id = get_task_queue().track_start(
                    "model3d_generation", f"Hull: {label}", start_running=True)
            except Exception:
                task_id = ""
            result = generate_hull(location_id, description)
            error = "" if result.get("ok") else str(result.get("error") or "failed")
        except Exception as exception:
            error = str(exception)
            logger.exception("Hull generation for %s failed", location_id)
        finally:
            if task_id:
                try:
                    get_task_queue().track_finish(task_id, error=error)
                except Exception:
                    logger.exception("Could not finish hull task %s", task_id)
            release_job(location_id, kind="hull")

    try:
        threading.Thread(target=_run, daemon=True).start()
    except Exception:
        release_job(location_id, kind="hull")
        raise
    return True


def active_description(location_id: str) -> Optional[Dict[str, Any]]:
    """The description the ACTIVE hull was built with; None without one."""
    from app.core import location_model3d
    from app.core.model_store import DEFAULT_TIER, read_sidecar
    owner = location_model3d._owner_id(location_id)
    gallery = location_model3d._gallery(owner) if owner else None
    selected = gallery.find(DEFAULT_TIER, fallback=False) if gallery else None
    meta = read_sidecar(selected) if selected else {}
    found = (meta.get("hull") or {}).get("description") if meta.get("plan_hull") else None
    return found if isinstance(found, dict) else None


def hull_status(location_id: str) -> Dict[str, Any]:
    """Compare the active full hull's stored fingerprint with current geometry."""
    from app.core import location_model3d
    from app.core.model_store import DEFAULT_TIER, read_sidecar
    from app.models.world import get_location_by_id
    location = get_location_by_id(location_id)
    owner = location_model3d._owner_id(location_id)
    gallery = location_model3d._gallery(owner) if owner else None
    selected = gallery.find(DEFAULT_TIER, fallback=False) if gallery else None
    meta = read_sidecar(selected) if selected else {}
    active = bool(meta.get("plan_hull"))
    hull = meta.get("hull") or {}
    # Measured against the ACTIVE hull's own description, as it was built.
    facts = hull_facts(location, location_id,
                       description=hull.get("description") if active else None)
    built = hull.get("fingerprint", "")
    current = facts.get("fingerprint", "")
    return {"ok": facts["ok"], "error": facts.get("error", ""),
            "storeys_plan": len(facts["levels"]) if facts["ok"] else 0,
            "filler_levels": sum(bool(level.get("filler")) for level in facts["levels"]) if facts["ok"] else 0,
            "has_hull": bool(gallery and any(read_sidecar(file).get("plan_hull") for file in gallery.files())),
            "active": active, "stale": active and built != current,
            "built_fingerprint": built, "current_fingerprint": current,
            "description": hull.get("description"), "pending": location_model3d.is_pending(location_id)}


def propose_hull(location_id: str) -> Dict[str, Any]:
    """Suggest a validated building style with one LLM call, or fresh defaults."""
    from app.models.world import get_location_by_id
    from app.core.hull_util import parse_json, oriented_bbox
    location = get_location_by_id(location_id)
    facts = hull_facts(location, location_id)
    if not facts["ok"]:
        return facts
    styles = hull_styles.load_styles()
    listing = [{"id": key, "name": style["name"], "description": style["description"]}
               for key, style in styles.items()]
    name = str(location.get("name") or location_id)
    description = {"style": "steinhaus", "seed": secrets.randbelow(2**31),
                   "overrides": {"ornament_density": 0.5}}
    used_llm = False
    try:
        from app.core.llm_router import llm_call
        from app.core.prompt_templates import render_task
        rectangle = oriented_bbox(facts["levels"][0]["outline"])
        system_prompt, user_prompt = render_task(
            "hull_design", name=name,
            description=str(location.get("description") or ""),
            style_hint=str(location.get("style_hint") or ""),
            windows=sum(1 for level in facts["levels"] for edge in level["edges"]
                        for opening in edge["openings"]
                        if opening["kind"] == "window" and not opening.get("blind")),
            storeys=len(facts["levels"]), length_m=rectangle["length"],
            depth_m=rectangle["depth"], styles=listing, forms=list(hull_styles.ROOF_FORMS))
        response = llm_call(task="hull_design", system_prompt=system_prompt,
                            user_prompt=user_prompt, agent_name="system",
                            label=f"Hull design: {name}")
        parsed = parse_json(str(getattr(response, "content", "") or ""))
        if (not parsed or not isinstance(parsed.get("style"), str)
                or parsed["style"] not in styles or not isinstance(parsed.get("overrides"), dict)):
            raise ValueError("Invalid hull design answer")
        description = hull_styles.validate_description(
            {**parsed, "seed": description["seed"]}, styles)
        used_llm = True
    except Exception as error:
        logger.info("Hull design for %s: no LLM answer (%s) — defaults", location_id, error)
    return {"ok": True, "error": "", "location_id": location_id, "name": name,
            "styles": listing, "description_json": description, "llm": used_llm}


def cleanup_wall_write_back() -> int:
    """Remove only the exact legacy style write-back on active plan hulls once."""
    from copy import deepcopy
    from app.core import location_model3d
    from app.core.model_store import DEFAULT_TIER, read_sidecar
    from app.models.world import (get_world_setting, set_world_setting,
                                  list_locations, upsert_location)
    flag = "hull_wall_kinds_cleanup_v1"
    if get_world_setting(flag) == "done":
        return 0
    changed = 0
    failed = False
    for location in list_locations():
        location_id = location.get("id", "")
        try:
            owner = location_model3d._owner_id(location_id)
            gallery = location_model3d._gallery(owner) if owner else None
            selected = gallery.find(DEFAULT_TIER, fallback=False) if gallery else None
            meta = read_sidecar(selected) if selected else {}
            if not meta.get("plan_hull"):
                continue
            style = hull_styles.get_style((meta.get("hull") or {}).get("style"))
            if not style:
                continue
            materials = style["materials"]
            plan = location.get("map3d") or {}
            expected = {"0": materials["wall_ground"]} if materials.get("wall_ground") else {}
            if (plan.get("wall_kind") != materials["wall"]
                    or (plan.get("level_walls") or {}) != expected):
                continue
            updated = deepcopy(location)
            updated["map3d"].pop("wall_kind", None)
            updated["map3d"].pop("level_walls", None)
            if not upsert_location(updated, sync_world=True):
                raise RuntimeError("location write failed")
            changed += 1
        except Exception as e:  # noqa: BLE001 — the next location still goes
            step_failed(f"hull wall write-back cleanup, {location_id}", e)
            failed = True
    if not failed:
        set_world_setting(flag, "done", strict=True)
    return changed
