"""A205: the piece-only views a TEMPLATE piece bakes its texture from.

User decision 2026-11-18: "The sheer fabric definitely needs different images for the texture. It is useless when
the legs are on the texture." Before, a template piece baked from its ITEM picture (``garment_template.
texture_sources``); a picture of a sheer skirt worn shows the legs through it, and the bake painted them onto the
cloth. Now a template piece can have two piece-only views of its own — ``front`` and ``back``, the piece alone, cut
out, no body:

* rendered from the item picture (occasion ``garment_view``, use case ``garment_edit``) with the ghost text of the
  piece's class (``garment_clothing.ghost_prompt``, A183) — plus, for the back, the turn-around line, and for a
  SHEER piece (``fabric == "sheer"``) the fabric-only line ``SHEER_LINE``;
* at most ``JOBS_PER_VIEW`` (= ``garment_images.GHOST_RUN_JOBS``, A190) image jobs per view and click; when every
  attempt is refused the view offers "Use this" on an attempt, Upload and Regenerate (A183's shape);
* cut out on the CPU (``garment_template.prepare_view`` → ``garment_matte.cut``, A230: backdrop key + BiRefNet
  consensus, rim un-mixed and filled from inside; an upload's own alpha bounds the piece) and cropped square around the piece;
* a SHEER piece's view is refused when skin-coloured pixels lie inside the piece mask (``skin_check``: the
  YCrCb box ``garment_template.skin_mask``, narrowed to the character's own skin tone from the base front view when
  there is one) — the refusal counts as one of the view's attempts.

Which views the bake reads (``garment_template.texture_sources``): these views when one exists, else the clothing
chain's cut-outs (Ruling A141), else the item picture — except for a SHEER piece, which has no item-picture
fallback: it is due (``missing_views`` hub jobs) until both views exist. The bake key already folds the sha256 of
both source images in (``key_for``), so a new, used or uploaded view re-drapes the piece at the next Build (CPU).

One picture per ITEM (2026-12-25): the view shows the piece alone and is made from the item picture, so it is the same for
every wearer. A rendered view that passed the check is, when a character uses it, also stored under ``piece_views/{item}/{view}_{key}.png``
(``key`` = the item picture, the prompt and the negative; one per view). A character without the view takes that one, 0
jobs (``shared_view``, ``generate``): the check's verdict belongs to the picture and travels with it. Regenerate renders,
and Remove throws the stored one away with the character's. A refused view the user took and an upload stay with their
character.

Files: ``templates/views/{item}_{view}.png`` (+ ``.json``: ``accepted``, ``source`` render / upload,
``check``, ``accepted_by_user``) and the attempts ``{item}_{view}.try{n}.png`` (+ ``.json`` the check record)."""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.log import get_logger

from app.core.variant_gate import needs_active

logger = get_logger("garment_template_views")

VIEWS = ("front", "back")
#: A190's cap: the image jobs one piece-only view may spend per click (Generate / Regenerate).
JOBS_PER_VIEW = 2
#: A SHEER piece's piece-only view: the fabric alone, so the bake never paints a body onto it.
SHEER_LINE = ("Show the fabric alone, flat-lit, with nothing behind it but the backdrop and nothing "
              "showing through it: no legs, no body, no skin — a picture of the fabric only.")
#: A230: every piece-only view asks for a green screen — since A235 the line lives with the ghost texts
#: (``garment_clothing.GREEN_LINE``) and ends every piece-only prompt, here after the sheer line.
from app.core.garment_clothing import GREEN_LINE  # noqa: E402
#: The back view of a template piece is made from the item picture (a front): turned around.
BACK_LINE = "Turn the garment around and show its back, seen from behind."
#: The extra negative of a sheer piece.
SHEER_NEGATIVE = ("legs", "skin", "body", "person", "mannequin")
#: Skin inside the piece mask above this share refuses a sheer view (``garment_gates.SKIN_LEFT_MAX`` = 0.005 is the
#: ghost's limit for skin OUTSIDE the piece; inside a sheer piece a few warm folds pass, a leg does not).
SKIN_MAX = 0.01
#: Pixels of the piece's rim left out of the skin count (anti-aliased into the background).
RIM_PX = 2
#: A pixel within this mean |ΔRGB| of the character's skin tone counts (the tone narrows the YCrCb box).
SKIN_TONE_DRGB = 45.0
#: Square side of the cut-out relative to the piece's larger side (``garment_images.CUTOUT_PAD``).
PAD = 1.15

