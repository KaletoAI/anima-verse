"""World Dev tools: the prop library — props, neon signs, screens, holograms, effects and small motions."""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional, Tuple

from app.core import world_dev_runs as wr
from app.core import world_dev_undo as wu
from app.core.log import get_logger
from app.core.world_dev.args import _num, _only_keys, _shown, _str
from app.core.world_dev.common import _cap_lines, _g, _light_text, _refuse_building_prop, _short
from app.core.world_dev.registry import _Step, _tool, ToolRefusal

logger = get_logger("world_dev_tools")


# ── Props: the library and free-standing world props (E10) ──────────────

#: Most tags one find_props line shows (a prop may carry many).
_PROP_LINE_TAGS = 6


def _variant_lights_text(pid: str, rec: Optional[Dict[str, Any]] = None) -> str:
    """The light suffix of a find_props line: one light when the prop has one
    variant (or every variant has the same one), else the light of EACH
    variant by store index — a placement may show any active variant, and a
    light set on the primary one only is not on the others (acceptance N2)."""
    from app.core.props import variant_count, variant_light
    if not pid:
        return ""
    count = variant_count(pid)
    if count <= 1:
        light = (rec or {}).get("light") if isinstance((rec or {}).get("light"), dict) else None
        light = light or variant_light(pid)
        return f" · light {_light_text(light)}" if light and light.get("color") else ""
    lights = [variant_light(pid, i) for i in range(count)]
    if all(not (l and l.get("color")) for l in lights):
        return ""
    if all(wu._norm(l) == wu._norm(lights[0]) for l in lights):
        return f" · light (all {count} variants) {_light_text(lights[0])}"
    return " · lights " + "; ".join(
        f"v{i} " + (_light_text(l) if l and l.get("color") else "none") for i, l in enumerate(lights))


def _signs_text(pid: str, variant: Optional[int] = None) -> str:
    """The neon-sign suffix of a prop line (Paket 5): text, form and colours of
    one variant, or of the first with the colours of the others; the screen or
    hologram suffix (Paket 6); "" for any other prop."""
    from app.core import motion_props, sign_props
    moving = motion_props.of_prop(pid) if pid else None
    if moving:
        return " · " + motion_props.describe(*moving)
    specs = sign_props.signs(pid) if pid else []
    if variant is not None:
        specs = specs[variant:variant + 1]
    if not specs or not specs[0]:
        return ""
    line = " · " + sign_props.describe(specs[0])
    more = [f"v{i} " + "/".join(s["colors"]) for i, s in enumerate(specs[1:], 1) if s]
    return line + (" · " + ", ".join(more) if more else "")


def _placed_variant(row: Dict[str, Any]) -> Optional[int]:
    """The STORE index of the variant a world prop really shows (the one rule of
    world_props.resolved_variant over the active variants), None without one."""
    from app.core.props import active_variant_tiers
    from app.models.world_props import resolved_variant
    store = [int(e.get("variant") or 0) for e in active_variant_tiers(str(row.get("prop_id") or ""))]
    if not store:
        return None
    return store[resolved_variant(str(row.get("id") or ""), row.get("variant"), len(store))]


def _prop_line(rec: Dict[str, Any]) -> str:
    """One find_props line: id, name, category, size, mount, tags and the
    model URL the scatter / along rows take (E10)."""
    from app.core.props import MOUNT_KEY
    pid = str(rec.get("id") or "")
    tags = [str(t) for t in rec.get("tags") or [] if str(t).strip()]
    shown = ", ".join(tags[:_PROP_LINE_TAGS]) + (" …" if len(tags) > _PROP_LINE_TAGS else "")
    line = (f'{pid} "{_short(rec.get("name") or pid, 60)}" {rec.get("category") or "-"} '
            f"{_g(rec.get('width_m'))}×{_g(rec.get('depth_m'))}×{_g(rec.get('height_m'))} m "
            f"mount {rec.get(MOUNT_KEY) or '-'} tags {shown or '-'} "
            f"model /assets/props/{pid}/model")
    if not rec.get("has_model"):
        line += " · no mesh yet"
    line += _signs_text(pid)
    line += _variant_lights_text(pid, rec)
    if rec.get("shelter"):
        line += " · rain shelter"
    if rec.get("prop_motion"):
        from app.core import small_motion
        line += " · " + small_motion.describe(rec["prop_motion"])
    if rec.get("blocks"):
        pad = float(rec.get("block_pad_m") or 0.0)
        try:
            w = float(rec.get("width_m")) + 2 * pad
            d = float(rec.get("depth_m")) + 2 * pad
            if w <= 0 or d <= 0:
                # walk_blockers drops a box without area: it blocks nothing.
                line += " · blocks, but the footprint is too small to stop anyone"
            else:
                line += f" · blocks, footprint {_g(round(w, 3))}×{_g(round(d, 3))} m"
        except (TypeError, ValueError):
            line += " · blocks"
    return line


