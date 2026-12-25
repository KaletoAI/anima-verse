"""The installed package's part shapes for the smokes of the two part ops.

The ops themselves know only a plain peg and a plain recess; the shape a smoke's numbers were derived from is the one
an installed package declares (manifest ``part_shapes``). Blender's Python reads no YAML, so the process that starts
Blender hands the shape over in the environment:

* ``export_or_skip(op)`` in the outer process, before it starts Blender: prints SKIP and ends the smoke (exit 0)
  when no package declares a shape for ``op``;
* ``apply(module)`` inside Blender: the op's defaults carry that shape, so ``parameters({})`` answers it.
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: the op a mesh_part rig builds, by the op of its rig declaration
BUILDS = {"appendage_chain": "attached_part", "inset_part": "inset_part"}


def shapes(root=ROOT):
    """``{op: params}`` over the manifests below ``plugins/``."""
    import yaml
    found = {}
    for manifest in sorted((root / "plugins").glob("*/plugin.yaml")):
        meta = yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}
        for slot in (meta.get("body_slots") or {}).values() if isinstance(meta.get("body_slots"), dict) else meta.get("body_slots") or []:
            ops = {rig.get("id"): BUILDS.get(rig.get("op")) for rig in slot.get("rigs") or []}
            for rig_id, entry in (slot.get("part_shapes") or {}).items():
                if ops.get(rig_id):
                    found[ops[rig_id]] = entry["params"]
    return found


def export_or_skip(op):
    shape = shapes().get(op)
    if shape is None:
        print(f"SKIP: no installed package declares a shape for {op}")
        sys.exit(0)
    os.environ["PART_SHAPE_" + op.upper()] = json.dumps(shape)


def merged(base, own):
    return {**base, **{k: merged(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
                       for k, v in own.items()}}


def apply(module):
    if any(channel != 1 for tone in module.DEFAULTS["tone"].values() for channel in tone):
        return   # the op as of an old commit: it carries its own shape
    raw = os.environ.get("PART_SHAPE_" + module.__name__.upper())
    if raw is None:
        raise RuntimeError("no part shape handed over: start this smoke through its own main()")
    module.DEFAULTS.update(merged(module.DEFAULTS, json.loads(raw)))
