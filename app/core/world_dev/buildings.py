"""World Dev tools: the hull of a place, its signs, backdrop buildings and the building styles of the world."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core import world_dev_runs as wr
from app.core import world_dev_undo as wu
from app.core.log import get_logger
from app.core.world_dev.args import _bool, _coord, _is_num, _num, _only_keys, _shown, _str, _window_glow_arg
from app.core.world_dev.common import (
    _bbox, _bounds_warnings, _building_of, _cut, _fmt_box, _g, _new_id, _placement_entry, _real_rooms,
    _warn_suffix, _window_glow_text)
from app.core.world_dev.delete import _creating_entry, _delete_world_prop_row
from app.core.world_dev.registry import _Step, _tool, run_tool, ToolRefusal
from app.core.world_dev.world_props import _blocker_warnings

logger = get_logger("world_dev_tools")

#: Most storeys a hull (or backdrop building) takes, filler storeys included.
MAX_HULL_STOREYS = 40
_HULL_ARGS = {"location_id", "style", "roof_form", "window_glow", "storeys_total", "balconies",
              "party_edges", "shopfront", "seed", "signs"}


def _whole(args: Dict[str, Any], key: str, lo: int, hi: int) -> Optional[int]:
    """A whole number inside lo…hi, or None when the key is absent."""
    value = args.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ToolRefusal(f"'{key}' must be a whole number {lo}…{hi}")
    return value


def _balconies_arg(raw: Any, storeys: int) -> Dict[str, Any]:
    """STRICT check of a balcony block (they hang on the front wall)."""
    if not isinstance(raw, dict):
        raise ToolRefusal("'balconies' is {storeys:[1…], layout?, depth_m?, railing?}")
    _only_keys(raw, {"storeys", "layout", "depth_m", "railing"}, "balconies")
    levels = raw.get("storeys")
    top = min(storeys, 12) - 1
    if (not isinstance(levels, list) or not levels
            or any(isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= top for n in levels)):
        raise ToolRefusal(f"'balconies.storeys' must list storeys 1…{top} (0 = ground floor has none)"
                          if top >= 1 else "a building of one storey has no balconies — give storeys_total")
    out: Dict[str, Any] = {"edge": "front", "storeys": sorted(set(levels))}
    for key, allowed in (("layout", ("per_window", "continuous")), ("railing", ("iron", "solid", "glass"))):
        if raw.get(key) is not None:
            if raw[key] not in allowed:
                raise ToolRefusal(f"'balconies.{key}' must be one of: " + ", ".join(allowed))
            out[key] = raw[key]
    if raw.get("depth_m") is not None:
        if not _is_num(raw["depth_m"]) or not .5 <= raw["depth_m"] <= 1.6:
            raise ToolRefusal("'balconies.depth_m' must be 0.5…1.6")
        out["depth_m"] = raw["depth_m"]
    return out


def _hull_overrides(args: Dict[str, Any], storeys: int, edges: int) -> Dict[str, Any]:
    """The checked description overrides shared by build_hull and the backdrop
    buildings: "storeys" real or total storeys, "edges" the outline's edge count."""
    out: Dict[str, Any] = {}
    if args.get("balconies") is not None:
        out["balconies"] = _balconies_arg(args["balconies"], storeys)
    party = args.get("party_edges")
    if party is not None:
        if not isinstance(party, list) or any(isinstance(i, bool) or not isinstance(i, int)
                                              or not 0 <= i < edges for i in party):
            raise ToolRefusal(f"'party_edges' must list outline edges 0…{edges - 1}")
        if len(set(party)) >= edges:
            raise ToolRefusal("every edge a party wall leaves no wall for a window or door")
        if party:
            out["party_edges"] = sorted(set(party))
    if _bool(args, "shopfront"):
        out["shopfront"] = True
    return out


def _sign_entries(raw: Any, form: Dict[str, Any]) -> List[Dict[str, Any]]:
    """STRICT: the checked attachments of one building — every prop a sign,
    every wall there, no two signs over each other."""
    from app.core import facade_signs, motion_props, sign_props
    from app.core import props as props_mod
    if not isinstance(raw, list):
        raise ToolRefusal("'signs' must be a list of {prop_id, edge, at, storey, offset_m?, variant?}")
    if len(raw) > facade_signs.MAX_SIGNS:
        raise ToolRefusal(f"at most {facade_signs.MAX_SIGNS} signs on one building")
    out: List[Dict[str, Any]] = []
    placed: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for index, item in enumerate(raw):
        label = f"signs[{index}]: " if len(raw) > 1 else ""
        try:
            entry = facade_signs.check_entry(item)
            pid = entry["prop_id"]
            known = props_mod.safe_prop_id(pid) == pid
            specs = sign_props.signs(pid) if known else []
            moving = motion_props.of_prop(pid) if known else None
            if moving and moving[0] == "screen":  # Paket 6: a screen hangs like a sign
                specs = [moving[1]]
            if not specs or not specs[0]:
                raise ValueError(f"{_shown(pid)} is no sign of create_sign and no screen of create_screen — "
                                 'find_props{tag: "sign"} or {tag: "screen"} lists them')
            if entry.get("variant", 0) >= len(specs):
                raise ValueError(f"'variant' must be 0…{len(specs) - 1}")
            if specs[entry.get("variant", 0)]["mount"] != "wall" and entry["storey"] != "roof":
                raise ValueError(f"{pid} stands on a frame (mount "
                                 f"{specs[entry.get('variant', 0)]['mount']}) — hang it with storey \"roof\"")
            place = facade_signs.resolve(entry, form, facade_signs.sign_dims(pid, entry.get("variant")))
        except ValueError as exc:
            raise ToolRefusal(label + str(exc)) from None
        for other, spot in placed:
            if facade_signs.overlaps((entry, place), (other, spot)):
                raise ToolRefusal(f"{label}it would hang over the sign {facade_signs.describe(other)}")
        placed.append((entry, place))
        out.append(entry)
    return facade_signs.with_ids(out)


