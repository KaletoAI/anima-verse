"""The item-wide description of a thin accessory (Ruling A118, spec
``docs/superpowers/specs/2026-11-16-accessories-design.md`` § 5): ``outfit_piece.jewellery``.

An outfit piece in mode ``accessory`` (``garment_set.ACCESSORY``) carries::

    jewellery: {kind, band, buckle, chain, metal, color?, pendant, side, finger?, sway, earring, ring}

A234 adds ``band.at`` (where a strap goes round: thigh / upper_arm / chest) and ``earring: {style, size_mm}`` (stud /
hoop built on the CPU, ``drop`` = the item-image mesh hung under the lobe — the necklace pendant's job).
A238 adds the ring: ``finger`` (thumb included), ``side`` left / right only, ``ring: {along}`` (where on the finger's
proximal bone it sits, a share from the knuckle), the band's width ``band.width_cm`` in ``RANGES["ring_width_cm"]`` (a stored width
outside it is another kind's band and becomes the ring's default, it is not clamped) and its depth
``chain.thickness_mm``. Its size is never stored: it is computed per body from the skeleton (``accessory_ring``).

The glasses (bug round 2026-11-20) carry their own block ``glasses: {shape, size, rim_mm, frame, temple, lens: {tint,
opacity, mirror, color?}}`` (``normalize_glasses``); the frame colour is the existing ``metal`` (a metal frame) or
``color`` (an acetate frame). Their size is computed per body from the face (``accessory_glasses``).

Part links (plan-anhaenger, design G): a buckle, a pendant or a side charm is an item of its own — a PART: an
outfit piece in mode accessory without a slot whose ``jewellery.kind`` is ``charm`` and whose ``charm: {size_mm, mount,
flip}`` holds its defaults. A host refers to its parts by link: the necklace ``pendant: {item, size_mm?, gem_color?}``,
the belt ``buckle: {item, size_mm?}`` and ``charms: [{item, at, mount?, drop_cm?}]`` (at most ``MAX_CHARMS``).
``links`` lists them in one shape. The earrings' drop is no part: its own item image is the drop, its size stays in
``pendant: {size_mm}`` (``image_part_mm``).

Every shape value is item-wide; only what is measured from a body (the neck curve) is per character
(``accessory_build``). ``normalize`` fills the defaults and clamps; ``suggest_kind`` proposes a kind from the slots and
the item's words — a suggestion the Wardrobe shows, never stored silently. Pure: no I/O.
"""
import copy
import re
from typing import Any, Dict, List, Optional, Tuple

#: The kinds of spec § 5 (generic accessory words).
KINDS: Tuple[str, ...] = ("necklace", "choker", "earrings", "bracelet", "ring", "anklet", "belt", "strap", "glasses",
                          "charm")
#: The kinds built (A216 the necklace, A234 every other kind, the glasses in the bug round 2026-11-20).
BUILT_KINDS: Tuple[str, ...] = ("necklace", "belt", "choker", "anklet", "bracelet", "earrings", "strap", "ring",
                                "glasses")
CHAIN_STYLES: Tuple[str, ...] = ("cable", "box", "rope", "none")
#: The chain's material (A225): the metals, then the cords (a pendant on a leather cord, a string or a fabric band).
#: The stored key stays ``metal`` (spec § 5).
CORDS: Tuple[str, ...] = ("leather", "string", "fabric")
METALS: Tuple[str, ...] = ("gold", "silver", "rose_gold", "black", "custom") + CORDS
SIDES: Tuple[str, ...] = ("left", "right", "both")
#: A238: a ring is on one hand (``side`` left / right; ``both`` is stored as ``RING_DEFAULT_SIDE``).
RING_SIDES: Tuple[str, ...] = ("left", "right")
RING_DEFAULT_SIDE = "left"
FINGERS: Tuple[str, ...] = ("thumb", "index", "middle", "ring", "little")
SWAY: Tuple[str, ...] = ("off", "light")
BAND_LAYERS: Tuple[str, ...] = ("auto", "body")
BAND_MATERIALS: Tuple[str, ...] = ("leather", "metal", "fabric", "from_image")
#: The kinds that link one pendant item (design G): the necklace and, since 2026-12-14, the choker.
PENDANT_HOSTS: Tuple[str, ...] = ("necklace", "choker")
#: Where a strap goes round (A234).
STRAP_AT: Tuple[str, ...] = ("thigh", "upper_arm", "chest")
#: Earring styles (A234): procedural stud / hoop, or ``drop`` from the item image (1 hub job per item).
EARRING_STYLES: Tuple[str, ...] = ("stud", "hoop", "drop")
#: The kinds whose ``band`` is a flat strip (the rest of ``band`` — ``height_cm`` — moves any ring-shaped kind).
BAND_KINDS: Tuple[str, ...] = ("belt", "choker", "strap")
#: The kinds that are a round tube around a limb (the ring is sized from the skeleton instead, ``accessory_ring``).
TUBE_KINDS: Tuple[str, ...] = ("anklet", "bracelet")

