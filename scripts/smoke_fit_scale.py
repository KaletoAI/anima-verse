"""Smoke: fit scale 2 (2026-12-15) — a top's / dress's / jacket's ``fit`` and ``sleeve_fit`` run from on the skin to
loose, and the stored values are converted once.

Usage:
    ./.venv/bin/python scripts/smoke_fit_scale.py

No server, no world DB (``paths.init`` into a temp dir first), no LLM, no Blender; the inventory is stubbed.
Every expected number is derived here by hand from ``app/core/garment_template.py`` (BODICE_EASE (0, 0.115),
SLEEVE_EASE (0, 0.25), FIT_ROOM_M (0.005, 0.015), FIT_SCALE 2):

[1] Ends of the scale on a torso of girth 0.9 and an arm of 0.28 (``fit_room``):
    * fit 0: 0.9 x 1 + 0.005 = 0.905 — the girth plus the cloth's 5 mm (on the skin);
    * fit 1: 0.9 x 1.115 + 0.005 + 0.015 = 1.0235 = the OLD scale's 0.5: 0.9 x (1.03 + 0.17 x 0.5) + 0.02 = 1.0235;
    * sleeve 0: 0.28 + 0.005 = 0.285; sleeve 1: 0.28 x 1.25 + 0.02 = 0.37 = the old 0.5: 0.28 x (1.05 + 0.2) + 0.02.
[2] ``fit_from_old_scale``: n = 0.354 + 1.291 f -> f 0 -> 0.35, f 0.3 -> 0.7413 -> 0.74, f 0.11 -> 0.496 -> 0.5,
    f 0.5 -> 0.9995 -> 1.0, f 0.8 -> 1.387 -> 1.0 (clamped); sleeves n = 0.341 + 1.318 s -> s 0.3 -> 0.7364 -> 0.74,
    s 0 -> 0.34, s 0.77 -> 1.35 -> 1.0. Equal girth at the reference: old f 0.3 on 0.9 m = 0.9 x 1.081 + 0.02 =
    0.9929; new 0.7413 = 0.9 x (1 + 0.115 x 0.7413) + 0.005 + 0.015 x 0.7413 = 0.97673 + 0.01612 = 0.99285 (within
    0.5 mm of girth).
[3] ``convert_record``: a top {fit 0.3, sleeve_fit 0.3} -> {fit 0.74, sleeve_fit 0.74, fit_scale 2}, the other
    params and record keys kept; a jacket {fit 0, sleeve_fit 0} -> 0.35 / 0.34; a record with fit_scale 2 -> None;
    trousers / briefs / gloves -> None (their own fit); a record without params -> None.
[4] ``migrate_fit_scale_once`` over a stubbed inventory: items T (top, unmarked), M (top, marked), P (trousers), X (no
    outfit piece) -> converted [T] only, T's stored record now fit 0.74 + fit_scale 2; a second run converts nothing.
[5] ``set_params`` stores ``fit_scale`` 2 on every save.
[7] ``drape_thickness`` (the collision distance): a covered top at fit 0 -> FITTED_THICKNESS_M 0.0015, fit 0.25 ->
    0.0015 + 0.0025 x 0.5 = 0.00275, fit 0.5 and 1 -> 0.004; a dress at fit 0 -> 0.0015; a jacket at fit 0 -> 0.004
    (worn over layers); a skirt -> 0.004. Measured on Ylva's blouse at fit 0 (2026-12-15): front 6-9 mm off the
    skin with it, 10-14 mm with 4 mm.
[6] Wiring: ``boot_migrations`` calls ``migrate_fit_scale_once``; TEMPLATE_VERSIONS of dress / top / jacket >= 12.
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import paths  # noqa: E402

paths.init(tempfile.mkdtemp(prefix="smoke_fit_scale_"))

from app.core import garment_template as gt  # noqa: E402
from app.core import fit_scale_migration as fsm  # noqa: E402
import app.models.inventory as inv  # noqa: E402

FAILS = []


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  ({info})"))
    if not cond:
        FAILS.append(name)


def close(a, b, tol=1e-4):
    return abs(float(a) - float(b)) <= tol


# [1]
def bodice(g, f):
    return g * (1 + gt.BODICE_EASE[0] + gt.BODICE_EASE[1] * f) + gt.fit_room(f)


def sleeve(a, s):
    return a * (1 + gt.SLEEVE_EASE[0] + gt.SLEEVE_EASE[1] * s) + gt.fit_room(s)


check("[1] fit 0 = girth + 5 mm 0.905", close(bodice(0.9, 0), 0.905), bodice(0.9, 0))
check("[1] fit 1 = old 0.5 1.0235", close(bodice(0.9, 1), 1.0235), bodice(0.9, 1))
check("[1] sleeve 0 0.285, sleeve 1 0.37", close(sleeve(0.28, 0), 0.285) and close(sleeve(0.28, 1), 0.37),
      (sleeve(0.28, 0), sleeve(0.28, 1)))

# [2]
f = gt.fit_from_old_scale
check("[2] fit 0 0.3 0.11 0.5 0.8 -> 0.35 0.74 0.5 1.0 1.0",
      [f(x) for x in (0, 0.3, 0.11, 0.5, 0.8)] == [0.35, 0.74, 0.5, 1.0, 1.0], [f(x) for x in (0, 0.3, 0.11, 0.5, 0.8)])
check("[2] sleeves 0.3 0 0.77 -> 0.74 0.34 1.0",
      [f(x, sleeve=True) for x in (0.3, 0, 0.77)] == [0.74, 0.34, 1.0], [f(x, sleeve=True) for x in (0.3, 0, 0.77)])
check("[2] equal girth at the reference (0.9929 vs 0.99285)", close(bodice(0.9, 0.354 + 1.291 * 0.3), 0.99285, 5e-5)
      and abs(bodice(0.9, 0.354 + 1.291 * 0.3) - (0.9 * 1.081 + 0.02)) < 5e-4, bodice(0.9, 0.7413))

# [3]
rec = {"params": {"kind": "top", "fit": 0.3, "sleeve_fit": 0.3, "length_m": 0.6}, "source": "llm", "updated_at": "t"}
new = fsm.convert_record(rec)
check("[3] top converted + marked", new == {"params": {"kind": "top", "fit": 0.74, "sleeve_fit": 0.74, "length_m": 0.6},
                                            "source": "llm", "updated_at": "t", "fit_scale": 2}, new)
check("[3] input untouched", rec["params"]["fit"] == 0.3 and "fit_scale" not in rec)
jk = fsm.convert_record({"params": {"kind": "jacket", "fit": 0.0, "sleeve_fit": 0.0}})
check("[3] jacket 0 / 0 -> 0.35 / 0.34", jk["params"]["fit"] == 0.35 and jk["params"]["sleeve_fit"] == 0.34, jk)
check("[3] marked -> None", fsm.convert_record({**new}) is None)
check("[3] trousers / briefs / gloves -> None",
      all(fsm.convert_record({"params": {"kind": k, "fit": 0.3}}) is None for k in ("trousers", "briefs", "gloves")))
check("[3] no params -> None", fsm.convert_record({"source": "user"}) is None)

# [4]
STORE = {
    "T": {"id": "T", "category": "outfit_piece", "outfit_piece": {"slots": ["top"], "template": {
        "params": {"kind": "top", "fit": 0.3, "sleeve_fit": 0.3}}}},
    "M": {"id": "M", "category": "outfit_piece", "outfit_piece": {"template": {
        "params": {"kind": "top", "fit": 0.3}, "fit_scale": 2}}},
    "P": {"id": "P", "category": "outfit_piece", "outfit_piece": {"template": {"params": {"kind": "trousers", "fit": 0.3}}}},
    "X": {"id": "X", "category": "food"},
}
WRITES = []
import copy  # noqa: E402
from contextlib import contextmanager  # noqa: E402


@contextmanager
def _lock(_i):
    yield


inv.list_items = lambda strict=False: copy.deepcopy(list(STORE.values()))
inv.get_item = lambda i, strict=False: copy.deepcopy(STORE.get(i))
inv.outfit_piece_lock = _lock


def _update(i, upd):
    WRITES.append(i)
    STORE[i] = {**STORE[i], **copy.deepcopy(upd)}
    return STORE[i]


inv.update_item = _update
import app.core.figure as _fig  # noqa: E402
_fig.invalidate = lambda *a, **k: None
out = fsm.migrate_fit_scale_once()
t = STORE["T"]["outfit_piece"]
check("[4] converted [T] only", out == {"converted": ["T"], "failed": []} and WRITES == ["T"], (out, WRITES))
check("[4] T stored on scale 2", t["template"]["params"]["fit"] == 0.74 and t["template"]["fit_scale"] == 2
      and t["slots"] == ["top"], t)
check("[4] second run converts nothing", fsm.migrate_fit_scale_once() == {"converted": [], "failed": []}
      and WRITES == ["T"])

# [5]
STORE["S"] = {"id": "S", "category": "outfit_piece", "outfit_piece": {"slots": ["top"]}}
saved = gt.set_params("S", {"kind": "top", "fit": 0.2})
check("[5] set_params writes fit_scale 2", saved.get("fit_scale") == 2
      and STORE["S"]["outfit_piece"]["template"].get("fit_scale") == 2, saved)

# [6]
boot = (ROOT / "app/core/boot_migrations.py").read_text(encoding="utf-8")
check("[6] boot wiring", "migrate_fit_scale_once()" in boot)
check("[6] versions >= 12", all(gt.TEMPLATE_VERSIONS[k] >= 12 for k in ("dress", "top", "jacket")))

# [7]
def _th(**kw):
    return gt.drape_thickness(gt.validate_params(kw)[0])


check("[7] top 0 / 0.25 / 0.5 / 1", [_th(kind="top", sleeves="short", fit=x) for x in (0, 0.25, 0.5, 1)]
      == [0.0015, 0.00275, 0.004, 0.004], [_th(kind="top", sleeves="short", fit=x) for x in (0, 0.25, 0.5, 1)])
check("[7] dress 0 -> 0.0015, jacket 0 -> 0.004, skirt 0.004",
      (_th(kind="dress", shoulders="covered", sleeves="short", fit=0), _th(kind="jacket", fit=0), _th(kind="skirt"))
      == (0.0015, 0.004, 0.004))

print("\n" + ("all checks passed" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}"))
sys.exit(1 if FAILS else 0)
