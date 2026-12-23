"""How a worn piece's cloth moves in the native client (``native/Core/Figures/ClothMotion.cs``, contract
``docs/schnittstellen-3d.md`` § A3a ``extras.garment.cloth``).

The assembly hands every movable clothing piece one ``cloth`` block — the fabric and the four numbers the client's
solver reads — and the fabric is decided once, here: a template piece's own fabric when it is not the plain
``medium`` (the drape's fabric: ``flowing`` = silk, ``stiff`` = denim-like, ``sheer``, the two leathers), else the
piece's material preset (``piece_material``: leather, denim, knit, cotton, rubber), else ``medium``. Metal is rigid
and gets no block (the piece stays skinned, as before).

A piece that lies on the skin by its make stays skinned too: a shell (``garment_set.SHELL``) and the template kinds
of ``SKIN_TIGHT_KINDS`` — the cloth would only be re-solved onto the place it already is.

The numbers (``FABRICS``), per fabric:

- ``bend`` — the share of a bend across an edge the cloth takes back per substep (0..1): silk folds under its own
  weight, leather keeps its shape;
- ``friction`` — Coulomb friction against the body and the pieces under it;
- ``drag`` — the air's damping (1/s): silk and chiffon float, leather swings through;
- ``settle`` — the pull back to the draped place (1/s²), which keeps hours of walking from wandering the piece off;
- ``reach`` — how far (m) a particle may move from its draped place: real cloth hangs from the shoulders and hardly
  stretches, so it swings and slips within this and never balloons off the body. It is the one number a world
  tunes: the world setting ``cloth_motion.reach_cm_<fabric>`` (Game-Admin → Setup, cm, read live, ``reach_m``).

The reach is the room at the piece's OPENING (its neckline). Away from it the piece's fit decides (owner 2026-12-23: a
tight blouse has no room to move, only its neckline does): ``body_reach`` = reach x the template's ``fit`` (trunk and
legs, 0 tight .. 1 loose), ``sleeve_reach`` = reach x ``sleeve_fit`` (arms) — a field the kind does not have counts as
loose (1), and a piece without a template has the full reach everywhere. A kind with a neckline (``KIND_FIELDS``) gets
``opening_band`` = the world setting ``cloth_motion.opening_band_cm``: over that much cloth from the neckline's edge
the room falls from the reach to the fit's; the clients find the neckline as the highest border ring
(``ClothMotion.Rooms``).

``seam`` is the template's ``edge_seam`` (0..1, ``MOTION_ONLY``; 0 for a kind without it or a piece without a
template): how stiff the cloth is within 1.5 cm of every border, as if a seam ran along it (``ClothMotion.Seams``).

Measured 2026-12-23 on a real drape (a deep-necked blouse, 3433 particles) with the walk clip, a 180° turn and a
65° bend forward, 60 fps: the neckline swayed 17 / 17 / 16 / 14 / 10 mm while walking (silk / medium / knit /
stiff / leather), three seconds after the bend the median gap to a piece that never moved was 13 / 15 / 17 / 13 /
6 mm, and kinks sharper than 60° stayed at 2–5 % of the edges. Without a reach the silk blouse's front stood up to
57 mm (p95) off its drape while walking; a reach of 3.5 cm held it at 32 mm, 2 cm at 17 mm (2026-12-23). A friction of 0.6 kept leather ridden up for good
(30 mm, 74 mm at p90) — so no fabric is above 0.5. ``sheer`` and ``rubber`` sit between their neighbours unmeasured.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional

#: Raised when a number or the choice rule changes: the assembly state carries it (``garment_assembly._state``),
#: so every figure is assembled once more on the CPU.
VERSION = 4

#: The world settings of the reach (``config_schema`` section ``cloth_motion``) and their clamp in cm.
REACH_SECTION = "cloth_motion"
REACH_LIMITS_CM = (0.2, 15.0)
BAND_KEY = "opening_band_cm"
BAND_LIMITS_CM = (0.0, 20.0)

FABRICS: Dict[str, Dict[str, float]] = {
    "silk": {"bend": 0.15, "friction": 0.2, "drag": 1.2, "settle": 25.0},
    "sheer": {"bend": 0.12, "friction": 0.2, "drag": 1.5, "settle": 20.0},
    "medium": {"bend": 0.3, "friction": 0.35, "drag": 0.8, "settle": 40.0},
    "knit": {"bend": 0.25, "friction": 0.4, "drag": 0.8, "settle": 60.0},
    "stiff": {"bend": 0.6, "friction": 0.35, "drag": 0.4, "settle": 80.0},
    "leather": {"bend": 0.9, "friction": 0.3, "drag": 0.3, "settle": 150.0},
    "rubber": {"bend": 0.7, "friction": 0.5, "drag": 0.3, "settle": 200.0},
}

#: The template fabric (``garment_template.FABRICS``) -> its cloth.
_TEMPLATE: Dict[str, str] = {
    "flowing": "silk", "sheer": "sheer", "stiff": "stiff", "medium": "medium",
    "leather_glossy": "leather", "leather_rough": "leather",
}

#: The material preset (``piece_material.PRESETS``) -> its cloth; ``metal`` is rigid (None).
_PRESET: Dict[str, Optional[str]] = {
    "leather": "leather", "denim": "stiff", "knit": "knit", "cotton": "medium", "rubber": "rubber", "metal": None,
}

#: Template kinds that lie on the skin by their make.
SKIN_TIGHT_KINDS = frozenset({"briefs", "bra", "tights", "gloves"})


def fabric_of(template_params: Optional[Dict[str, Any]], preset: Optional[str]) -> Optional[str]:
    """The cloth of a piece: its template fabric when that is not ``medium``, else its material ``preset``, else
    ``medium``; None for a rigid piece (metal)."""
    fabric = str((template_params or {}).get("fabric") or "")
    if fabric in _TEMPLATE and fabric != "medium":
        return _TEMPLATE[fabric]
    if preset in _PRESET:
        return _PRESET[preset]
    return "medium"


def cloth_of(template_params: Optional[Dict[str, Any]], preset: Optional[str], *,
             mesh_mode: str = "") -> Optional[Dict[str, Any]]:
    """The ``extras.garment.cloth`` block of a clothing piece (``{fabric, bend, friction, drag, settle, reach,
    body_reach, sleeve_reach, opening_band, seam}``), None
    for one that stays skinned: rigid, a shell, or a skin-tight template kind."""
    from app.core.garment_set import SHELL
    if mesh_mode == SHELL or str((template_params or {}).get("kind") or "") in SKIN_TIGHT_KINDS:
        return None
    fabric = fabric_of(template_params, preset)
    if fabric is None:
        return None
    reach = reach_m(fabric)
    kind = str((template_params or {}).get("kind") or "")
    from app.core import garment_template
    band = opening_band_m() if "neckline" in garment_template.KIND_FIELDS.get(kind, ()) else 0.0
    return {"fabric": fabric, **FABRICS[fabric], "reach": reach,
            "body_reach": round(reach * _fit(template_params, "fit"), 5),
            "sleeve_reach": round(reach * _fit(template_params, "sleeve_fit"), 5),
            "opening_band": band,
            "seam": _field(template_params, "edge_seam", absent=0.0)}


def _setting_m(key: str, limits) -> float:
    """A world setting of ``cloth_motion`` in cm, read live, as metres: the schema default when unset or not a
    number, clamped to ``limits``."""
    from app.core import config
    from app.core.config_schema import field_default
    default = float(field_default(REACH_SECTION, key))
    try:
        cm = float(config.get(f"{REACH_SECTION}.{key}", default))
    except (TypeError, ValueError):
        cm = default
    if not math.isfinite(cm):
        cm = default
    return round(min(max(cm, limits[0]), limits[1]) / 100.0, 5)


def reach_m(fabric: str) -> float:
    """The world's reach of ``fabric`` in metres (``cloth_motion.reach_cm_<fabric>``, read live)."""
    return _setting_m(f"reach_cm_{fabric}", REACH_LIMITS_CM)