#: Glasses (``accessory_glasses``): the frame outline, its size step, the frame material, how the temples end and the
#: lens tints. "Sunglasses" is a lens setting (a tint at ``SUN_OPACITY``), not a kind of its own.
GLASSES_SHAPES: Tuple[str, ...] = ("round", "rectangular", "cat_eye", "aviator")
GLASSES_SIZES: Tuple[str, ...] = ("narrow", "regular", "wide")
GLASSES_FRAMES: Tuple[str, ...] = ("metal", "acetate")
GLASSES_TEMPLES: Tuple[str, ...] = ("straight", "hook")
LENS_TINTS: Tuple[str, ...] = ("clear", "grey", "brown", "green", "custom")
#: The rim's thickness (mm) when none is stored, per frame material.
GLASSES_RIM_MM: Dict[str, float] = {"metal": 2.0, "acetate": 3.5}
#: A lens's opacity when none is stored: a clear lens shows a faint glint, a tinted one is a sunglass lens.
CLEAR_OPACITY = 0.08
SUN_OPACITY = 0.8
#: ``lens.tint`` -> its sRGB colour (``custom``: ``lens.color``).
LENS_COLORS: Dict[str, str] = {"clear": "#ffffff", "grey": "#2b2b2b", "brown": "#5a3a1e", "green": "#2e4a32"}
#: An acetate frame's colour when none is stored, and its finish (roughness; metalness 0).
ACETATE_COLOR = "#1c1c1c"
ACETATE_ROUGHNESS = 0.35
#: A mirrored lens's surface (metalness, roughness).
MIRROR_SURFACE: Tuple[float, float] = (1.0, 0.1)

#: Spec § 5 defaults (plan Task 3).
DEFAULTS: Dict[str, Any] = {
    "band": {"height_cm": 0.0, "width_cm": 4.0, "layer": "auto", "material": "from_image", "at": "thigh"},
    "earring": {"style": "stud", "size_mm": 6.0},
    "buckle": None,
    "chain": {"drop_cm": 4.0, "thickness_mm": 1.5, "style": "cable"},
    "metal": "gold",
    "pendant": None,
    "side": "both",
    "sway": "off",
}
#: The earrings' drop size when none is stored (its own item image is the drop).
PENDANT_DEFAULTS: Dict[str, Any] = {"size_mm": 18.0}

#: Part items (design G): where a side charm sits on a belt, in degrees about the body's vertical axis from the front
#: (+X is the body's left, as in ``accessory_pendant.TEST_POSES``), how it is fastened, and the most per belt.
CHARM_AT: Tuple[str, ...] = ("front", "left_hip", "right_hip")
AT_DEG: Dict[str, float] = {"front": 0.0, "left_hip": 90.0, "right_hip": -90.0}
CHARM_MOUNTS: Tuple[str, ...] = ("flat", "hang")
MAX_CHARMS = 6
#: A part's own defaults (``charm`` block): its size (longest side), how it is fastened, and whether the mesh's back
#: is its front.
CHARM_DEFAULTS: Dict[str, Any] = {"size_mm": 30.0, "mount": "flat", "flip": False}
#: The roles of a link.
LINK_ROLES: Tuple[str, ...] = ("pendant", "buckle", "charm")
#: A cord is thicker than a chain (A225): its thickness when none is stored.
CORD_THICKNESS_MM = 2.5

