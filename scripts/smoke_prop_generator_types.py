#!/usr/bin/env python3
"""Smoke run for the variant generator types `plant` and `rock` (terrain look
stage 4b, the procedural Plant and Rock generators of the prop variant tab).

Usage:  ./.venv/bin/python scripts/smoke_prop_generator_types.py [--glb DIR]

    --glb DIR   a directory written by `node scripts/smoke_prop_generators.mjs --out DIR`:
                its plant-bush-{low,full}.glb and rock-boulder-{low,full}.glb are
                validated and stored through the upload route's own two steps
                (validate_static_glb, save_uploaded_glb — low before full, as
                the panels upload them).

No world DB, no server: a throwaway props directory in /tmp. Expected values
by hand from the rules in `app/core/props.py`:

[1] THE KEY. `generator` accepts exactly img2mesh / blender / tree / fence / plant /
    rock: a bulk patch {"generator": "plant"} stores "plant", {"generator":
    "rock"} stores "rock", and {"generator": "shrub"} is a ValueError that
    writes nothing (the sidecar stays byte-identical).

[2] THE INFERENCE. Without the key, a description that carries the panel's
    marker names the type: "Fern · seed 4 (Procedural Plant)" -> "plant",
    "Boulder · seed 9 (Procedural Rock)" -> "rock"; an ordinary description
    stays "img2mesh". An explicit key outranks the marker.

[3] THE WIND. A new prop is created with a STORED sway_factor 0.0 (furniture
    does not sway; plants opt in). The Rock panel's bulk write carries general
    {"sway_factor": 0}: the sidecar keeps 0.0, so the scatter's
    `sway_m(kind) × sway_factor` is 0 for every rock. The Plant panel opts a
    still prop in with {"sway_factor": 1}: 1.0 is the default, stored as
    ABSENCE, and the record reads the effective 1.0.

[4] THE FILES (with --glb). Each GLB passes validate_static_glb with ok = True;
    after storing low then full the variant has both tiers, and the stored full
    mesh's bounds equal the generator's: plant-bush height 1.2 m (the preset's
    default size), rock-boulder largest horizontal extent 1.4 m, both with
    min y = 0 (± 1 mm).
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

WORLD = Path(tempfile.mkdtemp(prefix="prop-gen-types-"))
os.environ["STORAGE_DIR"] = str(WORLD)
os.environ["INSTANCE_DIR"] = str(WORLD / "instance")

from app.core import paths  # noqa: E402

paths.init(WORLD)
paths.init_instance(WORLD / "instance")

from app.core import props as store  # noqa: E402
from app.blender import runner as blender_runner  # noqa: E402
# A standalone persistence probe: never start a real Blender process.
blender_runner.is_available = lambda: False

FAILURES = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"  {'✓' if ok else '✗'} {label}{f' — {detail}' if detail else ''}")
    if not ok:
        FAILURES.append(label)


def bulk(prop_id, general=None, variants=None):
    current = store.get_prop(prop_id)
    entries = store.list_variants(prop_id)
    patches = {entries[int(k)]["uid"]: v for k, v in (variants or {}).items()}
    return store.bulk_update(prop_id, general, patches, base_revision=current["revision"])


def sidecar_variant(prop_id, index):
    return store._variant_list(store.read_sidecar(prop_id))[index]


print("[1] the key")
plant = store.create_prop(name="Smoke bush")["id"]
rock = store.create_prop(name="Smoke boulder")["id"]
bulk(plant, variants={"0": {"generator": "plant"}})
bulk(rock, variants={"0": {"generator": "rock"}})
check("plant stored", sidecar_variant(plant, 0).get("generator") == "plant")
check("rock stored", sidecar_variant(rock, 0).get("generator") == "rock")
check("list_variants reports plant", store.list_variants(plant)[0]["generator"] == "plant")
before = store._sidecar_path(plant).read_text(encoding="utf-8")
try:
    bulk(plant, variants={"0": {"generator": "shrub"}})
    check("unknown type refused", False, "no ValueError")
except ValueError as exc:
    check("unknown type refused", "plant" in str(exc) and "rock" in str(exc), str(exc))
check("refusal wrote nothing", store._sidecar_path(plant).read_text(encoding="utf-8") == before)

print("[2] the inference")
inferred = store.create_prop(name="Smoke inferred")["id"]
bulk(inferred, variants={"0": {"description": "Fern · seed 4 (Procedural Plant)"}})
check("plant marker", store.list_variants(inferred)[0]["generator"] == "plant")
bulk(inferred, variants={"0": {"description": "Boulder · seed 9 (Procedural Rock)"}})
check("rock marker", store.list_variants(inferred)[0]["generator"] == "rock")
bulk(inferred, variants={"0": {"description": "A mossy boulder by the path"}})
check("plain text stays img2mesh", store.list_variants(inferred)[0]["generator"] == "img2mesh")
bulk(inferred, variants={"0": {"description": "Boulder (Procedural Rock)", "generator": "tree"}})
check("explicit key outranks marker", store.list_variants(inferred)[0]["generator"] == "tree")

print("[3] the wind")
bulk(rock, general={"sway_factor": 0})
check("sway_factor 0 stored", store.read_sidecar(rock).get("sway_factor") == 0.0,
      repr(store.read_sidecar(rock).get("sway_factor")))
check("record reads 0", store.get_prop(rock).get("sway_factor") == 0.0)
check("new prop starts still (stored 0.0)", store.read_sidecar(plant).get("sway_factor") == 0.0)
bulk(plant, general={"sway_factor": 1})
check("plant opt-in stores absence", "sway_factor" not in store.read_sidecar(plant))
check("plant record reads 1.0", store.get_prop(plant).get("sway_factor") == 1.0)

if "--glb" in sys.argv:
    from app.core.model_validate import glb_bounds, validate_static_glb
    src = Path(sys.argv[sys.argv.index("--glb") + 1])
    print("[4] the files")
    for prop_id, stem, axis_check in ((plant, "plant-bush", "height"), (rock, "rock-boulder", "extent")):
        for tier in ("low", "full"):
            data = (src / f"{stem}-{tier}.glb").read_bytes()
            res = validate_static_glb(data)
            check(f"{stem}-{tier} validates", res["ok"], "; ".join(res["errors"]))
            check(f"{stem}-{tier} stored", store.save_uploaded_glb(prop_id, data, tier, variant=0))
        full = store.model_path(prop_id, variant=0)
        lo, hi = glb_bounds(full.read_bytes())
        if axis_check == "height":
            check("bush height 1.2 m", abs((hi[1] - lo[1]) - 1.2) < 1e-3, f"{hi[1] - lo[1]:.4f}")
        else:
            ext = max(hi[0] - lo[0], hi[2] - lo[2])
            check("boulder extent 1.4 m", abs(ext - 1.4) < 1e-3, f"{ext:.4f}")
        check(f"{stem} base at y = 0", abs(lo[1]) < 1e-3, f"{lo[1]:.4f}")
        tiers = {t for v in store.list_variants(prop_id)[:1] for t in (v.get("tiers") or [])}
        check(f"{stem} has full + low", {"full", "low"} <= tiers, repr(sorted(tiers)))

print("FAILED: " + ", ".join(FAILURES) if FAILURES else "all checks passed")
sys.exit(1 if FAILURES else 0)
