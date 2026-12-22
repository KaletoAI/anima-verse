#!/usr/bin/env python3
"""A clip's finale clips follow its orientation and surface heights.

Usage: ./.venv/bin/python scripts/smoke_clip_finale_follow.py

On 2026-11-03 three pair poses had been turned (-90°, -90°, 180°, one also
lowered ~20 cm) with the orientation dial while their finale clips kept the
import orientation: the finale started 90° or 180° off and up to 26 cm
away. Since then ``orient_clip`` and ``set_clip_height_offsets`` hand the
same edit to the finales of every pose that plays the clip.

Temporary world and clip libraries. Pose catalog (world layer): "p-base"
plays pair kind "base" with ``finale_animation`` "base-fin"; "p-auto" plays
pair kind "auto" and names no finale — a provider ``pose.finale_animation``
derives "<animation>-end" (like a package does); "p-lone" plays "lone"
without any finale; "p-mixed" plays pair "mixed" whose finale "mixed-fin" is
a SOLO clip. Hand-derived:

  [1] shift_cm [10, -5] on base__b -> the answer lists base__a, base__b,
      base-fin__a, base-fin__b; both sidecars carry shift_cm [10, -5].
  [2] again [10, -5] -> both [20, -10] (cumulative, applied once each).
  [3] with_finales=False [-20, 10] on base -> base back to no shift,
      base-fin still [20, -10].
  [4] height_offsets_cm {seat: 5} on base -> base and base-fin carry
      {seat: 5}; {seat: 0} removes it from both.
  [5] the provider path: shift on auto -> auto-end follows.
  [6] lone (no finale) -> only lone's two files; mixed -> its solo finale
      mixed-fin is not touched (another shape), mixed itself is.
  [7] finale_kinds_of("base") == ["base-fin"], of "base-fin" == [].
  [8] ROOT ANGLE AND CONTACT PIVOT (2026-12-22: four finales had lost the root angle of their clip, so the attached
      chain jumped at the transition). (a) root 22/11.5 on base, base-fin has none -> it takes 22/11.5; base -> -10/0:
      the change is -32/-11.5, so base-fin 22-32 / 11.5-11.5 = -10/0. (b) base-fin gets its own 5/0; base -10 -> -4
      (+6) -> 11/0; base cleared (+4) -> 15/0 while base has none; base 60 (+60) -> 75, held at the bound 60.
      (c) pivot [10, 20] on base -> base-fin the same; its own [12, 20], base -> [15, 18] (+5, -2) -> [17, 18];
      base cleared -> base-fin keeps its own, different one; both [3, 4], base cleared -> both gone.
      (d) auto carries 22/11.5 and [1, 2] from before this rule: any orient of it (shift [1, 0]) hands both to
      auto-end, and a second one leaves them (no sum). (e) mixed's solo finale takes nothing.
  [9] With Blender: real pair FBX copies, yaw 90 on base -> both sidecars
      yaw_deg 90 and the finale's a->b anchor axis equals the base's
      (same clip, so the same numbers to the millimetre). Skipped without
      Blender.
"""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
REPO = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="clip-finale-follow-") as tmp:
        root_dir = Path(tmp)
        for name in ("free", "licensed", "world", "instance"):
            (root_dir / name).mkdir()
        os.environ["ANIMATION_CLIPS_DIR"] = str(root_dir / "free")
        os.environ["ANIMATION_CLIPS_LICENSED_DIR"] = str(root_dir / "licensed")
        os.environ["ANIMATION_RIG_FILE"] = str(REPO / "shared/models/rig/reference.fbx")
        from app.core import paths
        paths.init(root_dir / "world")
        paths.init_instance(root_dir / "instance")
        from app.core import db
        db.init_schema()
        from app.core import animation_clips as ac, hooks, pose_catalog
        from app.blender import runner

        def pair(kind, data=b"never rewrite this FBX"):
            for role in ("a", "b"):
                (root_dir / "free" / f"{kind}__{role}.fbx").write_bytes(data)
            (root_dir / "free" / f"{kind}.json").write_text(json.dumps({"pair": True, "geometry": {}}))

        def geometry(kind):
            return json.loads((root_dir / "free" / f"{kind}.json").read_text()).get("geometry", {})

        def sidecar(kind):
            return json.loads((root_dir / "free" / f"{kind}.json").read_text())

        for kind in ("base", "base-fin", "auto", "auto-end", "lone", "mixed"):
            pair(kind)
        (root_dir / "free" / "mixed-fin.fbx").write_bytes(b"solo")
        (root_dir / "free" / "mixed-fin.json").write_text(json.dumps({"geometry": {}}))
        entries = pose_catalog.world_entries("pose")
        for key, animation, finale in (("p-base", "base", "base-fin"), ("p-auto", "auto", ""),
                                       ("p-lone", "lone", ""), ("p-mixed", "mixed", "mixed-fin")):
            entries[key] = dict(participants=2, animation=animation, group="stand", places=1,
                                prompt="two people", **({"finale_animation": finale} if finale else {}))
        pose_catalog.replace_world_entries("pose", entries)
        pose_catalog.reload_catalogs()
        hooks.register_provider(
            "pose.finale_animation",
            lambda pose_key, animation, participants: f"{animation}-end" if animation == "auto" else "",
            owner="smoke")

        def kinds(rows):
            return sorted({(r["kind"], r.get("role") or "") for r in rows})

        rows = ac.orient_clip("free", "base__b.fbx", shift_cm=[10, -5])
        assert kinds(rows) == [("base", "a"), ("base", "b"), ("base-fin", "a"), ("base-fin", "b")], kinds(rows)
        assert geometry("base")["shift_cm"] == geometry("base-fin")["shift_cm"] == [10, -5]
        print("[1] PASS: the finale takes the same shift")
        ac.orient_clip("free", "base__a.fbx", shift_cm=[10, -5])
        assert geometry("base")["shift_cm"] == geometry("base-fin")["shift_cm"] == [20, -10]
        print("[2] PASS: cumulative, once per clip")
        ac.orient_clip("free", "base__a.fbx", shift_cm=[-20, 10], with_finales=False)
        assert "shift_cm" not in geometry("base") and geometry("base-fin")["shift_cm"] == [20, -10]
        print("[3] PASS: with_finales=False edits the clip alone")

        rows = ac.set_clip_height_offsets("free", "base__a.fbx", {"seat": 5})
        assert {r["kind"] for r in rows} == {"base", "base-fin"}
        assert sidecar("base")["height_offsets_cm"] == sidecar("base-fin")["height_offsets_cm"] == {"seat": 5}
        ac.set_clip_height_offsets("free", "base__a.fbx", {"seat": 0})
        assert "height_offsets_cm" not in sidecar("base") and "height_offsets_cm" not in sidecar("base-fin")
        print("[4] PASS: surface heights follow, and their removal too")

        ac.orient_clip("free", "auto__a.fbx", shift_cm=[3, 4])
        assert geometry("auto-end")["shift_cm"] == [3, 4]
        print("[5] PASS: a package-derived finale follows")

        rows = ac.orient_clip("free", "lone__a.fbx", shift_cm=[1, 1])
        assert kinds(rows) == [("lone", "a"), ("lone", "b")], kinds(rows)
        rows = ac.orient_clip("free", "mixed__a.fbx", shift_cm=[2, 2])
        assert kinds(rows) == [("mixed", "a"), ("mixed", "b")], kinds(rows)
        assert "shift_cm" not in geometry("mixed-fin") and geometry("mixed")["shift_cm"] == [2, 2]
        print("[6] PASS: no finale, or one of another shape, is left alone")

        assert ac.finale_kinds_of("base") == ["base-fin"] and ac.finale_kinds_of("base-fin") == []
        print("[7] PASS: finale lookup from the pose catalog")

        def root(kind):
            got = sidecar(kind).get("root_angle")
            return None if got is None else (got["pitch_deg"], got["yaw_deg"])

        rows = ac.set_clip_root_angle("free", "base__b.fbx", {"pitch_deg": 22, "yaw_deg": 11.5})
        assert kinds(rows) == [("base", "a"), ("base", "b"), ("base-fin", "a"), ("base-fin", "b")], kinds(rows)
        assert root("base") == root("base-fin") == (22, 11.5)
        ac.set_clip_root_angle("free", "base__a.fbx", {"pitch_deg": -10})
        assert root("base") == root("base-fin") == (-10, 0), root("base-fin")
        ac.set_clip_root_angle("free", "base-fin__a.fbx", {"pitch_deg": 5})
        assert root("base") == (-10, 0) and root("base-fin") == (5, 0)
        ac.set_clip_root_angle("free", "base__a.fbx", {"pitch_deg": -4})
        assert root("base-fin") == (11, 0), root("base-fin")
        ac.set_clip_root_angle("free", "base__a.fbx", None)
        assert root("base") is None and root("base-fin") == (15, 0), root("base-fin")
        ac.set_clip_root_angle("free", "base__a.fbx", {"pitch_deg": 60})
        assert root("base-fin") == (60, 0), root("base-fin")
        pivot = lambda kind: sidecar(kind).get("pair_pivot_cm")  # noqa: E731
        ac.set_clip_pair_pivot("free", "base__a.fbx", [10, 20])
        assert pivot("base") == pivot("base-fin") == [10, 20]
        ac.set_clip_pair_pivot("free", "base-fin__a.fbx", [12, 20])
        ac.set_clip_pair_pivot("free", "base__a.fbx", [15, 18])
        assert pivot("base") == [15, 18] and pivot("base-fin") == [17, 18], pivot("base-fin")
        ac.set_clip_pair_pivot("free", "base__a.fbx", None)
        assert pivot("base") is None and pivot("base-fin") == [17, 18]
        ac.set_clip_pair_pivot("free", "base-fin__a.fbx", [3, 4])
        ac.set_clip_pair_pivot("free", "base__a.fbx", [3, 4])
        ac.set_clip_pair_pivot("free", "base__a.fbx", None)
        assert pivot("base") is None and pivot("base-fin") is None
        old = sidecar("auto")
        old.update(root_angle={"pitch_deg": 22, "yaw_deg": 11.5}, pair_pivot_cm=[1, 2])
        (root_dir / "free" / "auto.json").write_text(json.dumps(old))
        for _ in range(2):
            ac.orient_clip("free", "auto__a.fbx", shift_cm=[1, 0])
            assert root("auto-end") == (22, 11.5) and pivot("auto-end") == [1, 2]
        assert geometry("auto-end")["shift_cm"] == [5, 4]
        ac.set_clip_root_angle("free", "mixed__a.fbx", {"pitch_deg": 7})
        assert root("mixed") == (7, 0) and root("mixed-fin") is None
        print("[8] PASS: root angle and contact pivot reach the finale; its own values move by the change")

        if not runner.is_available():
            print("[9] SKIP: Blender not available")
            return
        source = REPO / "shared/models/clips"
        for kind in ("turn", "turn-fin"):
            for role in ("a", "b"):
                shutil.copy(source / f"kissing__{role}.fbx", root_dir / "free" / f"{kind}__{role}.fbx")
            shutil.copy(source / "kissing.json", root_dir / "free" / f"{kind}.json")
        entries = pose_catalog.world_entries("pose")
        entries["p-turn"] = dict(participants=2, animation="turn", group="stand", places=1,
                                 prompt="two people", finale_animation="turn-fin")
        pose_catalog.replace_world_entries("pose", entries)
        pose_catalog.reload_catalogs()
        ac.orient_clip("free", "turn__a.fbx", yaw_deg=90)
        base, fin = geometry("turn"), geometry("turn-fin")
        assert base["yaw_deg"] == fin["yaw_deg"] == 90, (base.get("yaw_deg"), fin.get("yaw_deg"))
        assert all(base["roles"][r]["anchor_xz_m"] == fin["roles"][r]["anchor_xz_m"] for r in ("a", "b")), \
            (base["roles"], fin["roles"])
        print("[9] PASS: a real turn reaches the finale file, same anchors")


if __name__ == "__main__":
    main()