#: Clamp ranges ``(low, high)`` of the numeric fields.
RANGES: Dict[str, Tuple[float, float]] = {
    "drop_cm": (0.0, 30.0), "thickness_mm": (0.5, 6.0), "width_cm": (0.5, 12.0), "size_mm": (3.0, 120.0),
    "height_cm": (-30.0, 30.0), "earring_mm": (2.0, 60.0),
    # A238: a ring band's width (cm, 1.5–12 mm) and where it sits along the finger's proximal bone (share from the
    # knuckle; the ends are the joints, where a ring cannot sit)
    "ring_width_cm": (0.15, 1.2), "ring_along": (0.15, 0.85),
    # glasses: the rim's thickness (mm) and a lens's opacity (0 = invisible, 0.9 = nearly black)
    "rim_mm": (0.8, 5.0), "lens_opacity": (0.0, 0.9),
}
#: A234: a choker / strap / belt's width when none is stored (a 4 cm belt is a 1.5 cm choker).
KIND_WIDTH_CM: Dict[str, float] = {"belt": 4.0, "choker": 1.5, "strap": 2.5, "ring": 0.3}
#: A238: a ring's place along the proximal bone when none is stored (its middle).
RING_ALONG = 0.5
#: A234: a bracelet / anklet / ring's thickness when none is stored.
KIND_THICKNESS_MM: Dict[str, float] = {"bracelet": 2.5, "anklet": 1.5, "ring": 2.0}
#: Named drop lengths below the jugular notch (spec § 4).
DROP_PRESETS: Dict[str, float] = {"collar": 4.0, "princess": 10.0, "matinee": 20.0}