def opening_band_m() -> float:
    """The world's opening band in metres (``cloth_motion.opening_band_cm``, read live)."""
    return _setting_m(BAND_KEY, BAND_LIMITS_CM)


def _fit(template_params: Optional[Dict[str, Any]], field: str) -> float:
    """The template's ``fit`` / ``sleeve_fit`` (0 tight .. 1 loose), loose (1) when the kind does not have it."""
    return _field(template_params, field, absent=1.0)


def _field(template_params: Optional[Dict[str, Any]], field: str, *, absent: float) -> float:
    """A number field of the template, clamped to its range: its value, else the field's default when the kind has
    the field, else ``absent`` (no template, or a kind without it)."""
    from app.core import garment_template
    params = template_params or {}
    kind = str(params.get("kind") or "")
    if field not in garment_template.KIND_FIELDS.get(kind, ()):
        return absent
    _, (lo, hi), default = garment_template.PARAM_SPEC[field]
    try:
        value = float(params.get(field, default))
    except (TypeError, ValueError):
        value = float(default)
    if not math.isfinite(value):
        value = float(default)
    return min(max(value, lo), hi)


def state_key(cloth: Optional[Dict[str, Any]]) -> str:
    """The assembly identity of a piece's cloth: ``<fabric>.r<reach>.b<body>.s<sleeve>.o<band>.e<seam %>.v<VERSION>``
    (mm; a new reach, fit, band or seam re-assembles), ``rigid.v<VERSION>`` without one."""
    if not cloth:
        return f"rigid.v{VERSION}"
    mm = lambda key: f"{cloth[key] * 1000:g}"  # noqa: E731
    return (f"{cloth['fabric']}.r{mm('reach')}.b{mm('body_reach')}.s{mm('sleeve_reach')}.o{mm('opening_band')}"
            f".e{cloth['seam'] * 100:g}.v{VERSION}")