#: Missing views of a sheer piece: the Figure row's / dialog's reason.
SHEER_NEEDS_VIEWS = "Sheer fabric needs its piece-only views first — 1 hub job per view, in the piece dialog"

_running: Dict[Tuple[str, str, str], str] = {}
_lock = threading.Lock()


class ViewRefused(RuntimeError):
    def __init__(self, view: str, records: List[Dict[str, Any]]):
        self.view, self.records = view, records
        super().__init__(f"{view} refused — " + "; ".join(
            r for rec in records for r in rec.get("reasons") or []))


# --- paths ---------------------------------------------------------------------------

def views_dir(character_name: str) -> Path:
    from app.core.garment_template import templates_dir
    return templates_dir(character_name) / "views"


def view_path(character_name: str, item_id: str, view: str) -> Path:
    if view not in VIEWS:
        raise ValueError(f"view must be one of {', '.join(VIEWS)}")
    return views_dir(character_name) / f"{item_id}_{view}.png"


def attempt_path(character_name: str, item_id: str, view: str, n: int) -> Path:
    return views_dir(character_name) / f"{item_id}_{view}.try{int(n)}.png"


def _read(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, record: Dict[str, Any]) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(record, indent=1), encoding="utf-8")
    tmp.replace(path)


def accepted(character_name: str, item_id: str, view: str) -> Optional[Path]:
    """The accepted view file, else None."""
    path = view_path(character_name, item_id, view)
    return path if path.is_file() and _read(path.with_suffix(".json")).get("accepted") is True else None


def is_sheer(item: Optional[Dict[str, Any]]) -> bool:
    from app.core.garment_template import params_of
    params = params_of(item)
    return bool(params) and params.get("fabric") == "sheer"


def projection_optional(item: Optional[Dict[str, Any]]) -> bool:
    """Whether the piece's texture comes from the cut (param ``texture`` "cut"): its piece-only views then only feed
    the projection fallback — never due, and a sheer piece is not blocked without them (user finding 2026-11-20)."""
    from app.core.garment_template import params_of
    params = params_of(item)
    return bool(params) and params.get("texture") == "cut"


def missing_views(character_name: str, item_id: str) -> List[str]:
    return [v for v in VIEWS if accepted(character_name, item_id, v) is None]


# --- prompt --------------------------------------------------------------------------

#: Bug round 2026-11-20: the template's own parameters, said in the view prompt — the bake projects the view onto the
#: template's shape, so a strap, a chain or a finger the picture invents lands on cloth that is not there (Glut's
#: strapless bra was pictured with straps and chains: coverage 0.43; her fingerless gloves with full fingers).
#: ``{field: {value: line}}``, read per kind (``template_lines``); the lines describe what IS there.
TEMPLATE_LINES: Dict[str, Dict[str, str]] = {
    # round 2026-11-25: a top with cups (no line for "none": no prompt of a piece without cups changes)
    "cups": {"bra": "The top has two shaped cups over the chest, a centre piece between them and a band of the same "
                    "material below them."},
    "fingers": {"fingerless": "The gloves are fingerless: they end at the knuckles and the fingers come out bare.",
                "none": "The gloves have no hand part: they end at the wrist and the whole hand is bare."},
    "straps": {"none": "The piece is strapless: nothing runs over the shoulders, and nothing hangs from it."},
    "shoulders": {"strapless": "The piece is strapless: nothing runs over the shoulders."},
    "sleeves": {"none": "The piece is sleeveless."},
    "slit": {"none": "The hem runs all the way round without a slit.",
             "left": "Its only slit is at the wearer's left side seam.",
             "right": "Its only slit is at the wearer's right side seam.",
             "front": "Its only slit is at the centre front.",
             "back": "Its only slit is at the centre back."},
    "feet": {"footless": "The legs end at the ankles; the feet are bare.",
             "stirrup": "The legs end in a strap under the arch; the heel and the toes are bare."},
}
#: A strapless top's top edge follows its template neckline (``garment_template.STRAPLESS_NECKLINES``; the drape's
#: ``top_drop`` dips a sweetheart edge at the centre front) — said after the strapless line.
STRAPLESS_EDGE_LINES: Dict[str, str] = {
    "straight": "Its top edge runs straight round the chest.",
    "sweetheart": "Its top edge dips at the centre front in a sweetheart curve.",
}
#: Gloves are pictured upright as a pair: the bake's pose search raises the arms to match (``garment_template_build.
#: GLOVE_ARM_DEG``) — a pair lying flat or hanging down would be painted upside down.
GLOVES_LINE = "Show the pair side by side and upright, the fingers pointing up and the cuffs at the bottom."
#: A cape is built and draped hanging over arms held down (``garment_template.cape_spec``, design pose ``arms_down``):
#: pictured the same way, open at the centre front from the neck clasp, so the bake finds its outline.
CAPE_LINE = ("Show the cape hanging as worn over arms held down at the sides, open at the centre front below a clasp "
             "at the neck, with no sleeves.")


