#!/usr/bin/env python3
"""Neutral visual EFFECTS on a pose scene's FINALE (`motion_orders.finale_effect`,
`motion_orders.finale_entry`, `pose_scene.begin_finale` / `finale_for`,
`docs/schnittstellen-3d.md` § A8c).

Usage:
    ./.venv/bin/python -m scripts.smoke_finale_effects

Runs on the temporary world of `smoke_prop_action_runs.py` (reusing the free
pair setup of `smoke_pose_scene_finale.py`): no server, no real world DB, no
real clips.

THE FIXTURE
===========
Two characters A and B of `authored_pair` and its pair pose `run-pair`
(clip kind `run-pair`, roles a/b). The pose gets `finale_animation` `fin-pair`:
a complete pair (`fin-pair__a` / `fin-pair__b`), sidecar `duration_s 1.2,
loop: false, loop_count 3`. A active free pair interaction I binds A (role a)
and B (role b) with its published pair order (`pair_orders.issue_active`).

EXPECTATIONS, DERIVED BY HAND
=============================
(a) NORMALISATION, SORTING, ROUNDING (`finale_effect(spec, duration_s=4.0)`).
    - `axis`: [0, 2, 0] has length sqrt(0 + 4 + 0) = 2 -> [0.0, 1.0, 0.0];
      [3, 0, 4] has length sqrt(9 + 16) = 5 -> [0.6, 0.0, 0.8];
      [1, 1, 1] has length sqrt(3) = 1.7320508... -> 1 / sqrt(3) = 0.5773502...
      -> rounded to 3 decimals [0.577, 0.577, 0.577].
    - `pulses_s`: [1.5004, 0.4, 0.8996] -> sorted ascending [0.4, 0.8996, 1.5004]
      -> rounded to 3 decimals [0.4, 0.9, 1.5].
    - Float fields rounded to 3 decimals:
      `speed_m_s` 2.2004 -> 2.2, `decay` 0.8004 -> 0.8,
      `spread_deg` 12.3456 -> 12.346, `size_m` 0.0064 -> 0.006,
      `gloss` 0.7996 -> 0.8, `stick_s` 20.1234 -> 20.123,
      `run_m` 0.0304 -> 0.03; `color` "#F2EFE6" -> "#f2efe6".

(b) VALIDATION (`ValueError` on unknown type, any field out of range, or
    no pulse left within `duration_s`; single pulses past it are dropped:
    [0.4, 2.01] with `duration_s = 2.0` -> [0.4]).
    - Exact min/max boundary values succeed for `duration_s = 2.0`:
      bone len 1 and 80, pulses_s 1 entry [0.0] and 12 entries [0.0..2.0],
      count 1 and 120, speed_m_s 0.1 and 8.0, decay 0.3 and 1.0,
      spread_deg 0.0 and 60.0, size_m 0.001 and 0.03, gloss 0.0 and 1.0,
      stick_s 1.0 and 300.0, run_m 0.0 and 0.2.
    - Every out-of-range value raises `ValueError`:
      * non-dict spec, negative or non-finite `duration_s`
      * `type`: "sparks" (unknown), "", None
      * `bone`: "" (< 1), "   " (blank), "x" * 81 (> 80), 42 (not str)
      * `axis`: [0, 0, 0] (zero vector), [1, 0] (wrong length), [1, 0, NaN],
        [True, 0, 0] (bool)
      * `pulses_s`: [] (< 1), [0.1] * 13 (> 12), [-0.01] (< 0),
        [2.01, 2.5] with `duration_s = 2.0` (none left), [0.4, "1.0"]
      * `count`: 0 (< 1), 121 (> 120), 30.5 (not int), True (bool)
      * `speed_m_s`: 0.09 (< 0.1), 8.01 (> 8)
      * `decay`: 0.29 (< 0.3), 1.01 (> 1)
      * `spread_deg`: -0.01 (< 0), 60.01 (> 60)
      * `size_m`: 0.0009 (< 0.001), 0.031 (> 0.03)
      * `color`: "f2efe6", "#fff", "#12345g", 123
      * `gloss`: -0.01 (< 0), 1.01 (> 1)
      * `stick_s`: 0.99 (< 1), 300.1 (> 300)
      * `run_m`: -0.01 (< 0), 0.201 (> 0.2)

(c) `begin_finale` ON A FREE PAIR SCENE WITH ONE VALID AND ONE INVALID EFFECT.
    `fin-pair` has `duration_s = 1.2`, `loop_count = 3` -> `clip_s = 3.6` s.
    At `tempo = 0.5`, real finale length `duration_s = 3.6 / 0.5 = 7.2` s.
    - Valid spec: `axis = [0, 2, 0]`, `pulses_s = [5.0, 0.4]` (5.0 > 3.6 clip_s
      yet <= 7.2 real duration_s) -> normalised `axis = [0.0, 1.0, 0.0]`,
      sorted `pulses_s = [0.4, 5.0]`.
    - Invalid spec: `count = 999` (outside 1..120).
    `begin_finale(I, A, tempo=0.5, effects=[valid, invalid])` -> `{ok: True, reason: ""}`:
    - Exactly ONE warning is logged on `pose_scene.logger`, naming `count`.
    - The revised scene order (`motion_orders.index_get(A)["scene"]["finales"][A]`)
      carries `"effects": [expected_valid]`, and survives `pair_orders` deepcopy
      onto both members' interaction blobs.
    - `pose_scene.finale_for(A)["effects"] == [expected_valid]`.

(d) WITHOUT EFFECTS, THE ENTRY HAS `"effects": []`.
    - `motion_orders.finale_entry("fin-0", "fin-pair")["effects"] == []`.
    - `begin_finale(I, B, tempo=1.0)` (effects omitted):
      `motion_orders.index_get(A)["scene"]["finales"][B]["effects"] == []`
      and `pose_scene.finale_for(B)["effects"] == []`.
"""
from datetime import timedelta
import json
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import smoke_prop_action_runs as RUNS                                 # noqa: E402