def _signs_line(entries: Any) -> str:
    """"; signs: fs_1 neon_ramen edge 2 at 0.5 storey 1, …" or ''."""
    from app.core import facade_signs
    rows = facade_signs.sanitize(entries)
    if not rows:
        return ""
    return ("; signs: " + ", ".join(facade_signs.describe(e) for e in rows[:8])
            + (f" … +{len(rows) - 8}" if len(rows) > 8 else ""))


def _hull_text(loc: Dict[str, Any]) -> str:
    """"hull beton_neon · 12 storeys · party edges 1,3 · shop front" of a place, or ''."""
    desc = (loc.get("map3d") or {}).get("hull_description") if isinstance(loc.get("map3d"), dict) else None
    if not isinstance(desc, dict) or not desc.get("style"):
        return ""
    over = desc.get("overrides") or {}
    return (f"hull {desc['style']}"
            + (f" · {over['storeys_total']} storeys" if over.get("storeys_total") else "")
            + (" · party edges " + ",".join(str(i) for i in over["party_edges"]) if over.get("party_edges") else "")
            + (" · shop front" if over.get("shopfront") else ""))


def _write_location_map3d(step: _Step, lid: str, change: Callable[[Dict[str, Any]], Dict[str, Any]],
                          line_of: Callable[[Dict[str, Any], bool], str]) -> str:
    """One journaled map3d write under the world lock: "change(loc)" gives the
    new map3d (it may refuse), "line_of(after, changed)" the result line."""
    from app.core.world_ops import update_location_with_extras
    from app.models.world import get_location_by_id, world_write_lock

    def stored() -> Dict[str, Any]:
        loc = get_location_by_id(lid)
        if loc is None:
            raise ToolRefusal(f"no location {lid!r} — use find_locations")
        return loc

    change(stored())  # the cheap pre-check before the backup
    step.prepare()
    with world_write_lock:
        cur = stored()
        before = copy.deepcopy(cur)
        m3 = change(cur)
        step.begin("location", lid, {"op": "restore_location", "id": lid, "before": before})

        def reconcile():
            b, w = wu.diff_keys(before, get_location_by_id(lid))
            return (lid, {"op": "restore_location", "id": lid, "before": b}, w) if b else None

        with step.writing(reconcile):
            update_location_with_extras(lid, {"map3d": m3})
            got = (get_location_by_id(lid) or {}).get("map3d") or {}
            for key in ("hull_description", "facade_signs"):
                if got.get(key) != (m3.get(key) or None):
                    raise RuntimeError(f"{key} was not stored for location {lid} (got {got.get(key)!r})")
        after = get_location_by_id(lid) or {}
        b, w = wu.diff_keys(before, after)
        step.attach(lid, {"op": "restore_location", "id": lid, "before": b}, before=b)
        line = _cut(line_of(after, bool(b)))
        step.complete(w, line)
    return line


def _hull_media_text(step: _Step) -> str:
    """The warnings of a hull request on this server / in this run."""
    from app.blender import runner
    run_row = wr.get_run(step.ctx.run_id)
    line = ""
    if not runner.is_available():
        line += "; warning: Blender is not available on this server — the hull will be skipped"
    if not (run_row and run_row.get("media_enabled")):
        line += "; warning: media are off for this run — the hull is built only when they are switched on"
    return line


def _refuse_mesh_run(step: _Step) -> None:
    run_row = wr.get_run(step.ctx.run_id)
    if run_row and run_row.get("building_models") == "mesh":
        raise ToolRefusal(
            "this run builds 3D-model buildings (img2mesh); start a run with "
            "Buildings = Blender to build hulls"
        )


@_tool("build_hull", True, "build_hull{location_id, style, roof_form?, window_glow?, storeys_total?, "
       "balconies?, party_edges?, shopfront?, signs?, seed?}",
       "request the outer shell (hull: facade, roof, windows) of a place's building "
       "in a fixed style — built by Blender after the turn; needs a floor plan with "
       "closed rooms; window_glow {fraction 0…1, palette?, strength?, seed?} lights a "
       "share of its windows at night ({} = the style's own); storeys_total up to 40 puts "
       "windowed storeys on top of the plan; party_edges = walls without windows; signs "
       "hang neon signs on it — read_manual layout first")