def _prop_matches_query(rec: Dict[str, Any], query_l: str) -> bool:
    tags = [str(t).lower() for t in rec.get("tags") or []]
    return any(query_l in str(s or "").lower() for s in (
        rec.get("id"), rec.get("name"), rec.get("description"), *tags))


@_tool("find_props", False, "find_props{query?, category?, tag?, mount?}",
       "3D props of the library (furniture, statues, rugs, wall art, lamps, plants) — "
       "id, size in metres, mount, tags and model URL for furnish_rooms, "
       "place_room_prop, place_world_prop, scatter and along rows, and which props block "
       "walkers; if nothing fits after 2–3 synonym searches, use create_prop (at most 6 per "
       "run) — never create an item instead")
def _find_props(step: _Step, args: Dict[str, Any]) -> str:
    from app.core.props import MOUNT_KEY, MOUNT_KINDS, list_props
    _only_keys(args, {"query", "category", "tag", "mount"}, "find_props")
    query = (_str(args, "query") or "").lower()
    category = (_str(args, "category") or "").lower()
    tag = (_str(args, "tag") or "").lower()
    mount = _str(args, "mount") or ""
    if mount and mount not in MOUNT_KINDS:
        raise ToolRefusal(f"mount {_shown(mount)} is none of " + ", ".join(MOUNT_KINDS))
    lines: List[str] = []
    # A read tool: the read-only listing writes no sidecar and starts no job.
    records = sorted(list_props(read_only=True),
                     key=lambda r: (str(r.get("name") or "").lower(), str(r.get("id") or "")))
    for rec in records:
        if rec.get("quest_run") or rec.get("building"):
            continue
        tags = [str(t).lower() for t in rec.get("tags") or []]
        if category and str(rec.get("category") or "").lower() != category:
            continue
        if tag and tag not in tags:
            continue
        if mount and rec.get(MOUNT_KEY) != mount:
            continue
        if query and not _prop_matches_query(rec, query):
            continue
        lines.append(_prop_line(rec))
    if not lines:
        return "no props match"
    return "\n".join(_cap_lines(lines, "narrow it with query, category, tag or mount"))


MAX_RUN_PROPS = 6
_CREATE_PROP_KEYS = {"name", "category", "width_m", "depth_m", "height_m",
                     "mount", "description", "prompt", "tags"}


@_tool("create_prop", True,
       "create_prop{name, category, width_m, depth_m, height_m, mount, description, "
       "prompt?, tags?}",
       "create a NEW library 3D prop (use only after find_props with 2–3 synonyms found "
       "nothing suitable; at most 6 per run; description in English of one isolated object) "
       "and queue its mesh generation — usable at once in place_room_prop, place_world_prop, "
       "scatter and along")