F, clips, pose_catalog = RUNS.F, RUNS.clips, RUNS.pose_catalog
F.paths.init(F.ROOT / "world")
from app.core import interaction_engine as IE                         # noqa: E402
from app.core import motion_orders as mo                              # noqa: E402
from app.core import pair_orders as PO                                # noqa: E402
from app.core import pose_scene as S                                  # noqa: E402
from app.core.timeutils import utc_now                                # noqa: E402

T0 = utc_now()


def clock(seconds: float):
    return patch.object(S, "utc_now", lambda: T0 + timedelta(seconds=seconds))


def base_spec(**overrides) -> dict:
    spec = {
        "type": "droplets",
        "bone": "mixamorig:RightHand",
        "axis": [0, 1, 0],
        "pulses_s": [0.4, 0.9, 1.5],
        "count": 30,
        "speed_m_s": 2.2,
        "decay": 0.8,
        "spread_deg": 12,
        "size_m": 0.006,
        "color": "#f2efe6",
        "gloss": 0.8,
        "stick_s": 20,
        "run_m": 0.03,
    }
    spec.update(overrides)
    return spec


def fixture():
    name, partner, _target, _pid = RUNS.authored_pair()
    directory = F.ROOT / "clips"
    for role in ("a", "b"):
        (directory / f"fin-pair__{role}.fbx").write_bytes(b"private finale fixture")
    (directory / "fin-pair.json").write_text(json.dumps(dict(
        kind="fin-pair", pair=True, duration_s=1.2, loop=False, loop_count=3)))
    clips._clear_entries_cache()
    entries = pose_catalog.world_entries("pose")
    entries["run-pair"]["finale_animation"] = "fin-pair"
    pose_catalog.replace_world_entries("pose", entries)
    pose_catalog.reload_catalogs()
    return name, partner


def start_pair(a: str, b: str, interaction_id: str) -> None:
    """Start a free pair scene with its live published pair order."""
    started = F.game_time().canonical()
    inter = dict(id=interaction_id, kind="run-pair", started_at_game=started,
                 members={"a": a, "b": b}, pose_key="run-pair",
                 anchor={"x": 2.0, "z": 5.0, "yaw": 0.0, "place_id": ""},
                 clip_duration_s=2.0, loop=True, loop_count=None)
    for name, role in ((a, "a"), (b, "b")):
        profile = F.C.get_character_profile(name)
        profile["interaction"] = dict(inter, role=role)
        assert F.C.save_character_profile(name, profile)
    assert PO.issue_active(inter, [a, b]) is not None


class FinaleEffectsSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a, cls.b = fixture()

    def setUp(self):
        S._finales.clear()
        F.W.set_world_frozen(False)

    def tearDown(self):
        S._finales.clear()
        F.W.set_world_frozen(False)
        IE.end_interaction(self.a, reason="ended")

    def test_a_normalises_sorts_and_rounds(self):
        got = mo.finale_effect(
            base_spec(
                axis=[0, 2, 0],
                pulses_s=[1.5004, 0.4, 0.8996],
                speed_m_s=2.2004,
                decay=0.8004,
                spread_deg=12.3456,
                size_m=0.0064,
                color="#F2EFE6",
                gloss=0.7996,
                stick_s=20.1234,
                run_m=0.0304,
            ),
            duration_s=4.0,
        )
        self.assertEqual(got, {
            "type": "droplets",
            "bone": "mixamorig:RightHand",
            "axis": [0.0, 1.0, 0.0],
            "pulses_s": [0.4, 0.9, 1.5],
            "count": 30,
            "speed_m_s": 2.2,
            "decay": 0.8,
            "spread_deg": 12.346,
            "size_m": 0.006,
            "color": "#f2efe6",
            "gloss": 0.8,
            "stick_s": 20.123,
            "run_m": 0.03,
        })
        # 3-4-5 right triangle -> exact 0.6, 0.0, 0.8; diagonal [1,1,1] -> 0.577.
        self.assertEqual(mo.finale_effect(base_spec(axis=[3, 0, 4]), duration_s=2.0)["axis"],
                         [0.6, 0.0, 0.8])
        self.assertEqual(mo.finale_effect(base_spec(axis=[1, 1, 1]), duration_s=2.0)["axis"],
                         [0.577, 0.577, 0.577])

    def test_b_validation_ranges_and_unknown_type(self):
        # Exact lower and upper bounds succeed.
        lo = mo.finale_effect(
            base_spec(bone="b", pulses_s=[0.0], count=1, speed_m_s=0.1, decay=0.3,
                      spread_deg=0.0, size_m=0.001, gloss=0.0, stick_s=1.0, run_m=0.0),
            duration_s=2.0,
        )
        self.assertEqual((lo["count"], lo["size_m"], lo["stick_s"]), (1, 0.001, 1.0))
        hi = mo.finale_effect(
            base_spec(bone="b" * 80, pulses_s=[round(i * 2.0 / 11, 3) for i in range(12)],
                      count=120, speed_m_s=8.0, decay=1.0, spread_deg=60.0, size_m=0.03,
                      gloss=1.0, stick_s=300.0, run_m=0.2),
            duration_s=2.0,
        )
        self.assertEqual((hi["count"], len(hi["pulses_s"]), hi["pulses_s"][-1]), (120, 12, 2.0))
        # A pulse past the finale's end is dropped, the effect stays valid.
        self.assertEqual(mo.finale_effect(base_spec(pulses_s=[0.4, 2.01]), duration_s=2.0)["pulses_s"], [0.4])

        for bad_spec in ("droplets", None, []):
            with self.assertRaises(ValueError, msg=f"spec={bad_spec!r}"):
                mo.finale_effect(bad_spec, duration_s=2.0)  # type: ignore[arg-type]
        for bad_dur in (-0.1, math.nan, math.inf):
            with self.assertRaises(ValueError, msg=f"duration_s={bad_dur!r}"):
                mo.finale_effect(base_spec(pulses_s=[0.0]), duration_s=bad_dur)

        cases = [
            ("unknown type", {"type": "sparks"}),
            ("empty type", {"type": ""}),
            ("none type", {"type": None}),
            ("bone empty", {"bone": ""}),
            ("bone blank", {"bone": "   "}),
            ("bone > 80", {"bone": "x" * 81}),
            ("bone non-str", {"bone": 42}),
            ("axis zero", {"axis": [0, 0, 0]}),
            ("axis len 2", {"axis": [1, 0]}),
            ("axis nan", {"axis": [1, 0, math.nan]}),
            ("axis bool", {"axis": [True, 0, 0]}),
            ("pulses empty", {"pulses_s": []}),
            ("pulses > 12", {"pulses_s": [0.1] * 13}),
            ("pulses < 0", {"pulses_s": [-0.01]}),
            ("no pulse within duration_s", {"pulses_s": [2.01, 2.5]}),
            ("pulses non-num", {"pulses_s": [0.4, "1.0"]}),
            ("count < 1", {"count": 0}),
            ("count > 120", {"count": 121}),
            ("count float", {"count": 30.5}),
            ("count bool", {"count": True}),
            ("speed_m_s < 0.1", {"speed_m_s": 0.09}),
            ("speed_m_s > 8", {"speed_m_s": 8.01}),
            ("decay < 0.3", {"decay": 0.29}),
            ("decay > 1", {"decay": 1.01}),
            ("spread_deg < 0", {"spread_deg": -0.01}),
            ("spread_deg > 60", {"spread_deg": 60.01}),
            ("size_m < 0.001", {"size_m": 0.0009}),
            ("size_m > 0.03", {"size_m": 0.031}),
            ("color no hash", {"color": "f2efe6"}),
            ("color short", {"color": "#fff"}),
            ("color bad hex", {"color": "#12345g"}),
            ("color non-str", {"color": 123}),
            ("gloss < 0", {"gloss": -0.01}),
            ("gloss > 1", {"gloss": 1.01}),
            ("stick_s < 1", {"stick_s": 0.99}),
            ("stick_s > 300", {"stick_s": 300.1}),
            ("run_m < 0", {"run_m": -0.01}),
            ("run_m > 0.2", {"run_m": 0.201}),
        ]
        for label, patch_fields in cases:
            with self.subTest(label=label):
                with self.assertRaises(ValueError, msg=label):
                    mo.finale_effect(base_spec(**patch_fields), duration_s=2.0)

    def test_c_begin_finale_keeps_valid_drops_invalid_with_warning(self):
        a, b = self.a, self.b
        scene_id = "scene-fx-1"
        start_pair(a, b, scene_id)
        # clip_s = 1.2 * 3 = 3.6; tempo = 0.5 -> real duration_s = 7.2 s.
        valid = base_spec(axis=[0, 2, 0], pulses_s=[5.0, 0.4])
        invalid = base_spec(count=999)
        expected = mo.finale_effect(valid, duration_s=7.2)
        self.assertEqual(expected["axis"], [0.0, 1.0, 0.0])
        self.assertEqual(expected["pulses_s"], [0.4, 5.0])

        with clock(0), self.assertLogs(S.logger, level="WARNING") as captured:
            res = S.begin_finale(scene_id, a, tempo=0.5, effects=[valid, invalid])
        self.assertEqual(res, dict(ok=True, reason=""))
        self.assertEqual(len(captured.records), 1)
        self.assertIn("count", captured.records[0].getMessage())

        order = mo.index_get(a) or {}
        entry = ((order.get("scene") or {}).get("finales") or {}).get(a) or {}
        self.assertEqual(entry.get("duration_s"), 7.2)
        self.assertEqual(entry.get("effects"), [expected])

        blob_order = (F.C.get_character_profile(b).get("interaction") or {}).get("order") or {}
        blob_entry = ((blob_order.get("scene") or {}).get("finales") or {}).get(a) or {}
        self.assertEqual(blob_entry.get("effects"), [expected])

        with clock(0.4):
            live = S.finale_for(a) or {}
            self.assertEqual(live.get("effects"), [expected])

    def test_d_without_effects_entry_has_empty_list(self):
        a, b = self.a, self.b
        self.assertEqual(mo.finale_entry("fin-plain", "fin-pair")["effects"], [])

        scene_id = "scene-fx-2"
        start_pair(a, b, scene_id)
        with clock(0):
            self.assertEqual(S.begin_finale(scene_id, b, tempo=1.0), dict(ok=True, reason=""))
        order = mo.index_get(a) or {}
        entry = ((order.get("scene") or {}).get("finales") or {}).get(b) or {}
        self.assertEqual(entry.get("effects"), [])
        with clock(0.2):
            live = S.finale_for(b) or {}
            self.assertEqual(live.get("effects"), [])


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromTestCase(FinaleEffectsSmoke)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