def _build_hull(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import facade_signs, hull_geometry, hull_model, hull_styles
    from app.core.hull_facts import hull_facts

    _refuse_mesh_run(step)
    _only_keys(args, _HULL_ARGS, "build_hull")
    lid = _str(args, "location_id", required=True)
    style_id = _str(args, "style", required=True)
    roof_form = _str(args, "roof_form")
    glow_arg = args.get("window_glow")
    if glow_arg is not None:
        _window_glow_arg(glow_arg)

    styles = hull_styles.load_styles()
    if style_id not in styles:
        raise ToolRefusal(
            f"unknown style {style_id!r} — one of: "
            + ", ".join(sorted(styles))
            + " (list_catalog hull_styles)"
        )
    style_doc = styles[style_id]
    allowed_forms = list((style_doc.get("roof") or {}).get("forms") or [])
    if roof_form is not None:
        if roof_form not in hull_styles.ROOF_FORMS:
            raise ToolRefusal(
                f"unknown roof_form {roof_form!r} — one of: "
                + ", ".join(hull_styles.ROOF_FORMS)
            )
        if allowed_forms and roof_form not in allowed_forms:
            raise ToolRefusal(
                f"roof_form {roof_form!r} is not allowed for style {style_id!r} — one of: "
                + ", ".join(allowed_forms)
            )
    total = _whole(args, "storeys_total", 1, MAX_HULL_STOREYS)
    seed = _whole(args, "seed", 0, 2**31 - 1)
    if seed is None:
        seed = int(hashlib.sha256(lid.encode()).hexdigest()[:8], 16) % 2**31

    def change(loc: Dict[str, Any]) -> Dict[str, Any]:
        """The place's new map3d — or the refusal naming what does not fit."""
        real = 1 + max([0, *(int(r.get("level") or 0) for r in _real_rooms(loc)
                             if isinstance(r.get("level"), int))])
        if total is not None and total < real:
            raise ToolRefusal(f"'storeys_total' {total} is less than the floor plan's {real} storeys")
        overrides: Dict[str, Any] = {"roof_form": roof_form} if roof_form is not None else {}
        if total is not None:
            overrides.update(storeys_total=total, filler_windows=True)
        facts = hull_facts(loc, lid, description={"style": style_id, "seed": seed, "overrides": overrides})
        if not facts.get("ok"):
            err = str(facts.get("error") or "")
            if err == "no_outline":
                raise ToolRefusal(
                    "the place has no building contour yet — set_room_layout with at least one closed room first"
                )
            raise ToolRefusal(f"cannot build hull for location {lid!r}: {err or 'invalid geometry'}")
        ground = min(facts["levels"], key=lambda level: abs(level["level"]))
        overrides.update(_hull_overrides(args, max(real, total or 0), len(ground["outline"])))
        description = hull_styles.validate_description(
            {"style": style_id, "seed": seed, "overrides": overrides}, styles)
        stored = description.get("overrides") or {}
        for key, value in overrides.items():
            kept = ({k: stored.get(key, {}).get(k) for k in value} if isinstance(value, dict) else stored.get(key))
            if kept != value:
                raise ToolRefusal(f"{key} {value!r} is not accepted for style {style_id!r}")
        try:
            hull_geometry.fit_budget(
                hull_facts(loc, lid, description=description), style_doc, description,
                resolved=hull_model.resolved_materials(style_doc),
            )
        except ValueError as err:
            if str(err) == "hull too large":
                raise ToolRefusal("the building is too large for a hull in this style")
            raise ToolRefusal(f"cannot build hull: {err}")
        m3 = {**(loc.get("map3d") or {}), "hull_description": description}
        if glow_arg is not None:
            from app.core import window_glow
            glow = window_glow.sanitize(glow_arg)
            if glow:
                m3["window_glow"] = glow
            else:
                m3.pop("window_glow", None)
        if args.get("signs") is not None:
            m3["facade_signs"] = _sign_entries(args["signs"], facade_signs.location_shell({**loc, "map3d": m3}))
            if not m3["facade_signs"]:
                m3.pop("facade_signs")
        return m3

    def line_of(after: Dict[str, Any], changed: bool) -> str:
        description = (after.get("map3d") or {}).get("hull_description") or {}
        over = description.get("overrides") or {}
        form = facade_signs.location_shell(after)
        shown_roof = over.get("roof_form") or ("|".join(allowed_forms) if allowed_forms else "default")
        signs = (after.get("map3d") or {}).get("facade_signs")
        lost = len(signs or []) - len(facade_signs.hung(signs or [], form))
        return (
            f'hull requested for location {lid} "{after.get("name") or ""}": '
            f'style {style_id}, roof {shown_roof}, seed {seed}'
            + (f", {over['storeys_total']} storeys" if over.get("storeys_total") else "")
            + (", party edges " + ",".join(map(str, over["party_edges"])) if over.get("party_edges") else "")
            + (", shop front" if over.get("shopfront") else "")
            + (", balconies on storeys " + ",".join(map(str, over["balconies"]["storeys"]))
               if over.get("balconies") else "")
            + _window_glow_text(lid, style_doc)
            + _signs_line(signs)
            + (f"; warning: {lost} of them find no wall any more — attach_sign with their id" if lost else "")
            + "; " + facade_signs.walls_text(form, float(after.get("yaw_deg") or 0))
            + ' — Blender builds it after this turn (media lane)'
            + ("" if changed else " — no change")
            + _hull_media_text(step))

    return _write_location_map3d(step, lid, change, line_of)


_ATTACH_KEYS = ("prop_id", "edge", "at", "storey", "offset_m", "variant")


@_tool("attach_sign", True,
       "attach_sign{location_id, prop_id, edge, at, storey, offset_m?, variant?, id?}",
       "hang a neon sign of create_sign or a screen of create_screen on a building's outer wall: edge = the outline edge (the "
       "result lists them with direction and length), at 0…1 along it, storey 0… or \"roof\"; it "
       "follows every rebuild of the building; id = change a hung sign (only the keys you send) — "
       "read_manual{signs}")
def _attach_sign(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import facade_signs
    _only_keys(args, {"location_id", "id", *_ATTACH_KEYS}, "attach_sign")
    lid = _str(args, "location_id", required=True)
    ident = _str(args, "id")
    patch = {k: args[k] for k in _ATTACH_KEYS if k in args}
    if not patch:
        raise ToolRefusal("nothing to hang — send prop_id, edge, at and storey")
    shown: Dict[str, str] = {}

    def change(loc: Dict[str, Any]) -> Dict[str, Any]:
        m3 = dict(loc.get("map3d") or {})
        if not m3.get("outline") and not m3.get("level_outlines"):
            raise ToolRefusal("the place has no building contour yet — set_room_layout with at least one closed room first")
        rows, form = facade_signs.sanitize(m3.get("facade_signs")), facade_signs.location_shell(loc)
        rows, shown["id"] = _merged_signs(rows, ident, patch, form)
        return {**m3, "facade_signs": rows}

    def line_of(after: Dict[str, Any], changed: bool) -> str:
        m3 = after.get("map3d") or {}
        form = facade_signs.location_shell(after)
        return (f'sign {shown["id"]} hangs on location {lid} "{after.get("name") or ""}"'
                + _signs_line(m3.get("facade_signs"))
                + "; " + facade_signs.walls_text(form, float(after.get("yaw_deg") or 0))
                + ("" if m3.get("hull_description") else
                   "; no hull requested yet — build_hull gives the building its facade")
                + ("" if changed else " — no change"))

    return _write_location_map3d(step, lid, change, line_of)


def _merged_signs(rows: List[Dict[str, Any]], ident: Optional[str], patch: Dict[str, Any],
                  form: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    """The attachments with one added (no id) or changed (its id), checked; and
    the id of that one."""
    if ident is None:
        old, base = rows, {}
    else:
        base = next((r for r in rows if r["id"] == ident), None)
        if base is None:
            raise ToolRefusal(f"no sign {ident!r} hangs there — "
                              + (", ".join(r["id"] for r in rows) or "the building carries none"))
        old = [r for r in rows if r["id"] != ident]
    # The one in question goes last, so a refusal names it as the newcomer; the
    # rest keep their place even when a plan change took their wall.
    from app.core import facade_signs
    standing = [entry for entry, _place in facade_signs.hung(old, form)]
    done = _sign_entries([*standing, {**base, **patch}], form)
    new = done[-1]
    if ident is None:
        new = facade_signs.with_ids([*old, {k: v for k, v in new.items() if k != "id"}])[-1]
        return [*old, new], new["id"]
    return [new if r["id"] == ident else r for r in rows], ident


@_tool("detach_sign", True, "detach_sign{location_id, id}",
       "take a hung neon sign off a building again (the sign itself stays in the library)")
def _detach_sign(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import facade_signs
    _only_keys(args, {"location_id", "id"}, "detach_sign")
    lid, ident = _str(args, "location_id", required=True), _str(args, "id", required=True)

    def change(loc: Dict[str, Any]) -> Dict[str, Any]:
        m3 = dict(loc.get("map3d") or {})
        m3["facade_signs"] = _without_sign(facade_signs.sanitize(m3.get("facade_signs")), ident)
        if not m3["facade_signs"]:
            m3.pop("facade_signs")
        return m3

    return _write_location_map3d(
        step, lid, change,
        lambda after, changed: f'sign {ident} taken off location {lid} "{after.get("name") or ""}"'
        + _signs_line((after.get("map3d") or {}).get("facade_signs")))


def _without_sign(rows: List[Dict[str, Any]], ident: str) -> List[Dict[str, Any]]:
    left = [r for r in rows if r["id"] != ident]
    if len(left) == len(rows):
        raise ToolRefusal(f"no sign {ident!r} hangs there — "
                          + (", ".join(r["id"] for r in rows) or "the building carries none"))
    return left


# ── Backdrop buildings (Paket 5 stage 3) ─────────────────────────────────

_BUILDING_ARGS = ("footprint", "polygon", "storeys", "style", "roof_form", "party_edges", "shopfront",
                  "balconies", "seed")
_STACK_ARGS = ("columns", "rows", "levels", "module", "gap_m", "stairs", "walkways", "colors", "seed")
_BUILDING_PLACE = ("x", "z", "yaw", "signs", "window_glow", "blocks")


def _building_row(ident: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    row = wu.world_prop_row(ident)
    found = _building_of(row)
    if not found:
        raise ToolRefusal(f"no backdrop building {_shown(ident)} — map_region lists them"
                          + (" (it is a world prop)" if row else ""))
    return row, found


def _hull_spec_args(args: Dict[str, Any], old: Optional[Dict[str, Any]], seed: int) -> Dict[str, Any]:
    """The spec of a hull building from the tool's arguments, on top of "old"."""
    from app.core import building_props
    if args.get("footprint") is not None and args.get("polygon") is not None:
        raise ToolRefusal("give 'footprint' or 'polygon', not both")
    if args.get("footprint") is not None:
        pair = args["footprint"]
        low, high = building_props.SIDE_M
        if not isinstance(pair, list) or len(pair) != 2 or not all(_is_num(v) and low <= v <= high for v in pair):
            raise ToolRefusal(f"'footprint' must be [width, depth], each {low:g}…{high:g} m")
        ring = building_props.rectangle(*map(float, pair))
    elif args.get("polygon") is not None:
        ring = args["polygon"]
    elif old:
        ring = old["outline"]
    else:
        raise ToolRefusal("'footprint' [width, depth] or 'polygon' [[x, z], …] is required")
    style = _str(args, "style") or (old or {}).get("style")
    storeys = args.get("storeys", (old or {}).get("storeys"))
    if style is None or storeys is None:
        raise ToolRefusal("'style' (list_catalog hull_styles) and 'storeys' are required")
    if args.get("seed") is not None:
        seed = args["seed"]
    elif old:
        seed = old["seed"]
    base = {"style": style, "storeys": storeys, "outline": ring, "seed": seed}
    try:
        spec = building_props.check_hull(base)
        over = dict((old or {}).get("overrides") or {})
        if style != (old or {}).get("style"):
            over.pop("roof_form", None)
        if _str(args, "roof_form"):
            over["roof_form"] = args["roof_form"]
        for key in ("party_edges", "shopfront", "balconies"):
            if key in args:
                over.pop(key, None)
        over.update(_hull_overrides(args, spec["storeys"], len(spec["outline"])))
        if any(i >= len(spec["outline"]) for i in over.get("party_edges") or []):
            raise ToolRefusal("the new outline has fewer edges — send 'party_edges' again")
        return building_props.check_hull({**base, "overrides": over})
    except ValueError as exc:
        raise ToolRefusal(f"{exc} — read_manual{{buildings}}") from None


def _stack_spec_args(args: Dict[str, Any], old: Optional[Dict[str, Any]], seed: int) -> Dict[str, Any]:
    from app.core import building_props
    raw = {**(old or {}), **{k: args[k] for k in _STACK_ARGS if args.get(k) is not None}}
    if old and raw["module"] != old["module"] and args.get("colors") is None:
        raw.pop("colors")
    try:
        return building_props.check_stack(raw, seed)
    except ValueError as exc:
        raise ToolRefusal(f"{exc} — read_manual{{buildings}}") from None


def _hang_on_building(spec: Dict[str, Any], signs: Any) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """The checked signs, and the spec with the wall they cover kept free."""
    from app.core import building_props
    entries = _sign_entries(signs or [], building_props.shell(spec))
    return building_props.with_clear(spec, entries), entries


def _store_building(step: _Step, spec: Dict[str, Any], args: Dict[str, Any],
                    row: Optional[Dict[str, Any]]) -> str:
    """Write one backdrop building (new without "row") as one journaled step."""
    from app.core import building_props, facade_signs
    from app.core.bulk_edit import GoneError
    from app.models import world_props as wp
    x, z, yaw = _coord(args, "x"), _coord(args, "z"), _num(args, "yaw")
    if args.get("window_glow") is not None:
        _window_glow_arg(args["window_glow"])
    if args.get("blocks") is not None:
        _bool(args, "blocks")
    old = row or {"x": x, "z": z, "yaw_deg": 0.0, "offset_y": 0.0, "variant": None, "blocks": None, "shelter": None}
    extras = dict(old.get("building") or {})
    try:
        spec, signs = _hang_on_building(spec, args["signs"] if args.get("signs") is not None else extras.get("signs"))
    except ToolRefusal as exc:
        if args.get("signs") is None and extras.get("signs"):
            raise ToolRefusal(f"{exc} — the signs hung there no longer fit, send 'signs' again ([] = none)") from None
        raise
    extras["signs"] = signs
    if "window_glow" in args:
        extras["window_glow"] = args["window_glow"]
    entry = {**{k: v for k, v in old.items() if k != "attached"}, "building": building_props.clean_placement(extras)}
    for key, value in (("x", x), ("z", z), ("yaw_deg", yaw)):
        if value is not None:
            entry[key] = value
    if "blocks" in args:
        entry["blocks"] = args["blocks"]
    entry["prop_id"] = building_props.prop_id_of(spec)
    if row is None:
        if wp.count_world_props() >= wp.MAX_WORLD_PROPS:
            raise ToolRefusal(f"the world already holds its limit of {wp.MAX_WORLD_PROPS} world props and buildings")
        existing = {r["id"] for r in wp.list_world_props()}
        entry["id"] = _new_id("wp", lambda i: i in existing)
    elif {**row, "building": row.get("building")} == entry:
        return "nothing to change"
    wid = entry["id"]
    step.prepare()
    building_props.ensure(spec)
    entry = wp.sanitize_world_prop(entry)
    inverse = ({"op": "delete_world_prop", "id": wid} if row is None
               else {"op": "restore_world_prop", "row": row})
    step.begin("world_prop", wid, inverse)

    def reconcile():
        stored = wu.world_prop_row(wid)
        return None if stored is None or stored == row else (wid, inverse, stored)

    with step.writing(reconcile):
        try:
            wp.save_world_prop(entry, must_exist=row is not None)
        except GoneError:
            raise ToolRefusal(f"building {wid} was removed meanwhile") from None
    written = wu.world_prop_row(wid)
    if (wr.get_run(step.ctx.run_id) or {}).get("media_enabled"):
        building_props.request_full([written["prop_id"]])
    ring = building_props.world_ring(spec, written["x"], written["z"], written["yaw_deg"])
    line = (("placed " if row is None else "updated ") + _building_line(written, ring) + _signs_line(signs) + "; "
            + facade_signs.walls_text(building_props.shell(spec), written["yaw_deg"])
            + _warn_suffix(_building_warnings(wid, ring, step.ctx.run_id)))
    step.complete(written, _cut(line))
    return _cut(line)


def _building_line(row: Dict[str, Any], ring: List[Tuple[float, float]]) -> str:
    """'building wp_1 at (0,0) yaw 90 beton_neon · 12 storeys · … · outline (…)'"""
    from app.core import building_props
    found = building_props.record(row["prop_id"])
    glow = building_props.glow_of(found["spec"], (row.get("building") or {}).get("window_glow"), row["id"])
    from app.core import window_glow
    return (f'building {row["id"]} at ({_g(row["x"] + 0.0)},{_g(row["z"] + 0.0)})'
            + (f' yaw {_g(row["yaw_deg"])}' if row.get("yaw_deg") else "")
            + " " + building_props.describe(row["prop_id"]) + " · outline " + _fmt_box(_bbox(ring))
            + _reach_text(found["spec"], row)
            + (f" · {window_glow.describe(glow)}" if glow else "")
            + (" · does not block" if row.get("blocks") is False else ""))


def _reach_text(spec: Dict[str, Any], row: Dict[str, Any]) -> str:
    """" · with walkways and stairs bbox …": what hangs over a stack's outline."""
    from app.core import building_props
    ring = building_props.reach_ring(spec, row["x"], row["z"], row["yaw_deg"])
    if not ring:
        return ""
    what = " and ".join(w for w in ("walkways", "stairs") if spec[w])
    return f" · with {what} {_fmt_box(_bbox(ring))} (they do not block)"


def _buildings_line() -> str:
    """'backdrop buildings: 6 (2 still a rough box …)' or '' without one."""
    from app.core import building_props
    rows = building_props.placed()
    if not rows:
        return ""
    rough = sum(1 for r in rows if r["state"] == "rough")
    signs = sum(len((r["row"].get("building") or {}).get("signs") or []) for r in rows)
    return (f"backdrop buildings: {len(rows)}"
            + (f", {rough} still a rough box (the full hull needs media and Blender)" if rough else "")
            + (f", {signs} signs on them" if signs else "") + " — map_region lists them")


def _building_warnings(wid: str, ring: List[Tuple[float, float]], run_id: str) -> List[str]:
    """What stands in the way of a building. Hints only, neighbours may touch."""
    from app.core import building_mesh, building_props
    from app.core.heightfield import world_height
    from app.core.world_geometry import boundary_world_points, polygons_overlap
    from app.models.world import list_locations
    out: List[str] = []
    try:
        own = next(r["row"] for r in building_props.placed() if r["row"]["id"] == wid)
        spec = building_props.record(own["prop_id"])["spec"]
        inner = building_mesh.inset([list(p) for p in ring], .05)
        for other in building_props.placed():
            row = other["row"]
            if row["id"] != wid and polygons_overlap(
                    inner, building_props.world_ring(other["spec"], row["x"], row["z"], row["yaw_deg"])):
                out.append(f"it overlaps building {row['id']}")
                continue
            if row["id"] == wid:
                continue
            theirs = building_props.world_ring(other["spec"], row["x"], row["z"], row["yaw_deg"])
            reach = building_props.reach_ring(spec, own["x"], own["z"], own["yaw_deg"], .05)
            if reach and polygons_overlap(reach, theirs):
                out.append(f"its walkways or stairs run into building {row['id']}")
            reach = building_props.reach_ring(other["spec"], row["x"], row["z"], row["yaw_deg"], .05)
            if reach and polygons_overlap(reach, inner):
                out.append(f"the walkways or stairs of building {row['id']} run into it")
        for loc in list_locations():
            if loc.get("pos_x") is None or loc.get("pos_z") is None:
                continue
            place = _placement_entry(loc, loc["pos_x"], loc["pos_z"], loc.get("yaw_deg"))
            if place["boundary"] is not None and polygons_overlap(inner, boundary_world_points(
                    {"pos_x": place["pos_x"], "pos_z": place["pos_z"], "yaw_deg": place["yaw_deg"],
                     "map3d": {"boundary": place["boundary"]}}) or []):
                out.append(f'it stands in the plot of place {loc["id"]} "{loc.get("name") or ""}"')
        heights = [world_height(px, pz) for px, pz in ring]
        if max(heights) - min(heights) > building_mesh.SKIRT_M:
            out.append(f"the ground under it varies by {_g(round(max(heights) - min(heights), 1))} m — one side "
                       "will hang in the air; level it with a height area")
    except Exception:  # noqa: BLE001 — a hint, never a reason to refuse
        logger.exception("world-dev: building placement check failed")
    return (out[:4] + _bounds_warnings(list(ring), f"building {wid}", run_id)
            + _blocker_warnings(box_ids=[wid], barrier_ids=[wid]))


@_tool("place_building", True,
       "place_building{x, z, yaw?, footprint:[width, depth] | polygon:[[x,z],...], storeys, style, roof_form?, "
       "party_edges?, shopfront?, balconies?, signs?, window_glow?, blocks?, seed?}",
       "put up a BACKDROP building: a hull nobody can enter — no place, no rooms, no chat — for street fronts and "
       "skylines (1…30 storeys); its front faces +z (south) at yaw 0; it blocks walkers and closes a street like a "
       "wall; stands at once as a box with a window grid, Blender builds the full hull when media are on — "
       "read_manual{buildings} first")
def _place_building(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import building_props
    _only_keys(args, {*_BUILDING_ARGS, *_BUILDING_PLACE}, "place_building")
    x, z = _coord(args, "x", required=True), _coord(args, "z", required=True)
    return _store_building(step, _hull_spec_args(args, None, building_props.auto_seed(x, z)), args, None)


@_tool("place_stack", True,
       "place_stack{x, z, yaw?, columns, rows, levels, module, gap_m?, stairs?, walkways?, colors?, signs?, "
       "window_glow?, blocks?, seed?}",
       "put up a stack of living boxes (backdrop, not enterable): module container20 | container40 | capsule, "
       "columns 1…8 side by side, rows 1…4 deep, levels 1…8; walkways = gratings along the long sides, stairs = "
       "flights or a ladder — read_manual{buildings}")
def _place_stack(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import building_props
    _only_keys(args, {*_STACK_ARGS, *_BUILDING_PLACE}, "place_stack")
    x, z = _coord(args, "x", required=True), _coord(args, "z", required=True)
    return _store_building(step, _stack_spec_args(args, None, building_props.auto_seed(x, z)), args, None)


@_tool("update_building", True, "update_building{id, patch}",
       "change a backdrop building or stack (map_region lists them): patch takes every key of place_building / "
       "place_stack, only what you send changes; signs replaces the whole list ([] = none), window_glow null = "
       "the style's own")
def _update_building(step: _Step, args: Dict[str, Any]) -> str:
    _only_keys(args, {"id", "patch"}, "update_building")
    ident = _str(args, "id", required=True)
    patch = args.get("patch")
    if not isinstance(patch, dict) or not patch:
        raise ToolRefusal("'patch' must be a non-empty object")
    row, found = _building_row(ident)
    stack = found["spec"]["kind"] == "stack"
    _only_keys(patch, {*(_STACK_ARGS if stack else _BUILDING_ARGS), *_BUILDING_PLACE},
               "patch of a stack" if stack else "patch of a building")
    for key in ("x", "z", "yaw", "signs"):
        if key in patch and patch[key] is None:
            raise ToolRefusal(f"'{key}' must not be null — leave it out to keep it")
    spec = (_stack_spec_args if stack else _hull_spec_args)(patch, found["spec"], found["spec"]["seed"])
    return _store_building(step, spec, patch, row)


@_tool("delete_building", True, "delete_building{id}", "take a backdrop building or stack down again")
def _delete_building(step: _Step, args: Dict[str, Any]) -> str:
    _only_keys(args, {"id"}, "delete_building")
    ident = _str(args, "id", required=True)
    row, _found = _building_row(ident)
    from app.core import building_props
    return _delete_world_prop_row(step, ident, f"deleted building {ident} ({building_props.describe(row['prop_id'])})",
                                  creating=_creating_entry(step.ctx.run_id, "world_prop", ident))


@_tool("promote_building", True, "promote_building{building_id, name, description?, room_name?}",
       "turn a backdrop building into a real PLACE with a floor plan: same spot, size, storeys, style and signs, one "
       "room on the ground floor behind the house door — then furnish it and divide it with set_room_layout")
def _promote_building(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import building_props
    from app.core.hull_styles import get_style
    from app.models.world import get_location_by_id
    _only_keys(args, {"building_id", "name", "description", "room_name"}, "promote_building")
    ident = _str(args, "building_id", required=True)
    name = _str(args, "name", required=True)
    row, found = _building_row(ident)
    spec = found["spec"]
    if spec["kind"] == "stack":
        raise ToolRefusal("a stack has no floor plan — only place_building buildings can become a place")
    _refuse_mesh_run(step)
    ring = building_props._wall_ring(spec, get_style(spec["style"]))
    x0, z0 = min(p[0] for p in ring), min(p[1] for p in ring)
    door = building_props.door_edge(spec)
    room: Dict[str, Any] = {
        "name": _str(args, "room_name") or "Ground floor", "x": round(x0, 3), "y": round(z0, 3), "level": 0,
        "w": round(max(p[0] for p in ring) - x0, 3), "d": round(max(p[1] for p in ring) - z0, 3),
        "openings": [] if door is None else [
            {"edge": door, "at": .5, "width_m": 1.0, "type": "door", "to": "outside"}]}
    boundary = [list(p) for p in spec["outline"]]
    if building_props.is_rectangle(ring):
        # Two metres of pavement in front of the door belong to the plot.
        boundary = [[px, pz + 2.0 if pz > 0 else pz] for px, pz in boundary]
    else:
        room["outline"] = [[round(px - x0, 3), round(pz - z0, 3)] for px, pz in ring]

    def call(tool: str, call_args: Dict[str, Any]) -> str:
        result = run_tool(step.ctx, tool, call_args)
        if not result.ok:
            if lid:
                run_tool(step.ctx, "delete_created", {"kind": "location", "id": lid})
            raise ToolRefusal(f"{tool}: {result.line} — the building stays as it is")
        return result.line
    lid = ""
    call("create_location", {"data": {"name": name, "description": _str(args, "description") or ""},
                             "x": row["x"], "z": row["z"], "yaw": row["yaw_deg"], "boundary": boundary})
    lid = str(max((e for e in wr.entries(step.ctx.run_id) if e.get("tool") == "create_location"),
                  key=lambda e: int(e["seq"]))["target_id"])
    call("set_room_layout", {"location_id": lid, "layout": {"rooms": [room], "storey_height_m": building_props.STOREY_M}})
    outline = ((get_location_by_id(lid) or {}).get("map3d") or {}).get("outline") or ring

    def edge_of(index: int) -> Tuple[int, bool]:
        """The new outline's edge at an old one's place, and whether it runs the other way."""
        a, b = ring[index], ring[(index + 1) % len(ring)]
        n = len(outline)
        best = min(range(n), key=lambda i: math.dist(
            [(a[k] + b[k]) / 2 for k in (0, 1)], [(outline[i][k] + outline[(i + 1) % n][k]) / 2 for k in (0, 1)]))
        c, d = outline[best], outline[(best + 1) % n]
        return best, sum((b[k] - a[k]) * (d[k] - c[k]) for k in (0, 1)) < 0
    over, extras = spec["overrides"], row.get("building") or {}
    hull: Dict[str, Any] = {"location_id": lid, "style": spec["style"], "seed": spec["seed"],
                            "storeys_total": spec["storeys"], "roof_form": over["roof_form"]}
    if over.get("party_edges"):
        hull["party_edges"] = sorted(edge_of(i)[0] for i in over["party_edges"])
    if over.get("shopfront"):
        hull["shopfront"] = True
    if over.get("balconies"):
        hull["balconies"] = {k: v for k, v in over["balconies"].items() if k != "edge"}
    # The place keeps the building's pattern of lit windows: without a seed of its own it would draw a new one.
    glow = building_props.glow_of(spec, extras.get("window_glow"), row["id"])
    if glow or extras.get("window_glow"):
        hull["window_glow"] = {**(extras.get("window_glow") or {}), **({"seed": glow["seed"]} if glow else {})}
    if extras.get("signs"):
        hull["signs"] = []
        for sign in extras["signs"]:
            edge, flipped = edge_of(sign["edge"])
            hull["signs"].append({**{k: v for k, v in sign.items() if k != "id"}, "edge": edge,
                                  "at": round(1 - sign["at"], 4) if flipped else sign["at"]})
    call("build_hull", hull)
    return _delete_world_prop_row(
        step, ident, f'building {ident} is now place {lid} "{name}" with one room '
        f'({_g(room["w"])}×{_g(room["d"])} m, {spec["storeys"]} storeys, the upper ones only facade)'
        + _hull_media_text(step), creating=_creating_entry(step.ctx.run_id, "world_prop", ident))


# ── Building styles of this world (Paket 5) ──────────────────────────────

MAX_WORLD_STYLES = 40


def _merge_style(base: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in changes.items():
        if value is None:
            out.pop(key, None)
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge_style(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _style_differences(wanted: Any, stored: Any, path: str = "") -> List[str]:
    """Every value of "wanted" the style schema would not store as sent."""
    if isinstance(wanted, dict):
        if not isinstance(stored, dict):
            return [f"{path or 'changes'} is no group of this schema"]
        out: List[str] = []
        for key, value in wanted.items():
            where = f"{path}.{key}" if path else str(key)
            if value is None:
                continue
            if key not in stored:
                out.append(f"{where} is unknown — one of: " + ", ".join(sorted(k for k in stored if k != "origin")))
            else:
                out += _style_differences(value, stored[key], where)
        return out
    same = (abs(wanted - stored) < 1e-6 if _is_num(wanted) and _is_num(stored)
            and not isinstance(stored, bool) and not isinstance(wanted, bool) else
            wanted.lower() == stored.lower() if isinstance(wanted, str) and isinstance(stored, str) else
            type(wanted) is type(stored) and wanted == stored)
    return [] if same else [f"{path} {json.dumps(wanted, ensure_ascii=False)} would be stored as "
                            f"{json.dumps(stored, ensure_ascii=False)}"]


@_tool("set_building_style", True, "set_building_style{style_id, base?, changes}",
       "make or change a hull style of THIS world: base = the style it starts from "
       "(list_catalog hull_styles; without it the style itself), changes = only the keys that "
       "differ (materials, palette, fittings shares, window_glow, blind_windows, roof …); "
       "use it with build_hull — read_manual{layout}")
def _set_building_style(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import hull_styles
    from app.core.surface_textures import library_kinds
    _only_keys(args, {"style_id", "base", "changes"}, "set_building_style")
    sid = _str(args, "style_id", required=True)
    if not hull_styles.STYLE_ID.match(sid):
        raise ToolRefusal("'style_id' must be 2…40 characters a-z, 0-9 and _ (a letter first)")
    base_id, changes = _str(args, "base"), args.get("changes")
    if not isinstance(changes, dict) or not changes:
        raise ToolRefusal("'changes' must be an object with at least one style key")
    styles = hull_styles.load_styles()
    if base_id is None and sid not in styles:
        raise ToolRefusal(f"{sid} is a new style — name its 'base': " + ", ".join(sorted(styles)))
    if base_id is not None and base_id not in styles:
        raise ToolRefusal(f"unknown base {base_id!r} — one of: " + ", ".join(sorted(styles)))
    before = hull_styles.world_style(sid)
    if before is None and sum(1 for s in styles.values() if s["origin"] == "world") >= MAX_WORLD_STYLES:
        raise ToolRefusal(f"the world already has its limit of {MAX_WORLD_STYLES} own styles")
    base = {k: v for k, v in styles[base_id or sid].items() if k != "origin"}
    if base_id is not None and base_id != sid and "name" not in changes:
        base["name"] = sid.replace("_", " ").capitalize()
    if changes.get("window_glow") is not None:
        _window_glow_arg(changes["window_glow"], "changes.window_glow")
    wanted = _merge_style(base, changes)
    stored = hull_styles.validate_style(wanted, sid)
    problems = _style_differences(changes, stored)
    known = library_kinds()
    problems += [f"materials.{slot}: no surface kind {kind!r} (list_catalog surface_kinds)"
                 for slot, kind in (changes.get("materials") or {}).items()
                 if isinstance(kind, str) and kind and kind not in known]
    if problems:
        raise ToolRefusal("; ".join(problems[:6]) + (f" … +{len(problems) - 6}" if len(problems) > 6 else ""))
    if stored == before:
        return "nothing to change"
    step.prepare()
    inverse = {"op": "restore_building_style", "style_id": sid,
               "before": wu.ABSENT if before is None else before}
    step.begin("building_style", sid, inverse)

    def reconcile():
        now = hull_styles.world_style(sid)
        return None if now == before else (sid, inverse, now)

    with step.writing(reconcile):
        hull_styles.set_world_style(sid, wanted)
    written = hull_styles.world_style(sid)
    from app.models.world import list_locations
    users = [str(l.get("id")) for l in list_locations()
             if ((l.get("map3d") or {}).get("hull_description") or {}).get("style") == sid]
    line = (f"building style {sid} " + ("changed" if before is not None else "stored for this world")
            + (f" (from {base_id})" if base_id and base_id != sid else "")
            + ": " + ", ".join(sorted(changes)) + " — use it with build_hull"
            + (f"; {len(users)} hull(s) already use it and keep their look until build_hull runs for them again: "
               + ", ".join(users[:6]) if users else ""))
    line = _cut(line)
    step.complete(written, line)
    return line
