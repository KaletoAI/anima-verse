#!/usr/bin/env python3
"""Builds the fixture directory of the native client's ``--check channels-real`` from REAL model files and the
installed clip libraries — no server, no world DB.

Usage:
    ./.venv/bin/python scripts/make_pair_real_fixture.py --world-files DIR --out DIR \\
        --entering NAME:STEM[:GENDER] --receiving NAME:STEM[:GENDER] --clips KIND[,KIND…] [--packages ID[,ID…]]
        [--template ID]

``--world-files`` is a directory that holds ``characters/<NAME>/model3d/<STEM>.glb`` + ``.json`` (a copy of a world's
FILES, e.g. unpacked from a backup; a world.db is never opened). ``--clips`` are pair clip kinds of the installed
libraries. Written into ``--out`` (which is NOT in the repository — the models are user data):

    models/<name>.glb       a copy of each model file
    model3d.json            per figure the answer of GET /characters/<name>/model3d the client reads: the file and the
                            collision record STORED in the model's sidecar (capsules, channels, mouth) — checked to
                            be of the code's collision.VERSION, otherwise the script stops
    animation_clips.json    routes/assets.list_animation_clips() in-process (every sidecar field the listing resolves:
                            contact relations, bend limits, root angle, pivot, role shift / turn)
    urls.json               every clip URL → its library file, the retarget rig, the models, the world textures
    cases.json              the cast (name, real height from the sidecar's measured box, motion payload) and the clips
    locations.json, scene_*.json, worldmap.json   the small world of native/fixtures/pairs (the check replaces the
                            world map's characters by the cast)

WHAT IS NOT REAL (it needs the world DB, which this script never opens): the MOTION payload is
``extension_rig.motion_payload`` over a profile that carries only the gender and ``--template`` — package defaults, no world or
character overrides, no clothing — with each group's ``preview_pose`` applied, as the Pose library's preview does.
Storage is a temp directory (paths.init) that is removed at the end.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--world-files", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--entering", required=True)
    ap.add_argument("--receiving", required=True)
    ap.add_argument("--clips", required=True)
    ap.add_argument("--packages", default="")
    ap.add_argument("--template", default="", help="the character template both profiles name")
    args = ap.parse_args()
    src, out = Path(args.world_files), Path(args.out)
    tmp = Path(tempfile.mkdtemp(prefix="pair_real_fixture_"))
    try:
        os.environ["STORAGE_DIR"] = str(tmp)
        os.environ["INSTANCE_DIR"] = str(tmp / "_instance")
        sys.path.insert(0, str(ROOT))
        import logging
        logging.disable(logging.ERROR)
        from app.core import paths
        paths.init(str(tmp))
        paths.init_instance(str(tmp / "_instance"))
        from app.core import collision, config, extension_rig
        config.load()
        from app.plugins import loader, registry
        wanted = [p.strip() for p in args.packages.split(",") if p.strip()]
        if wanted:
            # The activation list is the instance's `packages.enabled`; here it is the caller's.
            loader._activation_enabled_ids = frozenset(wanted)
        loader.discover_packages(ROOT / "plugins", force=True)
        loaded = sorted(p.id for p in registry.packages())
        missing = sorted(set(wanted) - set(loaded))
        if missing:
            print(f"packages not loaded: {missing} (loaded: {loaded})", file=sys.stderr)
            return 2
        from app.routes import assets
        listing = assets.list_animation_clips()

        out.mkdir(parents=True, exist_ok=True)
        (out / "models").mkdir(exist_ok=True)
        urls = {"/assets/animation-rig": "repo:shared/models/rig/reference.fbx"}
        pairs_dir = ROOT / "native" / "fixtures" / "pairs"
        for key, value in json.loads((pairs_dir / "urls.json").read_text()).items():
            if key.startswith("/assets/surface-textures/"):
                urls[key] = value if value.startswith("repo:") else "repo:native/fixtures/pairs/" + value
        for name in ("locations.json", "scene_loc-inn.json", "worldmap.json"):
            shutil.copyfile(pairs_dir / name, out / name)
        libraries = {"licensed": paths.get_licensed_clips_dir(), "free": paths.get_animation_clips_dir()}
        for clip in list(listing["clips"]) + list(listing.get("alt_clips") or []):
            base = libraries.get(clip.get("library") or clip.get("source") or "free")
            if base is None:
                continue
            urls[clip["url"]] = "repo:" + str((Path(base) / clip["rel"]).resolve().relative_to(ROOT))
        kinds = [k.strip() for k in args.clips.split(",") if k.strip()]
        have = {c["kind"] for c in listing["clips"] if c.get("role")}
        absent = [k for k in kinds if k not in have]
        if absent:
            print(f"no pair clip of kind {absent} in the installed libraries", file=sys.stderr)
            return 2

        models, cast = {}, {}
        for place, spec in (("entering", args.entering), ("receiving", args.receiving)):
            parts = spec.split(":")
            name, stem, gender = parts[0], parts[1], (parts[2] if len(parts) > 2 else "")
            glb = src / "characters" / name / "model3d" / f"{stem}.glb"
            meta = json.loads(glb.with_suffix(".json").read_text(encoding="utf-8"))
            record = meta.get("collision") or {}
            if record.get("version") != collision.VERSION:
                print(f"{name}: the stored collision record is version {record.get('version')}, the code's is "
                      f"{collision.VERSION} — the server would refit it, which needs the profile", file=sys.stderr)
                return 2
            shutil.copyfile(glb, out / "models" / f"{place}.glb")
            url = f"/characters/{place}/model3d/file?v={stem}"
            urls[url] = f"models/{place}.glb"
            info = {"filename": f"{stem}.glb", "signature": stem, "format": "glb", "rig": meta.get("rig") or "mixamo",
                    "normalized": "normalize" in ((meta.get("blender") or {}).get("steps") or []),
                    "url": url, "model_rev": "real-1", "collision": record}
            models[place] = info
            profile = {key: value for key, value in (("gender", gender), ("template", args.template)) if value}
            groups = extension_rig.rig_groups_for(name, profile=profile, mesh_variant=meta.get("mesh_variant"))
            poses = {g["id"]: g["preview_pose"] for g in groups if g.get("preview_pose")}
            motion = extension_rig.motion_payload(name, profile=profile, apply_clothing=False, apply_states=False,
                                                  preview_states=[], preview_poses=poses)
            height = ((meta.get("measured") or {}).get("dims_m") or [0, 0, 1.7])[2]
            cast[place] = {"height_cm": round(height * 100, 1), "stem": stem, "motion": motion, "preview_poses": poses,
                           "groups": {g["id"]: g.get("op") for g in groups},
                           "channels": [c.get("id") for c in record.get("channels") or []]}
        (out / "models.json").write_text(json.dumps(models, indent=1))
        (out / "animation_clips.json").write_text(json.dumps(listing))
        (out / "urls.json").write_text(json.dumps(urls, indent=1))
        (out / "cases.json").write_text(json.dumps({"cast": cast, "clips": kinds, "packages": loaded}, indent=1))
        print(f"wrote {out} ({len(urls)} urls, clips {kinds}, packages {loaded})")
        for place, row in cast.items():
            print(f"  {place}: {row['height_cm']} cm, groups {row['groups']}, channels {row['channels']}")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
