"""Neon signs as library props (Paket 5): strict spec check, store, rebuild.

A sign is an ordinary prop — placement, blocking, light, undo and wet
reflections are the prop's. Each variant carries its ``sign`` spec and both
model tiers built from it (``sign_mesh``).
"""
import copy
import re
from typing import Any, Dict, List, Optional

from app.core import sign_font, sign_mesh

BACKPLATES = ("none", "sheet", "box", "grid")
MOUNTS = ("wall", "floor", "roof")
FLICKERS = ("none", "neon", "pulse", "buzz")
TEXT_MAX = 24
GLYPHS_MAX = 6
SIZE_M = (0.2, 12.0)
DEFAULTS: Dict[str, Any] = {
    "text": "", "glyphs": [], "form": "band", "size_m": [2.0, 0.6], "colors": ["#ff2fa8"],
    "back_color": "#15151a", "backplate": "sheet", "mount": "wall", "style": "tube",
    "flicker": "none", "broken": [],
}
KEYS = (*DEFAULTS, "light")
_FORM_PLATE = {"band": "sheet", "blade": "box", "vertical": "box", "box": "box", "roof": "none"}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _one_of(raw: Dict[str, Any], key: str, allowed, default: str) -> str:
    value = raw.get(key, default)
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"'{key}' {value!r} is none of " + ", ".join(allowed))
    return value


def _colour(value: Any, key: str) -> str:
    if not isinstance(value, str) or not _HEX.match(value):
        raise ValueError(f"'{key}' must be #rrggbb")
    return value.lower()


def check_spec(raw: Any) -> Dict[str, Any]:
    """STRICT: the canonical spec, or ValueError naming the first unusable
    value — nothing is clamped or dropped."""
    if not isinstance(raw, dict):
        raise ValueError("the sign must be an object")
    unknown = sorted(set(raw) - set(KEYS))
    if unknown:
        raise ValueError(f"unknown sign key(s) {', '.join(unknown)} — allowed: " + ", ".join(KEYS))
    text = raw.get("text") or ""
    if not isinstance(text, str):
        raise ValueError("'text' must be a string")
    text = "\n".join(line.strip() for line in text.strip().split("\n"))
    letters = text.replace("\n", "")
    if len(letters) > TEXT_MAX:
        raise ValueError(f"'text' has {len(letters)} characters — at most {TEXT_MAX}")
    if "\n\n" in text:
        raise ValueError("'text' has an empty line")
    absent = sign_font.missing(text)
    if absent:
        raise ValueError("the tube font has no " + " ".join(repr(c) for c in absent)
                         + " — letters A–Z ÄÖÜß, digits and simple punctuation")
    glyphs = raw.get("glyphs") or []
    if not isinstance(glyphs, list) or len(glyphs) > GLYPHS_MAX:
        raise ValueError(f"'glyphs' must be a list of at most {GLYPHS_MAX} names")
    for g in glyphs:
        if g not in sign_font.GLYPHS:
            raise ValueError(f"unknown glyph {g!r} — one of: " + ", ".join(sign_font.GLYPHS))
    if sum(g in sign_font.FRAMES for g in glyphs) > 1:
        raise ValueError("a sign takes one frame")
    if not letters.strip() and not glyphs:
        raise ValueError("a sign needs 'text' or 'glyphs'")
    form = _one_of(raw, "form", sign_mesh.FORMS, DEFAULTS["form"])
    size = raw.get("size_m", DEFAULTS["size_m"])
    if (not isinstance(size, (list, tuple)) or len(size) != 2
            or any(isinstance(v, bool) or not isinstance(v, (int, float))
                   or not SIZE_M[0] <= v <= SIZE_M[1] for v in size)):
        raise ValueError(f"'size_m' must be [width, height], each {SIZE_M[0]:g}…{SIZE_M[1]:g} m")
    colors = raw.get("colors", DEFAULTS["colors"])
    if not isinstance(colors, list) or not 1 <= len(colors) <= 3:
        raise ValueError("'colors' must be a list of 1…3 tube colours")
    mount = _one_of(raw, "mount", MOUNTS, "roof" if form == "roof" else "wall")
    if form == "roof" and mount == "wall":
        raise ValueError("form roof stands on its own frame — mount roof or floor")
    plate = _one_of(raw, "backplate", BACKPLATES, _FORM_PLATE[form])
    if form == "box" and plate != "box":
        raise ValueError("form box is its own case — leave 'backplate' out")
    spec: Dict[str, Any] = {
        "text": text, "glyphs": list(glyphs), "form": form,
        "size_m": [round(float(v), 3) for v in size],
        "colors": [_colour(c, "colors") for c in colors],
        "back_color": _colour(raw.get("back_color", DEFAULTS["back_color"]), "back_color"),
        "backplate": plate, "mount": mount,
        "style": _one_of(raw, "style", sign_font.STYLES, DEFAULTS["style"]),
        "flicker": _one_of(raw, "flicker", FLICKERS, DEFAULTS["flicker"]),
        "broken": _broken(raw.get("broken") or [], text, glyphs, form),
    }
    cell = sign_mesh.layout(spec)["cell_m"]
    if cell and cell < sign_mesh.MIN_CELL_M:
        need = sign_mesh.MIN_CELL_M / cell if cell > 0 else 10
        raise ValueError(f"the letters would be {cell * 100:.1f} cm high on this size — at least "
                         f"{sign_mesh.MIN_CELL_M * 100:g} cm: make the sign about {need:.1f}× larger or the text shorter")
    if "light" in raw:
        spec["light"] = _light(raw["light"])
    return spec