def _create_prop(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import props as props_mod
    from app.imagegen.base import media_generation_enabled
    _only_keys(args, _CREATE_PROP_KEYS, "create_prop")
    name = _str(args, "name", required=True)
    if len(name) > 60:
        raise ToolRefusal("'name' must be at most 60 characters")
    category = _str(args, "category") or ""
    if len(category) > 40:
        raise ToolRefusal("'category' must be at most 40 characters")
    dims: Dict[str, float] = {}
    for key in ("width_m", "depth_m", "height_m"):
        val = _num(args, key, required=True)
        if val < 0.05 or val > 20.0:
            raise ToolRefusal(f"'{key}' must be 0.05…20 m (got {_g(val)})")
        dims[key] = val
    mount = _str(args, "mount", required=True)
    if mount not in props_mod.MOUNT_KINDS:
        raise ToolRefusal(f"mount {_shown(mount)} is none of "
                          + ", ".join(props_mod.MOUNT_KINDS))
    description = _str(args, "description", required=True)
    if len(description) > props_mod.DESCRIPTION_MAX:
        raise ToolRefusal(f"'description' must be at most {props_mod.DESCRIPTION_MAX} characters")
    prompt = _str(args, "prompt") or ""
    raw_tags = args.get("tags")
    tags: List[str] = []
    if raw_tags is not None:
        if isinstance(raw_tags, str):
            tags = [t.strip() for t in re.split(r"[,\n]", raw_tags) if t.strip()]
        elif isinstance(raw_tags, list) and all(isinstance(t, str) for t in raw_tags):
            tags = [t.strip() for t in raw_tags if t.strip()]
        else:
            raise ToolRefusal("'tags' must be a list of strings")
        if len(tags) > 30:
            raise ToolRefusal("'tags' takes at most 30 tags")
    created_count = sum(
        1 for e in wr.entries(step.ctx.run_id)
        if e.get("target_kind") == "prop"
        and (e.get("inverse") or {}).get("op") == "delete_prop"
        and not (e.get("inverse") or {}).get("sign")
    )
    if created_count >= MAX_RUN_PROPS:
        raise ToolRefusal(f"this run already created its limit of {MAX_RUN_PROPS} props — "
                          "reuse existing pieces from find_props")
    q_low = name.lower()
    records = sorted(props_mod.list_props(read_only=True),
                     key=lambda r: (str(r.get("name") or "").lower(), str(r.get("id") or "")))
    similar: List[str] = []
    for rec in records:
        if rec.get("quest_run") or rec.get("building"):
            continue
        if _prop_matches_query(rec, q_low):
            similar.append(f'{rec.get("id")} "{_short(rec.get("name") or rec.get("id"), 60)}"')
            if len(similar) >= 3:
                break
    pid = props_mod.new_prop_id(name)
    inverse = {"op": "delete_prop", "id": pid}
    step.prepare()
    step.begin("prop", pid, inverse)

    def reconcile():
        now = props_mod.read_sidecar(pid, read_only=True)
        return None if not now else (pid, inverse, now)

    with step.writing(reconcile):
        stored = props_mod.create_prop(
            name=name, category=category,
            width_m=dims["width_m"], depth_m=dims["depth_m"], height_m=dims["height_m"],
            tags=tags, description=description, prompt=prompt,
            source="generated", mount=mount, prop_id=pid)
        if stored.get("id") != pid:
            raise ValueError(f"prop stored as {stored.get('id')!r}, not as {pid!r}")
    written = props_mod.read_sidecar(pid, read_only=True)
    vdims = props_mod.variant_dims(written)
    run_row = wr.get_run(step.ctx.run_id) or {}
    media_on = bool(media_generation_enabled() and run_row.get("media_enabled"))
    head = (f'created prop {pid} "{name}" '
            f'{_g(vdims["width_m"])}×{_g(vdims["depth_m"])}×{_g(vdims["height_m"])} m '
            f"mount {mount}")
    if media_on:
        face_num, texture_size = props_mod.auto_generation_size(
            vdims["width_m"], vdims["depth_m"], vdims["height_m"])
        try:
            started = props_mod.trigger_generation(
                pid, prompt=prompt, face_num=face_num, texture_size=texture_size)
        except Exception as e:  # noqa: BLE001 — the prop is stored and journalled
            logger.warning("world-dev create_prop %s: generation not started: %s", pid, e)
            started = False
        if started:
            line = (head + " — mesh generation queued; usable now in "
                    "place_room_prop / place_world_prop / along / scatter "
                    "(shows once its mesh exists)")
        else:
            line = (head + " — mesh generation could not start; the prop is stored "
                    "and the admin can generate it in Props")
    else:
        line = (head + " — no mesh generated (media off); "
                "the admin can generate it in Props")
    if similar:
        line += "; similar existing: " + ", ".join(similar)
    step.complete(written, line)
    return line


# ── Neon signs (Paket 5) ────────────────────────────────────────────────

#: Signs one run may create (built by the server in milliseconds, so they do
#: not count against MAX_RUN_PROPS).
MAX_RUN_SIGNS = 24
_SIGN_SPEC_ARGS = ("text", "glyphs", "form", "size_m", "colors", "back_color", "backplate",
                   "mount", "style", "flicker", "broken", "light")


def _checked_sign(raw: Dict[str, Any]) -> Dict[str, Any]:
    from app.core import sign_props
    try:
        return sign_props.check_spec(raw)
    except ValueError as exc:
        raise ToolRefusal(f"{exc} — read_manual{{signs}}") from None


def _sign_mount_hint(spec: Dict[str, Any], dims: Dict[str, float]) -> str:
    """How to stand it: the distance of its origin from the wall it hangs on."""
    if spec["mount"] != "wall":
        return "stands on its own frame (offset_y = the height of the roof or ground plate)"
    return (f"hangs flush with its origin {_g(round(dims['depth_m'] / 2, 3))} m in front of the wall, "
            "front (+z at yaw 0) away from it; offset_y = height of its lower edge")


@_tool("create_sign", True,
       "create_sign{name, text?, glyphs?, form?, size_m:[w,h], colors:[#rrggbb…], mount?, style?, "
       "flicker?, broken?, backplate?, back_color?, light?, variants?}",
       "build a NEON SIGN as a library prop from its description — ready at once, also with media "
       "off, with its own light: form band|blade|box|vertical|roof, text up to 24 characters, "
       "broken [positions that stay dark]; variants [{colors, back_color?}] = the same sign in other "
       "colours; place it like any prop; read_manual{signs} first")
def _create_sign(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import props as props_mod
    from app.core import sign_props
    _only_keys(args, {"name", "variants", *_SIGN_SPEC_ARGS}, "create_sign")
    name = _str(args, "name", required=True)
    if len(name) > 60:
        raise ToolRefusal("'name' must be at most 60 characters")
    if "size_m" not in args or "colors" not in args:
        raise ToolRefusal("'size_m' [width, height] and 'colors' are required — read_manual{signs}")
    base = {k: args[k] for k in _SIGN_SPEC_ARGS if k in args}
    specs = [_checked_sign(base)]
    variants = args.get("variants") or []
    room = props_mod.variant_max() - 1
    if not isinstance(variants, list) or len(variants) > room:
        raise ToolRefusal(f"'variants' must be a list of at most {room} further colour sets")
    for entry in variants:
        if not isinstance(entry, dict) or "colors" not in entry or set(entry) - {"colors", "back_color"}:
            raise ToolRefusal("a variant is {colors, back_color?}")
        specs.append(_checked_sign({**base, **entry}))
    made = sum(1 for e in wr.entries(step.ctx.run_id) if (e.get("inverse") or {}).get("sign"))
    if made >= MAX_RUN_SIGNS:
        raise ToolRefusal(f"this run already created its limit of {MAX_RUN_SIGNS} signs — "
                          "place an existing one again (find_props tag sign)")
    pid = props_mod.new_prop_id(name)
    inverse = {"op": "delete_prop", "id": pid, "sign": True}
    step.prepare()
    step.begin("prop", pid, inverse)

    def reconcile():
        now = props_mod.read_sidecar(pid, read_only=True)
        return None if not now else (pid, inverse, now)

    with step.writing(reconcile):
        sign_props.create(name, specs, prop_id=pid)
    written = props_mod.read_sidecar(pid, read_only=True)
    dims = props_mod.variant_dims(written)
    line = (f'created sign {pid} "{name}" {_g(dims["width_m"])}×{_g(dims["depth_m"])}×{_g(dims["height_m"])} m'
            f'{_signs_text(pid)}{_variant_lights_text(pid)} — built, usable now in place_world_prop / '
            f"place_room_prop; {_sign_mount_hint(specs[0], dims)}")
    step.complete(written, line)
    return line


@_tool("update_sign", True,
       "update_sign{prop_id, variant?, text?, glyphs?, form?, size_m?, colors?, back_color?, …}",
       "change a neon sign of create_sign and rebuild it at once — only the keys you send; every "
       "placement shows it. Without variant the change goes to every variant (colors / back_color "
       "need variant when there are several); read_manual{signs}")
def _update_sign(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import props as props_mod
    from app.core import sign_props
    _only_keys(args, {"prop_id", "variant", *_SIGN_SPEC_ARGS}, "update_sign")
    pid = _str(args, "prop_id", required=True)
    patch = {k: args[k] for k in _SIGN_SPEC_ARGS if k in args}
    if not patch:
        raise ToolRefusal("nothing to change — send at least one sign key")
    current = sign_props.signs(pid) if props_mod.safe_prop_id(pid) == pid else []
    if not current or not any(current):
        raise ToolRefusal(f"{_shown(pid)} is no sign of create_sign — find_props{{tag: \"sign\"}} lists them")
    variant = args.get("variant")
    if variant is not None and (isinstance(variant, bool) or not isinstance(variant, int)
                                or not 0 <= variant < len(current) or not current[variant]):
        raise ToolRefusal(f"'variant' must be a sign variant 0…{len(current) - 1}")
    targets = [variant] if variant is not None else [i for i, s in enumerate(current) if s]
    if len(targets) > 1 and {"colors", "back_color"} & set(patch):
        raise ToolRefusal(f"the sign has {len(targets)} colour variants — name 'variant' to change colours")
    wanted: Dict[int, Dict[str, Any]] = {}
    for i in targets:
        base = dict(current[i])
        if "form" in patch and patch["form"] != base["form"]:
            # A new form brings its own case and mounting.
            base.pop("backplate", None)
            base.pop("mount", None)
        spec = _checked_sign({**base, **patch})
        if spec != current[i]:
            wanted[i] = spec
    if not wanted:
        return "nothing to change"
    step.prepare()
    before = [{"variant": i, "sign": current[i], "light": props_mod.variant_light(pid, i)} for i in wanted]
    by_hand = {i: sign_props.hand_light(pid, i, current[i]) for i in wanted}
    inverse = {"op": "restore_sign", "prop_id": pid, "before": before, "automatic": [i for i, light in by_hand.items() if light == "auto"]}
    lights = {i: "auto" if "light" in patch else light for i, light in by_hand.items()}
    step.begin("prop", pid, inverse)

    def state():
        return wu.sign_state(pid, list(wanted))

    def reconcile():
        now = state()
        return None if wu._norm(now) == wu._norm(before) else (pid, inverse, now)

    with step.writing(reconcile):
        for i, spec in wanted.items():
            sign_props.store(pid, i, spec, light=lights[i])
    dims = props_mod.variant_dims(props_mod.read_sidecar(pid, read_only=True), next(iter(wanted)))
    line = (f"sign {pid} rebuilt ({', '.join(f'v{i}' for i in wanted)}) "
            f'{_g(dims["width_m"])}×{_g(dims["depth_m"])}×{_g(dims["height_m"])} m{_signs_text(pid)}'
            + ("; the light set by hand stays" if any(v != "auto" for v in lights.values()) else ""))
    step.complete(state(), line)
    return line


# ── Screens and holograms (Paket 6) ─────────────────────────────────────

def _checked_motion(kind: str, raw: Dict[str, Any]) -> Dict[str, Any]:
    from app.core import motion_props
    try:
        return motion_props.CHECK[kind](raw)
    except ValueError as exc:
        raise ToolRefusal(f"{exc} — read_manual{{motion}}") from None


def _picture_media(step: _Step, spec: Dict[str, Any]) -> bool:
    """Does the spec want pictures made? Refused while media are off."""
    from app.imagegen.base import media_generation_enabled
    if not any("prompt" in f and not f.get("stored") for f in spec.get("frames") or []):
        return False
    if not (media_generation_enabled() and (wr.get_run(step.ctx.run_id) or {}).get("media_enabled")):
        raise ToolRefusal("a frame {prompt} needs media generation, and media are off — "
                          "use text / glyph frames or {image: {location_id, file}}")
    return True


def _create_motion(step: _Step, args: Dict[str, Any], kind: str, keys: Tuple[str, ...]) -> str:
    from app.core import motion_props
    from app.core import props as props_mod
    _only_keys(args, {"name", *keys}, f"create_{kind}")
    name = _str(args, "name", required=True)
    if len(name) > 60:
        raise ToolRefusal("'name' must be at most 60 characters")
    spec = _checked_motion(kind, {k: args[k] for k in keys if k in args})
    pictures = _picture_media(step, spec)
    made = sum(1 for e in wr.entries(step.ctx.run_id) if (e.get("inverse") or {}).get("sign"))
    if made >= MAX_RUN_SIGNS:
        raise ToolRefusal(f"this run already created its limit of {MAX_RUN_SIGNS} signs, screens, holograms and effects — "
                          f"place an existing one again (find_props tag {kind})")
    pid = props_mod.new_prop_id(name)
    inverse = {"op": "delete_prop", "id": pid, "sign": True}
    step.prepare()
    step.begin("prop", pid, inverse)

    def reconcile():
        now = props_mod.read_sidecar(pid, read_only=True)
        return None if not now else (pid, inverse, now)

    with step.writing(reconcile):
        motion_props.create(name, kind, spec, prop_id=pid)
    written = props_mod.read_sidecar(pid, read_only=True)
    dims = props_mod.variant_dims(written)
    hint = (_sign_mount_hint(spec, dims) if kind == "screen" else
            "steam rises from the point it is placed at, offset_y lifts it" if spec.get("effect") == "steam" else
            f"the string hangs from its top edge — offset_y = height of the hooks minus {_g(dims['height_m'])} m"
            if kind == "effect" else
            "stands on its lower edge, offset_y lifts it; it stops nobody — put a blocking base under it if it should")
    line = (f'created {kind} {pid} "{name}" {_g(dims["width_m"])}×{_g(dims["depth_m"])}×{_g(dims["height_m"])} m'
            f'{_signs_text(pid)}{_variant_lights_text(pid)} — built, usable now in place_world_prop / place_room_prop'
            + (" / attach_sign" if kind == "screen" else "") + f"; {hint}")
    if pictures:
        started = motion_props.request_pictures(pid)
        line += ("; its pictures are being made" if started else "; its pictures could not be started — "
                 "the admin can make them in Props")
    step.complete(written, line)
    return line


def _update_motion(step: _Step, args: Dict[str, Any], kind: str, keys: Tuple[str, ...]) -> str:
    from app.core import motion_props
    from app.core import props as props_mod
    _only_keys(args, {"prop_id", *keys}, f"update_{kind}")
    pid = _str(args, "prop_id", required=True)
    patch = {k: args[k] for k in keys if k in args}
    if not patch:
        raise ToolRefusal(f"nothing to change — send at least one {kind} key")
    found = motion_props.of_prop(pid) if props_mod.safe_prop_id(pid) == pid else None
    if not found or found[0] != kind:
        raise ToolRefusal(f'{_shown(pid)} is no {kind} of create_{kind} — find_props{{tag: "{kind}"}} lists them')
    if props_mod.is_pending(pid):
        raise ToolRefusal(f"the pictures of {pid} are still being made — change it when they are there")
    current = found[1]
    if patch.get("effect", current.get("effect")) != current.get("effect"):
        raise ToolRefusal(f"{pid} is {current['effect']} — another effect is a new prop: create_effect")
    base = {k: v for k, v in current.items() if k not in ("scroll", "ticker") or patch.get("mode", current["mode"]) == k}
    # A prompt that stays keeps the picture already made for it.
    made = {f["prompt"]: f["stored"] for f in current.get("frames") or [] if "prompt" in f and f.get("stored")}
    if isinstance(patch.get("frames"), list):
        patch["frames"] = [{**f, "stored": made[f["prompt"].strip()]} if isinstance(f, dict) and isinstance(f.get("prompt"), str)
                           and f["prompt"].strip() in made else f for f in patch["frames"]]
    spec = _checked_motion(kind, {**base, **patch})
    if spec == current:
        return "nothing to change"
    pictures = _picture_media(step, spec)
    step.prepare()
    before = wu.motion_state(pid)
    by_hand = motion_props.hand_light(pid, kind, current)
    inverse = {"op": "restore_motion_prop", "prop_id": pid, "before": before, "automatic": by_hand == "auto"}
    light = "auto" if "light" in patch else by_hand
    step.begin("prop", pid, inverse)

    def reconcile():
        now = wu.motion_state(pid)
        return None if wu._norm(now) == wu._norm(before) else (pid, inverse, now)

    with step.writing(reconcile):
        motion_props.store(pid, kind, spec, light=light)
    now = wu.motion_state(pid)
    dims = props_mod.variant_dims(props_mod.read_sidecar(pid, read_only=True))
    line = (f"{kind} {pid} rebuilt {_g(dims['width_m'])}×{_g(dims['depth_m'])}×{_g(dims['height_m'])} m{_signs_text(pid)}"
            + ("; the light set by hand stays" if light != "auto" else ""))
    if pictures:
        line += ("; its new pictures are being made" if motion_props.request_pictures(pid)
                 else "; its new pictures could not be started")
    step.complete(now, line)
    return line


_SCREEN_ARGS = ("size_m", "mount", "frames", "mode", "interval_s", "transition", "scroll", "ticker", "glitch",
                "back_color", "light")
_HOLOGRAM_ARGS = ("source", "size_m", "color", "mode", "period_s", "flicker", "scanlines", "light")


@_tool("create_screen", True,
       "create_screen{name, size_m:[w,h], frames:[…1–8], mount?, mode?, interval_s?, transition?, scroll?, ticker?, "
       "glitch?, back_color?, light?}",
       "build a SCREEN that changes its pictures as a library prop, ready at once: a frame is {text?, glyphs?, colors?, "
       "back_color?} (no media needed), {image: {location_id, file}} from a place's gallery, or {prompt} (media on); mode "
       "slideshow|scroll|ticker|flicker; its light takes the colour of the picture; place it like a sign; "
       "read_manual{motion} first")
def _create_screen(step: _Step, args: Dict[str, Any]) -> str:
    return _create_motion(step, args, "screen", _SCREEN_ARGS)


@_tool("update_screen", True, "update_screen{prop_id, frames?, mode?, …}",
       "change a screen of create_screen — only the keys you send; frames replaces the whole list; every placement "
       "shows it; read_manual{motion}")
def _update_screen(step: _Step, args: Dict[str, Any]) -> str:
    return _update_motion(step, args, "screen", _SCREEN_ARGS)


@_tool("create_hologram", True,
       "create_hologram{name, source:{glyph}|{text}|{prop_id}, size_m:[w,h], color?, mode?, period_s?, flicker?, "
       "scanlines?, light?}",
       "build a see-through glowing HOLOGRAM as a library prop, ready at once: a glyph, a text or the shape of a library "
       "prop; mode turn|bob|still; it stops nobody; read_manual{motion} first")
def _create_hologram(step: _Step, args: Dict[str, Any]) -> str:
    return _create_motion(step, args, "hologram", _HOLOGRAM_ARGS)


@_tool("update_hologram", True, "update_hologram{prop_id, source?, color?, mode?, …}",
       "change a hologram of create_hologram — only the keys you send; every placement shows it; read_manual{motion}")
def _update_hologram(step: _Step, args: Dict[str, Any]) -> str:
    return _update_motion(step, args, "hologram", _HOLOGRAM_ARGS)


_EFFECT_ARGS = ("effect", "size_m", "height_m", "amount", "color", "length_m", "sag_m", "colors", "amplitude_deg",
                "period_s", "light")


@_tool("create_effect", True,
       "create_effect{name, effect: steam|cable|lanterns|bunting|laundry, …}",
       "an effect as a library prop, ready at once: STEAM from a point (a food stall, a manhole, a vent) or a STRING between "
       "two points that swings in the wind (cable, lanterns, bunting, laundry); it stops nobody; read_manual{motion} first")
def _create_effect(step: _Step, args: Dict[str, Any]) -> str:
    return _create_motion(step, args, "effect", _EFFECT_ARGS)


@_tool("update_effect", True, "update_effect{prop_id, size_m?, amount?, length_m?, …}",
       "change an effect of create_effect — only the keys you send; every placement shows it; read_manual{motion}")
def _update_effect(step: _Step, args: Dict[str, Any]) -> str:
    return _update_motion(step, args, "effect", _EFFECT_ARGS)


def _room_motion_target(placement_id: str) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """(location, room, placement) of a room prop named by its place id alone."""
    from app.models.world import list_locations
    found = [(loc, room, p) for loc in list_locations() for room in loc.get("rooms") or [] if isinstance(room, dict)
             for p in (room.get("layout") or {}).get("props") or []
             if isinstance(p, dict) and str(p.get("id") or "") == placement_id]
    if len(found) != 1:
        raise ToolRefusal(f"{'more than one' if found else 'no'} placement {_shown(placement_id)} — map_region lists the "
                          "world props, list_room_props the props of a place")
    return found[0]


@_tool("set_prop_motion", True,
       "set_prop_motion{prop_id | placement_id, kind: spin|sway|steam|blink|none|inherit, …}",
       "let a prop move: a fan spins, a lamp or cable sways in the wind, a stall steams, a warning light blinks — for every "
       "placement (prop_id) or for one (placement_id); none = still, inherit = one placement follows its prop again; "
       "read_manual{motion} first")
def _set_prop_motion(step: _Step, args: Dict[str, Any]) -> str:
    from app.core import props as prop_store
    from app.core import small_motion
    raw = {k: v for k, v in args.items() if k not in ("prop_id", "placement_id")}
    pid, placed = _str(args, "prop_id"), _str(args, "placement_id")
    if bool(pid) == bool(placed):
        raise ToolRefusal("give either 'prop_id' (every placement) or 'placement_id' (one)")
    kind = raw.get("kind")
    if kind in ("none", "inherit"):
        _only_keys(raw, {"kind"}, f"set_prop_motion kind {kind}")
        if kind == "inherit" and not placed:
            raise ToolRefusal("'inherit' is for a placement_id — a prop stands still with kind none")
        motion = {"kind": "none"} if kind == "none" and placed else None
    else:
        try:
            motion = small_motion.check(raw)
        except ValueError as exc:
            raise ToolRefusal(f"{exc} — read_manual{{motion}}") from None
    row = wu.world_prop_row(placed) if placed else None
    room_target = _room_motion_target(placed) if placed and row is None else None
    if placed:
        pid = str((row or room_target[2]).get("prop_id") or "")
    meta = prop_store.read_sidecar(pid, read_only=True) if prop_store.safe_prop_id(pid) == pid else {}
    if not meta:
        raise ToolRefusal(f"unknown prop {_shown(pid)} — find_props lists the props")
    _refuse_building_prop(meta)
    if meta.get("quest_run"):
        raise ToolRefusal(f"prop {_shown(pid)} belongs to a running quest — find_props lists the props")
    if motion and motion["kind"] != "none":
        try:
            small_motion.check_for(pid, motion)
        except ValueError as exc:
            raise ToolRefusal(str(exc)) from None
    shown = small_motion.describe(motion or {"kind": "none"})
    if row is not None:
        return _set_world_prop_motion(step, placed, motion, shown)
    if room_target:
        return _set_room_prop_motion(step, str(room_target[0]["id"]), placed, motion, shown)
    if small_motion.of_prop(pid) == motion:
        return "nothing to change"
    step.prepare()
    before = small_motion.of_prop(pid)
    inverse = {"op": "restore_prop_motion", "prop_id": pid, "before": before}
    step.begin("prop", pid, inverse)

    def reconcile():
        now = small_motion.of_prop(pid)
        return None if now == before else (pid, inverse, {"motion": now})

    with step.writing(reconcile):
        if prop_store.update_prop(pid, {small_motion.KEY: motion}) is None:
            raise ToolRefusal(f"unknown prop {_shown(pid)} — it was removed meanwhile")
    line = f"prop {pid} {shown} — every placement without a motion of its own follows it"
    step.complete({"motion": small_motion.of_prop(pid)}, line)
    return line


def _set_world_prop_motion(step: _Step, wid: str, motion: Optional[Dict[str, Any]], shown: str) -> str:
    from app.core.bulk_edit import GoneError
    from app.models import world_props as wp
    if wu.world_prop_row(wid).get("motion") == motion:
        return "nothing to change"
    step.prepare()
    before = wu.world_prop_row(wid)
    if before is None:
        raise ToolRefusal(f"world prop {_shown(wid)} was removed meanwhile")
    inverse = {"op": "restore_world_prop", "row": before}
    step.begin("world_prop", wid, inverse)

    def reconcile():
        stored = wu.world_prop_row(wid)
        return None if stored is None or stored == before else (wid, inverse, stored)

    with step.writing(reconcile):
        try:
            wp.save_world_prop({**copy.deepcopy(before), "motion": motion}, must_exist=True)
        except GoneError:
            raise ToolRefusal(f"world prop {_shown(wid)} was removed meanwhile") from None
    line = f"world prop {wid} " + (shown if motion else "follows its prop again")
    step.complete(wu.world_prop_row(wid), line)
    return line


def _set_room_prop_motion(step: _Step, lid: str, place_id: str, motion: Optional[Dict[str, Any]], shown: str) -> str:
    from app.models.world import get_location_by_id, upsert_location, world_write_lock

    def find(loc: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        return next((p for room in (loc or {}).get("rooms") or [] if isinstance(room, dict)
                     for p in (room.get("layout") or {}).get("props") or []
                     if isinstance(p, dict) and str(p.get("id") or "") == place_id), None)

    if (find(get_location_by_id(lid)) or {}).get("motion") == motion:
        return "nothing to change"
    step.prepare()
    with world_write_lock:
        before = copy.deepcopy(get_location_by_id(lid))
        updated = copy.deepcopy(before)
        placement = find(updated)
        if placement is None:
            raise ToolRefusal(f"placement {_shown(place_id)} was removed meanwhile")
        placement.pop("motion", None)
        if motion:
            placement["motion"] = motion
        step.begin("location", lid, {"op": "restore_location", "id": lid, "before": before})

        def reconcile():
            b, w = wu.diff_keys(before, get_location_by_id(lid))
            return (lid, {"op": "restore_location", "id": lid, "before": b}, w) if b else None

        with step.writing(reconcile):
            if not upsert_location(updated, sync_world=True):
                raise ValueError(f"location {lid} was not stored")
        _old, new = wu.diff_keys(before, get_location_by_id(lid))
    line = f"room prop {place_id} of {lid} " + (shown if motion else "follows its prop again")
    step.complete(new, line)
    return line