def template_lines(params: Optional[Dict[str, Any]]) -> List[str]:
    """The ``TEMPLATE_LINES`` of the piece's active fields (``garment_template.fields_of``: its kind's, a top with cups'
    own list), in field order; the gloves' orientation line first; a strapless top's edge line
    (``STRAPLESS_EDGE_LINES``) after its strapless line; a cape's ``CAPE_LINE`` first. [] without template
    parameters."""
    if not params:
        return []
    from app.core.garment_template import fields_of
    kind = params.get("kind") or ""
    lines = [GLOVES_LINE] if kind == "gloves" else [CAPE_LINE] if kind == "cape" else []
    for field in fields_of(params):
        line = TEMPLATE_LINES.get(field, {}).get(str(params.get(field)))
        if line and line not in lines:
            lines.append(line)
        if field == "shoulders" and params.get(field) == "strapless":
            edge = STRAPLESS_EDGE_LINES.get(str(params.get("neckline")))
            if edge:
                lines.append(edge)
    return lines


def prompt_for(item: Dict[str, Any], view: str) -> Tuple[str, str]:
    """``(prompt, negative)`` of one piece-only view: the ghost text of the piece's class (A183 —
    ``ghost_prompt`` of the ``outfit_piece``, the back's side line included), the turn-around line on the back, the
    template's own parameters (``template_lines``, bug round 2026-11-20), the fabric-only line for a sheer piece,
    the green-screen line last (A230)."""
    from app.core.garment_clothing import GHOST_NEGATIVE, ghost_prompt
    from app.core.garment_template import params_of
    parts = [ghost_prompt((item or {}).get("outfit_piece") or {}, view, green=False)]
    if view == "back":
        parts.append(BACK_LINE)
    parts += template_lines(params_of(item))
    negative = list(GHOST_NEGATIVE)
    if is_sheer(item):
        parts.append(SHEER_LINE)
        negative += [n for n in SHEER_NEGATIVE if n not in negative]
    parts.append(GREEN_LINE)
    return " ".join(parts), ", ".join(negative)


# --- the item's own copy ------------------------------------------------------------------

#: Storage folder of the views per item (``world_partition``: derived, rendered again when it is lost).
STORE = "piece_views"


def _key(item: Dict[str, Any], view: str) -> str:
    """What a render of ``view`` is made from: the item picture, the prompt and the negative; "" without a picture."""
    from app.core.garment_cut_texture import item_sha
    sha = item_sha(str(item.get("id") or "")) if item.get("id") else None
    if not sha:
        return ""
    return hashlib.sha256("\0".join((sha, *prompt_for(item, view))).encode("utf-8")).hexdigest()[:16]


def _store_path(item_id: str, view: str, key: str) -> Path:
    from app.core.paths import get_storage_dir
    from app.models.inventory import require_item_id
    return get_storage_dir() / STORE / require_item_id(item_id) / f"{view}_{key}.png"


def shared_view(item: Optional[Dict[str, Any]], view: str) -> Optional[Path]:
    """The item's stored render of ``view`` as it would be rendered now, else None. Read-only."""
    key = _key(item or {}, view)
    path = _store_path(str(item["id"]), view, key) if key and item else None
    return path if path is not None and path.is_file() and _read(path.with_suffix(".json")) else None


def takes_shared(character_name: str, item_id: str, view: str) -> bool:
    """Whether Generate takes the item's stored render for this character (it has no view of its own)."""
    from app.models.inventory import get_item
    return accepted(character_name, item_id, view) is None and shared_view(get_item(item_id), view) is not None