#: ``metal`` -> (base colour, roughness, metalness): the metals at metalness 1.0 (plan Global Constraints), the
#: cords (A225) at 0.0.
METAL_PRESETS: Dict[str, Tuple[str, float, float]] = {
    "gold": ("#d4af37", 0.25, 1.0), "silver": ("#c0c0c0", 0.2, 1.0), "rose_gold": ("#b76e79", 0.25, 1.0),
    "black": ("#1c1c1c", 0.35, 1.0),
    "leather": ("#5b3a24", 0.75, 0.0), "string": ("#d9cfb4", 0.9, 0.0), "fabric": ("#2e2a26", 0.85, 0.0),
}
#: The roughness of ``metal: custom``.
CUSTOM_ROUGHNESS = 0.25

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _num(value: Any, key: str, default: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = float(default)
    if v != v:   # NaN
        v = float(default)
    lo, hi = RANGES[key]
    return round(min(max(v, lo), hi), 3)


def _in_range(value: Any, key: str) -> bool:
    """``value`` is a finite number inside ``RANGES[key]``."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    lo, hi = RANGES[key]
    return lo <= v <= hi


def _choice(value: Any, allowed: Tuple[str, ...], default: str) -> str:
    return value if isinstance(value, str) and value in allowed else default


def _link_item(value: Any) -> str:
    """The linked part's item id, '' when it is not a safe one."""
    if not isinstance(value, str):
        return ""
    from app.models.inventory import safe_item_id
    return safe_item_id(value)


def _link(raw: Any) -> Optional[Dict[str, Any]]:
    """A pendant / buckle link ``{item, size_mm?}``; None without a valid item (D1: ``from_image`` is gone)."""
    if not isinstance(raw, dict):
        return None
    item = _link_item(raw.get("item"))
    if not item:
        return None
    out: Dict[str, Any] = {"item": item}
    if raw.get("size_mm") is not None:
        out["size_mm"] = _num(raw["size_mm"], "size_mm", CHARM_DEFAULTS["size_mm"])
    return out


def _at(value: Any) -> Any:
    """A charm's place on the belt: a ``CHARM_AT`` name or an angle in degrees wrapped to [−180, 180)."""
    if isinstance(value, str):
        return value if value in CHARM_AT else "front"
    try:
        d = float(value)
    except (TypeError, ValueError):
        return "front"
    if d != d or d in (float("inf"), float("-inf")):
        return "front"
    return round(((d + 180.0) % 360.0) - 180.0, 3)


def _charms(raw: Any) -> List[Dict[str, Any]]:
    """A belt's side charms ``[{item, at, mount?, drop_cm}]`` — the first ``MAX_CHARMS`` valid ones."""
    out: List[Dict[str, Any]] = []
    for c in raw if isinstance(raw, list) else []:
        if len(out) >= MAX_CHARMS:
            break
        if not isinstance(c, dict):
            continue
        item = _link_item(c.get("item"))
        if not item:
            continue
        entry: Dict[str, Any] = {"item": item, "at": _at(c.get("at", "front")),
                                 "drop_cm": _num(c.get("drop_cm", 0.0), "drop_cm", 0.0)}
        if c.get("mount") in CHARM_MOUNTS:
            entry["mount"] = c["mount"]
        if c.get("size_mm") is not None:
            entry["size_mm"] = _num(c["size_mm"], "size_mm", CHARM_DEFAULTS["size_mm"])
        out.append(entry)
    return out


def at_deg(at: Any) -> float:
    """The angle (degrees, +90 the body's left) of a charm's ``at``."""
    return float(AT_DEG[at]) if isinstance(at, str) else float(at)


def links(spec: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every part link of a normalized ``spec``: ``{role, index, item, size_mm, at_deg, mount, drop_cm}`` — the buckle
    or the pendant first, then the charms in their order. ``size_mm`` / ``mount`` None: the part's own."""
    if not spec:
        return []
    out: List[Dict[str, Any]] = []
    kind = spec.get("kind")
    head = "buckle" if kind == "belt" else "pendant" if kind in PENDANT_HOSTS else ""
    if head and isinstance(spec.get(head), dict) and spec[head].get("item"):
        # 2026-12-14: a choker's pendant sits at the front with the part's own mount (``accessory_parts.
        # effective_mount``): flat on the band, or hanging from the band's lower edge — half its width below the
        # centre line the parts are placed on. A necklace's hangs at the chain's lowest point (its own builder).
        choker = kind == "choker"
        out.append({"role": head, "index": 0, "item": spec[head]["item"], "size_mm": spec[head].get("size_mm"),
                    "at_deg": 0.0, "mount": None,
                    "drop_cm": round(float(spec["band"]["width_cm"]) / 2.0, 3) if choker else 0.0})
    if kind == "belt":
        for i, c in enumerate(spec.get("charms") or []):
            out.append({"role": "charm", "index": i, "item": c["item"], "size_mm": c.get("size_mm"),
                        "at_deg": at_deg(c.get("at", "front")), "mount": c.get("mount"),
                        "drop_cm": float(c.get("drop_cm") or 0.0)})
    return out


def normalize(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The full description of ``raw`` (a stored ``jewellery`` dict): defaults filled in, numbers clamped to
    ``RANGES``, unknown choices replaced by the default. ``ValueError`` for a missing or unknown ``kind``."""
    raw = raw if isinstance(raw, dict) else {}
    kind = raw.get("kind")
    if kind not in KINDS:
        raise ValueError(f"unknown accessory kind {kind!r}")
    d = DEFAULTS
    metal = _choice(raw.get("metal"), METALS, d["metal"])
    thick_default = CORD_THICKNESS_MM if metal in CORDS else KIND_THICKNESS_MM.get(kind, d["chain"]["thickness_mm"])
    width_default = KIND_WIDTH_CM.get(kind, d["band"]["width_cm"])
    width_key = "ring_width_cm" if kind == "ring" else "width_cm"
    band_raw = raw.get("band") if isinstance(raw.get("band"), dict) else {}
    width_raw = band_raw.get("width_cm", width_default)
    if kind == "ring" and not _in_range(width_raw, width_key):
        # a ring's width outside its range is another kind's band (a ring stored before A238 carries the 4 cm
        # default, a switch from a belt or a strap keeps theirs): the ring's own default, never that width clamped
        width_raw = width_default
    chain_raw = raw.get("chain") if isinstance(raw.get("chain"), dict) else {}
    out: Dict[str, Any] = {
        "kind": kind,
        "band": {"height_cm": _num(band_raw.get("height_cm", d["band"]["height_cm"]), "height_cm", 0.0),
                 "width_cm": _num(width_raw, width_key, width_default),
                 "layer": _choice(band_raw.get("layer"), BAND_LAYERS, d["band"]["layer"]),
                 "material": _choice(band_raw.get("material"), BAND_MATERIALS, d["band"]["material"]),
                 "at": _choice(band_raw.get("at"), STRAP_AT, d["band"]["at"])},
        "chain": {"drop_cm": _num(chain_raw.get("drop_cm", d["chain"]["drop_cm"]), "drop_cm", 4.0),
                  "thickness_mm": _num(chain_raw.get("thickness_mm", thick_default), "thickness_mm", thick_default),
                  "style": _choice(chain_raw.get("style"), CHAIN_STYLES, d["chain"]["style"])},
        "metal": metal,
        "side": _choice(raw.get("side"), SIDES, d["side"]),
        "sway": _choice(raw.get("sway"), SWAY, d["sway"]),
    }
    ear_raw = raw.get("earring") if isinstance(raw.get("earring"), dict) else {}
    out["earring"] = {"style": _choice(ear_raw.get("style"), EARRING_STYLES, d["earring"]["style"]),
                      "size_mm": _num(ear_raw.get("size_mm", d["earring"]["size_mm"]), "earring_mm",
                                      d["earring"]["size_mm"])}
    if kind == "belt":
        out["buckle"] = _link(raw.get("buckle"))
        out["charms"] = _charms(raw.get("charms"))
    if kind in PENDANT_HOSTS:
        pendant = _link(raw.get("pendant"))
        if pendant is not None and isinstance((raw.get("pendant") or {}).get("gem_color"), str) \
                and _HEX.match(raw["pendant"]["gem_color"]):
            pendant["gem_color"] = raw["pendant"]["gem_color"].lower()
        out["pendant"] = pendant
    if kind == "earrings":
        # the drop's size (its own item image is the drop — no link, no ``from_image``)
        ear_p = raw.get("pendant") if isinstance(raw.get("pendant"), dict) else {}
        out["pendant"] = {"size_mm": _num(ear_p.get("size_mm", PENDANT_DEFAULTS["size_mm"]), "size_mm",
                                          PENDANT_DEFAULTS["size_mm"])}
    if kind == "charm":
        c_raw = raw.get("charm") if isinstance(raw.get("charm"), dict) else {}
        out["charm"] = {"size_mm": _num(c_raw.get("size_mm", CHARM_DEFAULTS["size_mm"]), "size_mm",
                                        CHARM_DEFAULTS["size_mm"]),
                        "mount": _choice(c_raw.get("mount"), CHARM_MOUNTS, CHARM_DEFAULTS["mount"]),
                        "flip": bool(c_raw.get("flip", CHARM_DEFAULTS["flip"]))}
    if isinstance(raw.get("color"), str) and _HEX.match(raw["color"]):
        out["color"] = raw["color"].lower()
    if raw.get("finger") in FINGERS:
        out["finger"] = raw["finger"]
    if kind == "ring":
        out["finger"] = out.get("finger") or "ring"
        out["side"] = _choice(raw.get("side"), RING_SIDES, RING_DEFAULT_SIDE)
        ring_raw = raw.get("ring") if isinstance(raw.get("ring"), dict) else {}
        out["ring"] = {"along": _num(ring_raw.get("along", RING_ALONG), "ring_along", RING_ALONG)}
    if kind == "glasses":
        out["glasses"] = normalize_glasses(raw.get("glasses"))
        if metal in CORDS or metal == "custom":
            # a metal frame is a metal: a cord or a custom chain colour carried over from another kind (a necklace
            # switched to glasses) is the default metal, the one the dialog shows — never a cord-coloured frame
            out["metal"] = d["metal"]
    return out


def normalize_glasses(raw: Any) -> Dict[str, Any]:
    """The ``glasses`` block (kind ``glasses`` only): ``{shape, size, rim_mm, frame, temple, lens: {tint, opacity,
    mirror, color?}}`` — defaults rectangular / regular / metal / hook, the rim ``GLASSES_RIM_MM`` of the frame, a clear
    lens at ``CLEAR_OPACITY`` (a tinted one at ``SUN_OPACITY``) unless an opacity is stored. Its own block on purpose:
    never the ``band`` / ``chain`` of another kind (A238: a ring took over a belt's width)."""
    raw = raw if isinstance(raw, dict) else {}
    frame = _choice(raw.get("frame"), GLASSES_FRAMES, "metal")
    rim_default = GLASSES_RIM_MM[frame]
    lens_raw = raw.get("lens") if isinstance(raw.get("lens"), dict) else {}
    tint = _choice(lens_raw.get("tint"), LENS_TINTS, "clear")
    opacity_default = CLEAR_OPACITY if tint == "clear" else SUN_OPACITY
    lens: Dict[str, Any] = {"tint": tint,
                            "opacity": _num(lens_raw.get("opacity", opacity_default), "lens_opacity", opacity_default),
                            "mirror": bool(lens_raw.get("mirror", False))}
    if isinstance(lens_raw.get("color"), str) and _HEX.match(lens_raw["color"]):
        lens["color"] = lens_raw["color"].lower()
    return {"shape": _choice(raw.get("shape"), GLASSES_SHAPES, "rectangular"),
            "size": _choice(raw.get("size"), GLASSES_SIZES, "regular"),
            "rim_mm": _num(raw.get("rim_mm", rim_default), "rim_mm", rim_default),
            "frame": frame, "temple": _choice(raw.get("temple"), GLASSES_TEMPLES, "hook"), "lens": lens}


def of_item(item: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The normalized description stored on an outfit piece, None when it has none (or an unknown kind)."""
    piece = (item or {}).get("outfit_piece") if isinstance(item, dict) else None
    raw = piece.get("jewellery") if isinstance(piece, dict) else None
    if not isinstance(raw, dict):
        return None
    try:
        return normalize(raw)
    except ValueError:
        return None


def buildable(item: Optional[Dict[str, Any]]) -> bool:
    """Whether ``item`` describes an accessory this version builds: a stored kind in ``BUILT_KINDS``."""
    spec = of_item(item)
    return bool(spec) and spec["kind"] in BUILT_KINDS


#: Word rules of ``suggest_kind``: (kind, regex over the item's name + prompt words), first match wins.
_WORDS: Tuple[Tuple[str, "re.Pattern[str]"], ...] = (
    ("glasses", re.compile(r"glasses|spectacles|eyewear|brille", re.I)),
    ("choker", re.compile(r"\bchoker\b", re.I)),
    ("necklace", re.compile(r"necklace|pendant|\bchain\b|halskette|kette|anh[äa]nger|collier|amulet", re.I)),
    ("earrings", re.compile(r"earring|ear ring|ohrring|ohrstecker|\bstud", re.I)),
    ("bracelet", re.compile(r"bracelet|bangle|armband|armreif", re.I)),
    ("anklet", re.compile(r"anklet|fu[ßs]kette|fusskettchen", re.I)),
    ("ring", re.compile(r"\bring\b|\bsignet|fingerring", re.I)),
    ("belt", re.compile(r"\bbelt\b|g[üu]rtel|sash", re.I)),
    ("strap", re.compile(r"\bstrap|riemen|harness", re.I)),
)


def suggest_kind(item: Optional[Dict[str, Any]]) -> Optional[str]:
    """The kind the Wardrobe proposes for ``item`` (spec § 5 default derivation), None when nothing fits: the item's
    name and prompt words against ``_WORDS``; a ``neck``-only piece is only ever proposed a neck kind (necklace /
    choker). Never stored by this function."""
    if not isinstance(item, dict):
        return None
    words = " ".join(str(item.get(k) or "") for k in ("name", "prompt_fragment"))
    piece = item.get("outfit_piece") if isinstance(item.get("outfit_piece"), dict) else {}
    slots = {str(s) for s in piece.get("slots") or []}
    for kind, pattern in _WORDS:
        if pattern.search(words):
            if slots == {"neck"} and kind not in ("necklace", "choker"):
                continue
            return kind
    return None


def metal_material(spec: Dict[str, Any]) -> Tuple[str, float, float]:
    """``(base colour hex, roughness, metalness)`` of the chain material of ``spec`` (``METAL_PRESETS``; ``custom``
    = ``color`` as a metal)."""
    metal = spec.get("metal") if isinstance(spec, dict) else None
    if metal == "custom":
        color = spec.get("color") if isinstance(spec.get("color"), str) and _HEX.match(spec["color"]) else "#d4af37"
        return color.lower(), CUSTOM_ROUGHNESS, 1.0
    return METAL_PRESETS.get(str(metal), METAL_PRESETS["gold"])


def frame_material(spec: Dict[str, Any]) -> Tuple[str, float, float]:
    """Glasses: ``(base colour hex, roughness, metalness)`` of the frame — a metal frame takes ``metal`` (as
    ``metal_material``), an acetate frame ``color`` (default ``ACETATE_COLOR``) with the ``ACETATE_ROUGHNESS`` finish."""
    if ((spec or {}).get("glasses") or {}).get("frame") == "acetate":
        color = spec.get("color") if isinstance(spec.get("color"), str) and _HEX.match(spec["color"]) else ACETATE_COLOR
        return color.lower(), ACETATE_ROUGHNESS, 0.0
    return metal_material(spec)


def lens_material(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Glasses: ``{color, opacity, metalness, roughness, mirror}`` of the lenses (``LENS_COLORS``; mirrored:
    ``MIRROR_SURFACE``)."""
    lens = ((spec or {}).get("glasses") or {}).get("lens") or {}
    tint = lens.get("tint") if lens.get("tint") in LENS_TINTS else "clear"
    color = lens.get("color") if tint == "custom" and isinstance(lens.get("color"), str) and _HEX.match(lens["color"]) \
        else LENS_COLORS.get(tint, LENS_COLORS["grey"])
    mirror = bool(lens.get("mirror"))
    metal, rough = MIRROR_SURFACE if mirror else (0.0, 0.05)
    opacity = float(lens.get("opacity", CLEAR_OPACITY if tint == "clear" else SUN_OPACITY))
    return {"color": color.lower(), "opacity": opacity, "metalness": metal, "roughness": rough, "mirror": mirror}


def lens_seen_far(spec: Dict[str, Any]) -> bool:
    """Glasses: whether the lenses stay on the distance tier — a tinted or mirrored lens does, a clear one is left
    off with the temples."""
    lens = ((spec or {}).get("glasses") or {}).get("lens") or {}
    return lens.get("tint", "clear") != "clear" or bool(lens.get("mirror"))


def pendant_on(spec: Optional[Dict[str, Any]]) -> bool:
    """Whether ``spec`` (normalized) asks for a part made from its OWN item image (one ``jewellery_mesh`` job per
    item): only the earrings' drop since part items (D1) — a necklace's pendant and a belt's buckle are linked parts
    (``links``)."""
    return image_part_mm(spec) is not None


def image_part_mm(spec: Optional[Dict[str, Any]]) -> Optional[float]:
    """The size (longest side, mm) of the earrings' drop (``earring.style == "drop"``), None otherwise."""
    if not spec or spec.get("kind") != "earrings":
        return None
    if (spec.get("earring") or {}).get("style") != "drop":
        return None
    pendant = spec.get("pendant") if isinstance(spec.get("pendant"), dict) else PENDANT_DEFAULTS
    return float(pendant["size_mm"])


#: What a part is called in the dialog and the Build plan: the earrings' own drop, and the link roles.
PART_NAMES: Dict[str, str] = {"necklace": "Pendant", "belt": "Buckle", "earrings": "Earring drop", "charm": "Charm"}
ROLE_NAMES: Dict[str, str] = {"pendant": "Pendant", "buckle": "Buckle", "charm": "Charm"}


def part_name(spec: Optional[Dict[str, Any]]) -> str:
    """The word for ``spec``'s item-image part (``PART_NAMES``; "Pendant" by default)."""
    return PART_NAMES.get(str((spec or {}).get("kind") or ""), "Pendant")


def srgb_to_linear(hex_color: str) -> Tuple[float, float, float]:
    """The glTF ``baseColorFactor`` (linear) of an sRGB hex colour."""
    rgb = [int(hex_color[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]
    return tuple(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb)  # type: ignore[return-value]