def _broken(raw: Any, text: str, glyphs: List[str], form: str) -> List[Any]:
    if not isinstance(raw, list):
        raise ValueError("'broken' must be a list of character positions")
    if raw and form == "box":
        raise ValueError("form box has printed letters — 'broken' needs tubes")
    names = sign_mesh.characters({"text": text, "glyphs": glyphs})
    out: Dict[int, Any] = {}
    for entry in raw:
        index, mode = entry, "dark"
        if isinstance(entry, dict):
            if set(entry) - {"index", "mode"}:
                raise ValueError("a 'broken' entry is a position or {index, mode}")
            index, mode = entry.get("index"), entry.get("mode", "dark")
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(names):
            raise ValueError(f"'broken' position {index!r} is outside 0…{len(names) - 1} (the characters of the "
                             "text without line breaks, then the glyphs)")
        if mode not in ("dark", "flicker"):
            raise ValueError("'broken' mode must be dark or flicker")
        if names[index] == " ":
            raise ValueError(f"'broken' position {index} is a space")
        out[index] = index if mode == "dark" else {"index": index, "mode": mode}
    return [out[i] for i in sorted(out)]


def _light(raw: Any) -> Optional[Dict[str, Any]]:
    """The override of the automatic light: null = none, else some of its keys."""
    from app.core import props
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("'light' must be an object or null")
    props.check_light({"color": "#ffffff", **raw})
    return copy.deepcopy(raw)


def final_light(spec: Dict[str, Any], automatic: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The light the variant stores: the automatic one under the override."""
    from app.core import props
    if automatic is None or ("light" in spec and spec["light"] is None):
        return None
    merged = {**automatic, **(spec.get("light") or {})}
    if int(merged.get("lamps") or 1) > len(merged["points"]):
        merged["lamps"] = len(merged["points"])
    return props.sanitize_light(merged)


def describe(spec: Dict[str, Any]) -> str:
    """One short line for the listings: text, form, colours, what is broken."""
    parts = [f"sign {spec['form']}"]
    if spec["text"]:
        parts.append('"' + spec["text"].replace("\n", " / ") + '"')
    if spec["glyphs"]:
        parts.append("+".join(spec["glyphs"]))
    parts.append("/".join(spec["colors"]))
    if spec["flicker"] != "none":
        parts.append(f"flicker {spec['flicker']}")
    if spec["broken"]:
        parts.append("broken " + ",".join(str(b if isinstance(b, int) else f"{b['index']}~") for b in spec["broken"]))
    return " ".join(parts)


def automatic_description(spec: Dict[str, Any]) -> str:
    return f"Neon sign: {describe(spec)}"


def signs(prop_id: str) -> List[Optional[Dict[str, Any]]]:
    """The sign spec of every variant in store order (None = no sign)."""
    from app.core import props
    meta = props.read_sidecar(prop_id, read_only=True)
    return [copy.deepcopy(e.get("sign")) for e in props._variant_list(meta)] if meta else []


def create(name: str, specs: List[Dict[str, Any]], *, prop_id: str = "", tags: Any = None) -> Dict[str, Any]:
    """Create the prop with one variant per CHECKED spec and build them. A
    failure removes the half-made prop again."""
    from app.core import props
    first = specs[0]
    record = props.create_prop(
        name=name, category="signs", tags=["sign", "neon", *(tags or [])],
        description=automatic_description(first), source="sign_build",
        mount="wall" if first["mount"] == "wall" else "floor", prop_id=prop_id,
        width_m=1, depth_m=1, height_m=1)
    pid = record["id"]
    try:
        for index in range(1, len(specs)):
            if props.add_variant(pid, 0) != index:
                raise ValueError("the prop takes no further variant")
        for index, spec in enumerate(specs):
            store(pid, index, spec)
    except Exception:
        props.delete_prop(pid)
        raise
    return props.read_sidecar(pid, read_only=True)


def store(prop_id: str, variant: int, spec: Dict[str, Any], *, light: Any = "auto") -> None:
    """Build one variant from its CHECKED spec and publish it. ``light`` keeps
    a light somebody set by hand (``"auto"`` = the one of the spec)."""
    from app.core import props
    from app.core.scene_recipe import invalidate_prop_lib_token
    built = sign_mesh.build(spec)
    chosen = final_light(spec, built["light"]) if light == "auto" else light
    old = signs(prop_id)[variant]
    props.save_sign(prop_id, variant, spec, built, chosen, sign_mesh.fingerprint(spec),
                    (automatic_description(old) if old else "", automatic_description(spec)))
    invalidate_prop_lib_token()


def hand_light(prop_id: str, variant: int, spec: Dict[str, Any]) -> Any:
    """The stored light when it is not the one ``spec`` gives by itself (somebody
    changed it with set_prop_light or the editor), else ``"auto"``."""
    return set_by_hand(prop_id, variant, spec, sign_mesh.build(spec)["light"])


def set_by_hand(prop_id: str, variant: int, spec: Dict[str, Any], automatic: Optional[Dict[str, Any]]) -> Any:
    """The stored light, ``"auto"`` when it was computed: from ``spec``
    (``automatic``), or with the model that is there, which in a world variant
    may be older than the spec (props.MODEL_FACTS_KEY; a screen's ``motion``
    remembers the colour its pictures gave the light)."""
    from app.core import props
    entry = props._variant_list(props.read_sidecar(prop_id, read_only=True))[variant]
    stored, computed = props.variant_light(prop_id, variant), [final_light(spec, automatic)]
    colors = (entry.get("motion") or {}).get("colors")
    if automatic and colors:
        computed.append(final_light(spec, {**automatic, "color": colors[0]}))
    facts = entry.get(props.MODEL_FACTS_KEY) or {}
    if "light" in facts:
        computed.append(facts["light"])
    return "auto" if stored in computed else stored