def _store(item_id: str, view: str, cut: Path, record: Dict[str, Any], key: str) -> None:
    """Keep the render ``cut`` for the other wearers of the item; the views of another picture or text go."""
    path = _store_path(item_id, view, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{threading.get_ident()}.tmp")
    shutil.copyfile(cut, tmp)
    _write(path.with_suffix(".json"), record)
    tmp.replace(path)
    for other in path.parent.glob(f"{view}_*"):
        if other.stem != path.stem:
            other.unlink(missing_ok=True)


# --- CPU: cut-out and the skin check ------------------------------------------------------

def cut_out(src: Path, dst: Path) -> Dict[str, Any]:
    """The piece cut free (``garment_template.prepare_view`` without the skin cut — the check must SEE the skin) and
    cropped to a square of ``PAD`` × its larger side around the alpha box. ``{alpha, share, bbox, side}``;
    ValueError when nothing is left."""
    import numpy as np
    from PIL import Image
    from app.core.garment_template import prepare_view
    info = prepare_view(str(src), dst, garment_only=False)
    with Image.open(dst) as im:
        rgba = im.convert("RGBA")
    box = Image.fromarray((np.asarray(rgba)[..., 3] >= 128).astype(np.uint8) * 255).getbbox()
    if box is None:
        raise ValueError("No piece found in the image")
    x0, y0, x1, y1 = box
    side = int(PAD * max(x1 - x0, y1 - y0))
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    # A230: the padding past the picture's edge repeats the edge colours (the cut filled every transparent pixel with
    # the piece's nearest colour) — never black next to the piece
    arr = np.asarray(rgba)
    x0p, y0p = cx - side // 2, cy - side // 2
    pad = max(0, -x0p, -y0p, x0p + side - arr.shape[1], y0p + side - arr.shape[0])
    rgb = np.pad(arr[..., :3], ((pad, pad), (pad, pad), (0, 0)), mode="edge")
    al = np.pad(arr[..., 3], pad)
    sl = (slice(y0p + pad, y0p + pad + side), slice(x0p + pad, x0p + pad + side))
    out = Image.fromarray(np.dstack([rgb[sl], al[sl]]).astype(np.uint8), "RGBA")
    out.save(dst, format="PNG")
    return {**info, "bbox": [x0, y0, x1, y1], "side": side}


def skin_tone(character_name: str) -> Optional[List[float]]:
    """The character's skin: the median RGB of the base front view's thigh rows (``garment_gates.skin_colour``),
    with the figure found by the border-background rule (no matte) — None without a base front view."""
    try:
        import numpy as np
        from PIL import Image
        from app.core import base_body, garment_gates
        from app.core.model_refs import find_ref_image
        from app.models.character import get_character_profile
        profile = get_character_profile(character_name) or {}
        path = find_ref_image(character_name, base_body._kind("front"),
                              base_body.base_signature(character_name, profile=profile))
        if path is None:
            return None
        with Image.open(path) as im:
            rgb = np.asarray(im.convert("RGB")).astype(np.int32)
        border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
        mask = np.abs(rgb - np.median(border, axis=0)).max(axis=2) > 24
        tone = garment_gates.skin_colour(rgb, mask)
        return None if tone is None else [round(float(v), 1) for v in tone]
    except Exception as e:  # noqa: BLE001 — the YCrCb box alone then
        logger.info("Template views %s: no skin tone (%s) — the skin box alone", character_name, e)
        return None


def skin_check(path: Path, *, tone: Optional[List[float]] = None) -> Dict[str, Any]:
    """The sheer check of one cut-out: the share of the piece mask (eroded by ``RIM_PX``) that is skin-coloured —
    ``garment_template.skin_mask`` (YCrCb) and, with the character's ``tone``, within ``SKIN_TONE_DRGB`` of it.
    ``{ok, skin, limit, pixels, reasons}``; refused above ``SKIN_MAX``."""
    import numpy as np
    from PIL import Image
    from scipy import ndimage
    from app.core.garment_template import skin_mask
    with Image.open(path) as im:
        px = np.asarray(im.convert("RGBA"))
    piece = ndimage.binary_erosion(px[..., 3] >= 128, iterations=RIM_PX)
    skin = skin_mask(px[..., :3]) & piece
    if tone is not None:
        skin &= np.abs(px[..., :3].astype(np.float32) - np.asarray(tone, dtype=np.float32)).mean(2) <= SKIN_TONE_DRGB
    share = float(skin.sum() / max(1, piece.sum()))
    ok = share <= SKIN_MAX
    return {"ok": ok, "skin": round(share, 4), "limit": SKIN_MAX, "pixels": int(skin.sum()), "tone": tone,
            "reasons": [] if ok else [f"skin inside the piece: {share:.4f} > {SKIN_MAX} — legs or body show "
                                      f"through the fabric"]}


#: Outline gate (2026-12-14): Ragna's dress back came back as a front crop tilted 35 degrees, Vallerie's skirt back as a
#: close-up of a folded hem; both passed (a non-sheer view was checked for a piece only) and their cut textures were
#: made from them. Over the 46 stored attempts of the live world the outline IoU of a real view against its item
#: picture (mirrored or not) was >= 0.563 (Lirien's bustier back: no cups), the two broken ones 0.434 / 0.500; the
#: principal-axis tilt of a real view against an elongated item picture <= 10.2 degrees, Ragna's 34.7.
OUTLINE_IOU_MIN = 0.5
#: Largest principal-axis tilt (degrees) against the item picture, judged only when the item picture is elongated.
OUTLINE_TILT_MAX_DEG = 20.0
#: Elongation (``_axis`` ecc, 0 = round, 1 = a line) from which the item picture's axis is judged.
OUTLINE_TILT_ECC_MIN = 0.3
#: Side of the square both outlines are compared on.
OUTLINE_SIDE = 96


def _outline(mask):
    """``mask`` (bool H×W) cropped to its box and scaled into an ``OUTLINE_SIDE`` square, aspect kept, centred."""
    import numpy as np
    from PIL import Image
    ys, xs = np.nonzero(mask)
    crop = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = crop.shape
    k = OUTLINE_SIDE / max(h, w)
    size = (max(1, round(w * k)), max(1, round(h * k)))
    small = np.asarray(Image.fromarray(crop.astype(np.uint8) * 255).resize(size, Image.BILINEAR)) >= 128
    out = np.zeros((OUTLINE_SIDE, OUTLINE_SIDE), bool)
    oy, ox = (OUTLINE_SIDE - small.shape[0]) // 2, (OUTLINE_SIDE - small.shape[1]) // 2
    out[oy:oy + small.shape[0], ox:ox + small.shape[1]] = small
    return out


def _axis(mask):
    """``(angle in degrees, ecc)`` of ``mask``'s principal axis from its second moments (image x right, y down)."""
    import numpy as np
    ys, xs = np.nonzero(mask)
    x, y = xs - xs.mean(), ys - ys.mean()
    cxx, cyy, cxy = float((x * x).mean()), float((y * y).mean()), float((x * y).mean())
    angle = 0.5 * float(np.degrees(np.arctan2(2.0 * cxy, cxx - cyy)))
    ecc = float(np.sqrt(max(0.0, (cxx - cyy) ** 2 + 4.0 * cxy ** 2)) / max(1e-12, cxx + cyy))
    return angle, ecc


def outline_check(view_mask, item_mask) -> Dict[str, Any]:
    """The view's outline against the item picture's (both bool masks): ``{ok, reasons, iou, tilt_deg, item_ecc}``.
    IoU of the two outlines (``_outline``; the better of the item mirrored or not — a back is the front mirrored)
    below ``OUTLINE_IOU_MIN``, or a principal-axis tilt above ``OUTLINE_TILT_MAX_DEG`` while the item picture's
    elongation reaches ``OUTLINE_TILT_ECC_MIN``, refuses the view."""
    import numpy as np
    a, b = _outline(np.asarray(view_mask, bool)), _outline(np.asarray(item_mask, bool))

    def iou(p, q):
        return float((p & q).sum()) / max(1, int((p | q).sum()))

    value = max(iou(a, b), iou(a, b[:, ::-1]))
    va, _ve = _axis(view_mask)
    ia, ie = _axis(item_mask)
    # Mirrored axes count too (a back is the front mirrored): the smaller of the two differences, folded to [0, 90].
    tilt = min(abs((va - ia + 90.0) % 180.0 - 90.0), abs((va + ia + 90.0) % 180.0 - 90.0))
    reasons = []
    if value < OUTLINE_IOU_MIN:
        reasons.append(f"outline {value:.2f} < {OUTLINE_IOU_MIN} against the item picture (another shape or a crop)")
    if ie >= OUTLINE_TILT_ECC_MIN and tilt > OUTLINE_TILT_MAX_DEG:
        reasons.append(f"tilted {tilt:.0f} degrees against the item picture (limit {OUTLINE_TILT_MAX_DEG:.0f})")
    return {"ok": not reasons, "reasons": reasons, "iou": round(value, 4), "tilt_deg": round(tilt, 1),
            "item_ecc": round(ie, 3)}


def _item_mask(item: Dict[str, Any]):
    """The item picture's cut-out (alpha >= 128), None without a picture or without a cut-out (alpha nearly full)."""
    import numpy as np
    from PIL import Image
    from app.models.inventory import get_item_image_path
    picture = get_item_image_path(str(item.get("id") or "")) if item.get("id") else None
    if not picture:
        return None
    try:
        with Image.open(picture) as im:
            mask = np.asarray(im.convert("RGBA"))[..., 3] >= 128
    except OSError:
        return None
    return mask if mask.any() and mask.mean() < 0.98 else None


def check_file(character_name: str, item: Dict[str, Any], src: Path, dst: Path) -> Dict[str, Any]:
    """Cut ``src`` out into ``dst`` and judge it: every piece needs a piece whose outline matches the item picture
    (``outline_check``, skipped without a cut-out item picture); a sheer piece runs ``skin_check`` as well."""
    import numpy as np
    from PIL import Image
    try:
        info = cut_out(src, dst)
    except ValueError as e:
        return {"ok": False, "reasons": [str(e)]}
    item_mask = _item_mask(item)
    outline = None
    if item_mask is not None:
        with Image.open(dst) as im:
            outline = outline_check(np.asarray(im.convert("RGBA"))[..., 3] >= 128, item_mask)
    extra = {"outline": outline} if outline is not None else {}
    if not is_sheer(item):
        reasons = list((outline or {}).get("reasons") or [])
        return {"ok": not reasons, "reasons": reasons, "cutout": info, **extra}
    skin = skin_check(dst, tone=skin_tone(character_name))
    reasons = list(skin.get("reasons") or []) + list((outline or {}).get("reasons") or [])
    return {**skin, "ok": bool(skin.get("ok")) and not (outline or {}).get("reasons"), "reasons": reasons,
            "cutout": info, **extra}


# --- render ----------------------------------------------------------------------------

def _render(character_name: str, item_id: str, view: str, *, prompt: str, negative: str, source: Path,
            target: Path, attempt: int) -> Optional[Path]:
    """ONE image job: the item picture edited into the piece-only view (occasion ``garment_view``; the chain entry
    of the caller's ``gate_attempts`` attempt). Stubbed in the smokes. The rendered file cut back to the picture's
    frame at ``target`` — at the render's resolution (``crop_back(native=True)``) — or None when the render failed."""
    from app.core import expression_regen
    from app.core import garment_images as gi
    from app.core.model_refs import get_model_refs_dir
    with gi.square_reference(source, get_model_refs_dir(character_name)) as (reference, side, offset, size):
        path = expression_regen.render_character_image(
            character_name, output_stem=target.with_suffix(""), equipped_pieces={}, equipped_items=[],
            pose_prompt="", expression_prompt="", bare_prompt=prompt, extra_negative=negative,
            image_use_case="garment_edit", occasion="garment_view", override_width=side, override_height=side,
            apply_state_modifiers=False, back_view=view == "back", reference_image=reference,
            sidecar_extra={"template_view": {"item_id": item_id, "view": view, "attempt": attempt}},
            character_loras=False, postprocess=False, raise_load=True)
        if path is None:
            return None
        # bug round 2026-11-20: at the render's own resolution — the bake's source pixels (P-H3 answers 2048²;
        # cut back to the 512 px item frame a view was 121-447 px wide on a 1024 atlas)
        return gi.crop_back(Path(path), target, side, offset, size, native=True)


def _keep_drape(character_name: str, item_id: str) -> None:
    """Before a view changes: the current drape record learns its texture part (``garment_template.stamp_texture_sha``)
    so a cut-textured piece keeps that drape after the change instead of dropping off the figure."""
    from app.core import garment_template as gt
    gt.stamp_texture_sha(character_name, item_id)


def _publish(character_name: str, item_id: str, view: str, cut: Path, record: Dict[str, Any]) -> Path:
    from app.core.timeutils import utc_now_iso
    _keep_drape(character_name, item_id)
    final = view_path(character_name, item_id, view)
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = final.with_name(f".{final.name}.pub")
    shutil.copyfile(cut, tmp)
    _write(final.with_suffix(".json"), {**record, "accepted": True, "created_at": utc_now_iso()})
    tmp.replace(final)
    return final


def _publish_render(character_name: str, item_id: str, view: str, cut: Path, record: Dict[str, Any]) -> Path:
    """``_publish`` of a rendered attempt; one that passed the check is kept for the item's other wearers too (its
    ``key``; an attempt from before 2026-12-25 names none)."""
    final = _publish(character_name, item_id, view, cut, record)
    checked = record.get("check") or {}
    key = str(checked.get("key") or "")
    if key and checked.get("ok") is True:
        try:
            _store(item_id, view, cut, record, key)
        except OSError as e:  # the character has its view; the next wearer renders its own
            logger.warning("Template view %s %s: not kept for other wearers: %s", item_id, view, e)
    return final


def _cut_of(attempt: Path) -> Path:
    return attempt.with_name(attempt.stem + ".cut.png")


def generate(character_name: str, item_id: str, view: str) -> Path:
    """The item's stored render when the character has no view yet (``shared_view``, 0 jobs). Else up to
    ``JOBS_PER_VIEW`` image jobs for ``view``: each attempt cut out and checked; the first that passes is
    the view. ``ViewRefused`` when every attempt is refused (they stay offered). Attempt slots are reused oldest
    first."""
    from app.core import base_body
    from app.imagegen import routing as _image_routing
    from app.models.inventory import get_item, get_item_image_path
    item = get_item(item_id) or {}
    picture = get_item_image_path(item_id)
    if not picture:
        raise base_body.MissingInput("The item has no picture to make the piece-only view from")
    views_dir(character_name).mkdir(parents=True, exist_ok=True)
    shared = shared_view(item, view) if accepted(character_name, item_id, view) is None else None
    if shared is not None:
        return _publish(character_name, item_id, view, shared, {**_read(shared.with_suffix(".json")), "shared": True})
    prompt, negative = prompt_for(item, view)
    key = _key(item, view)
    records: List[Dict[str, Any]] = []
    for attempt in _image_routing.gate_attempts(JOBS_PER_VIEW):
        target = attempt_path(character_name, item_id, view, attempt)
        rendered = _render(character_name, item_id, view, prompt=prompt, negative=negative, source=Path(picture),
                           target=target, attempt=attempt)
        if rendered is None:
            record: Dict[str, Any] = {"ok": False, "reasons": ["render failed"]}
        else:
            record = check_file(character_name, item, target, _cut_of(target))
        record.update({"attempt": attempt, "prompt": prompt, "item_picture": Path(picture).name, "key": key})
        _write(target.with_suffix(".json"), record)
        records.append(record)
        if record["ok"]:
            return _publish_render(character_name, item_id, view, _cut_of(target),
                                   {"source": "render", "attempt": attempt, "check": record})
    raise ViewRefused(view, records)


def use_attempt(character_name: str, item_id: str, view: str, attempt: int) -> Path:
    """"Use this": a stored attempt (passed or refused — a refusal is accepted by the user and recorded)."""
    target = attempt_path(character_name, item_id, view, attempt)
    cut = _cut_of(target)
    if not cut.is_file():
        raise ValueError(f"No attempt {attempt} of the {view} view")
    record = _read(target.with_suffix(".json"))
    return _publish_render(character_name, item_id, view, cut,
                           {"source": "render", "attempt": int(attempt), "check": record,
                            "accepted_by_user": not record.get("ok", False)})


def upload(character_name: str, item_id: str, view: str, data: bytes) -> Dict[str, Any]:
    """An uploaded image becomes the view: cut out and checked like a render; a refused upload is accepted by the
    user with its reasons recorded (A183's rule). Spends no job."""
    from PIL import Image
    from app.models.inventory import get_item
    view_path(character_name, item_id, view)  # validates the view
    item = get_item(item_id) or {}
    folder = views_dir(character_name)
    folder.mkdir(parents=True, exist_ok=True)
    raw = folder / f"{item_id}_{view}.upload.png"
    with Image.open(io.BytesIO(data)) as im:
        im.convert("RGBA").save(raw, format="PNG")
    cut = _cut_of(raw)
    record = check_file(character_name, item, raw, cut)
    if not cut.is_file():
        raise ValueError("; ".join(record.get("reasons") or ["No piece found in the image"]))
    _publish(character_name, item_id, view, cut, {"source": "upload", "check": record,
                                                  "accepted_by_user": not record.get("ok", False)})
    return status(character_name, item_id)


def remove(character_name: str, item_id: str, view: str) -> Dict[str, Any]:
    """Drop the accepted view (the bake falls back; a sheer piece reads due again) and the item's stored copy of the
    same picture: the next Generate makes a new one."""
    from app.models.inventory import get_item
    path = view_path(character_name, item_id, view)
    _keep_drape(character_name, item_id)
    shared = shared_view(get_item(item_id), view)
    if shared is not None and path.is_file() and shared.read_bytes() == path.read_bytes():
        for p in (shared, shared.with_suffix(".json")):
            p.unlink(missing_ok=True)
    for p in (path, path.with_suffix(".json")):
        p.unlink(missing_ok=True)
    return status(character_name, item_id)


# --- background start (the dialog's Generate / Regenerate) ---------------------------------

class Busy(RuntimeError):
    """Another hub-job flow of the same piece runs (``piece_jobs``): the route answers 409 with this text."""


@needs_active
def start(character_name: str, item_id: str, view: str, *,
          run: Optional[Callable[[str, str, str], Path]] = None) -> bool:
    """Start ``generate`` of one view in a thread; False when that view already runs. Raises ``Busy`` while
    ANOTHER hub-job flow of the piece holds it (``piece_jobs``: the texture from cut, the other view) — one flow per
    piece at a time, so a second click, a second tab or a click during the cut never spends a job."""
    from app.core import piece_jobs
    view_path(character_name, item_id, view)
    key = (character_name, item_id, view)
    what = f"view:{view}"
    with _lock:
        if key in _running and _running[key] == "running":
            return False
        held = piece_jobs.claim(character_name, item_id, what)
        if held:
            raise Busy(held)
        _running[key] = "running"
    fn = run or generate

    def work() -> None:
        outcome = ""
        try:
            fn(character_name, item_id, view)
        except ViewRefused as e:
            outcome = str(e)
        except Exception as e:  # noqa: BLE001 — shown in the dialog
            logger.warning("Template view %s %s %s: %s", character_name, item_id, view, e)
            outcome = str(e) or type(e).__name__
        with _lock:
            _running[key] = outcome or "done"
        piece_jobs.release(character_name, item_id, what)

    threading.Thread(target=work, name=f"template-view-{item_id}-{view}", daemon=True).start()
    return True


def status(character_name: str, item_id: str) -> Dict[str, Any]:
    """The dialog's view grid: per view ``{view, accepted (url key / None), record, attempts [{n, ok, reasons}],
    running, error, max_jobs}``, plus ``sheer``, ``required``, ``missing`` and ``hub_jobs`` (the first attempts of
    the missing views the item has no stored render of: ``shared``, taken with 0 jobs)."""
    from app.models.inventory import get_item
    item = get_item(item_id) or {}
    out: List[Dict[str, Any]] = []
    for view in VIEWS:
        final = accepted(character_name, item_id, view)
        attempts = []
        for n in range(1, JOBS_PER_VIEW + 1):
            target = attempt_path(character_name, item_id, view, n)
            if _cut_of(target).is_file():
                rec = _read(target.with_suffix(".json"))
                attempts.append({"n": n, "ok": bool(rec.get("ok")), "reasons": list(rec.get("reasons") or []),
                                 "skin": rec.get("skin"), "stamp": int(_cut_of(target).stat().st_mtime)})
        with _lock:
            state = _running.get((character_name, item_id, view), "")
        record = _read(final.with_suffix(".json")) if final else {}
        out.append({"view": view, "accepted": bool(final),
                    "stamp": int(final.stat().st_mtime) if final else 0,
                    "source": record.get("source") or "", "accepted_by_user": bool(record.get("accepted_by_user")),
                    "skin": (record.get("check") or {}).get("skin"), "attempts": attempts,
                    "running": state == "running",
                    "error": state if state not in ("", "running", "done") else "",
                    "shared": final is None and shared_view(item, view) is not None,
                    "max_jobs": JOBS_PER_VIEW})
    missing = [v["view"] for v in out if not v["accepted"]]
    sheer = is_sheer(item)
    # user finding 2026-11-20: with the texture from cut the views only feed the projection FALLBACK — never due
    # here (no hub jobs counted), and a sheer piece is not blocked without them. The BACK view is Picture 2 of the
    # cut's back job (``garment_cut_texture``): the cut flow makes it when it is missing and counts it on its own
    # button, so it is not due here either (``cut_uses``).
    optional = projection_optional(item)
    due = [] if optional else [v["view"] for v in out if not v["accepted"] and not v["shared"]]
    from app.core import piece_jobs
    holder = piece_jobs.holder(character_name, item_id)
    if holder == "cut":
        # the cut flow makes a missing back view itself (inside its own claim): show it as rendering
        from app.core import garment_cut_texture as gct
        if gct.progress_step(character_name, item_id) == "back_view":
            for cell in out:
                if cell["view"] == "back":
                    cell["running"] = True
    return {"views": out, "sheer": sheer, "required": sheer and not optional, "optional": optional,
            "cut_uses": ["back"] if optional else [],
            "missing": missing, "hub_jobs": len(due), "max_jobs": JOBS_PER_VIEW * len(due),
            # the plain reason every job button of the piece is disabled for ("" = free): ``piece_jobs``
            "busy": piece_jobs.reason(character_name, item_id)}
