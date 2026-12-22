#!/usr/bin/env python3
"""Smoke checks for the local humanoid template-fit rigger backend (P4 of Template-Fit).

Usage:
    ./.venv/bin/python scripts/smoke_template_fit_backend.py

Verifies:
  1. Registration, schema & config bridge: ``local_template_fit`` is registered
     in ``BACKEND_REGISTRY``, requires no URL, bridges ``template_id`` (default
     ``hm08_anny_frozen``), and exposes English settings fields in ``config_schema``.
  2. Occasion eligibility: selectable ONLY for ``rig_humanoid`` (rejected for
     ``rig_creature``, ``mesh_humanoid``, ``mesh_creature``, ``mesh_object``,
     ``photo``, and every other catalog occasion in ``backend_fits`` and
     ``admin_settings._validate_image_routing``).
  3. Height & failure semantics: missing or invalid character ``height`` (cm)
     is rejected with a clear error (no guessing); non-humanoid meshes and
     template/bake failures advance the ``rig_humanoid`` routing chain to the
     next entry without silent unvalidated output.
  4. End-to-end synthetic run through ``ImageService.generate_rig`` on a real
     single-slot backend channel (no nested channel submission): fits + bakes
     the scaled & shifted ``hm08_anny_frozen`` target at character profile
     ``height = 175`` cm, delivers a GLB passing ``validate_glb`` (``mixamo``,
     52 joints) and ``rig_frames_preserved``, and populates model sidecar meta
     with ``template_id``, ``template_version``, ``topology_id``, p95 deviation,
     volumes, and runtime timing.
  5. Derailed-fit gates, on hand-made results. A body with every limb segment 0.200 m on both sides, no
     crossing and p95 3.0 mm passes. The live defect passes no gate it should fail: a left forearm of
     0.182 m against 0.200 m is a ratio of 0.91 < 1/1.05 = 0.952; 83 crossing hand triangles are above 10;
     p95 6.1 mm is above 6.0 mm. A 4 % side difference (0.208 / 0.200 = 1.04 < 1.05) still passes.
     The fit runs through ``refit_pool.run``, never directly on the caller's thread.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import threading
from typing import Any, Dict, List
from unittest.mock import patch

import numpy as np
from PIL import Image

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

_STORAGE_TMP = tempfile.mkdtemp(prefix="smoke-tpl-fit-be-storage-")
_INSTANCE_TMP = tempfile.mkdtemp(prefix="smoke-tpl-fit-be-instance-")
_CLIPS_TMP = tempfile.mkdtemp(prefix="smoke-tpl-fit-be-clips-")
_POSES_TMP = tempfile.mkdtemp(prefix="smoke-tpl-fit-be-poses-")
os.environ["STORAGE_DIR"] = _STORAGE_TMP
os.environ["INSTANCE_DIR"] = _INSTANCE_TMP
os.environ["ANIMATION_CLIPS_DIR"] = _CLIPS_TMP
os.environ["ANIMATION_POSE_GALLERY_DIR"] = _POSES_TMP

from app.core import paths  # noqa: E402

paths.init(_STORAGE_TMP)
paths.init_instance(_INSTANCE_TMP)

from app.core import body_templates as bt  # noqa: E402
from app.core import config, db, fit_kernels, glb_mesh, model3d, model_validate, refit_pool  # noqa: E402
from app.core.model_store import read_sidecar  # noqa: E402
from app.core.rig_contract import BASE_JOINT_NAMES  # noqa: E402
from app.core.template_fit.bake import build_template_rig_reference_glb  # noqa: E402
from app.imagegen import routing  # noqa: E402
from app.imagegen.backends.local_template_fit import LocalTemplateFitBackend  # noqa: E402
from app.imagegen.base import BackendFailedError, BackendNotApplicableError, ImageBackend  # noqa: E402
from app.imagegen.occasions import backend_fits, occasion_ids  # noqa: E402
from app.imagegen.registry import BACKEND_REGISTRY  # noqa: E402
from app.imagegen.selection import BackendPool  # noqa: E402
from app.imagegen.service import ImageService  # noqa: E402
from app.models.character import save_character_profile  # noqa: E402
from app.routes import admin_settings as adm  # noqa: E402

fit_kernels.set_threads(refit_pool.fit_threads_for(1))

EXPECTED_TOPOLOGY_ID = "21f637efc61a162811aab047301979a0dc459a05f52224effe990973814478cf"
FAILURES: List[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    status = "PASS" if ok else "FAIL"
    suffix = f" — {detail}" if detail else ""
    print(f"  {status} {label}{suffix}")
    if not ok:
        FAILURES.append(f"{label}: {detail}" if detail else label)


def _procedural_png_bytes(res: int = 128) -> bytes:
    ys, xs = np.meshgrid(np.linspace(0.0, 1.0, res), np.linspace(0.0, 1.0, res), indexing="ij")
    rgb = np.stack(
        [
            0.55 + 0.30 * xs,
            0.42 + 0.25 * ys,
            0.35 + 0.20 * (1.0 - 0.5 * (xs + ys)),
        ],
        axis=-1,
    )
    img_u8 = np.clip(np.round(rgb * 255.0), 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(img_u8, mode="RGB").save(buf, format="PNG")
    return buf.getvalue()


def _build_synthetic_target_glb(tpl_arrays: dict, out_path: Path, s_raw: float, t_raw: np.ndarray) -> None:
    """Export transformed template mesh with a procedural UV gradient PNG as an unrigged GLB."""
    v0 = np.asarray(tpl_arrays["V0"], dtype=np.float64)
    f_tris = np.asarray(tpl_arrays["F"], dtype=np.int64)
    fl_tris = np.asarray(tpl_arrays["FL"], dtype=np.int64)
    uv_loops = np.asarray(tpl_arrays["UV"], dtype=np.float64)

    v_zup = s_raw * v0 + t_raw[None, :]
    v_gltf = np.column_stack([v_zup[:, 0], v_zup[:, 2], -v_zup[:, 1]])

    f_flat = f_tris.ravel()
    uv_flat = uv_loops[fl_tris.ravel()]
    uv_q = np.round(uv_flat * 1e6).astype(np.int64)
    keys = np.column_stack([f_flat, uv_q])
    _, first_idx, inv = np.unique(keys, axis=0, return_index=True, return_inverse=True)

    pos_split = v_gltf[f_flat[first_idx]]
    uv_split = uv_flat[first_idx]
    faces_split = inv.reshape(-1, 3)

    material = {
        "name": "SyntheticSkin",
        "pbrMetallicRoughness": {
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "roughnessFactor": 0.65,
            "metallicFactor": 0.0,
        },
    }
    blob = glb_mesh.static_glb(
        pos_split,
        faces_split,
        uv_split,
        image=_procedural_png_bytes(256),
        mime="image/png",
        material=material,
        name="SyntheticTarget",
    )
    out_path.write_bytes(blob)


def _build_isotropic_sphere_glb(out_path: Path, n_lat: int = 28, n_lon: int = 36) -> None:
    """Build a >500-vertex closed UV sphere GLB (isotropic non-humanoid target)."""
    verts = []
    uvs = []
    for i in range(n_lat + 1):
        v = i / n_lat
        theta = np.pi * v
        for j in range(n_lon + 1):
            u = j / n_lon
            phi = 2.0 * np.pi * u
            x = np.sin(theta) * np.cos(phi)
            y = np.cos(theta)
            z = np.sin(theta) * np.sin(phi)
            verts.append([x, y, z])
            uvs.append([u, v])
    faces = []
    stride = n_lon + 1
    for i in range(n_lat):
        for j in range(n_lon):
            a = i * stride + j
            b = a + 1
            c = a + stride
            d = c + 1
            if i != 0:
                faces.append([a, c, b])
            if i != n_lat - 1:
                faces.append([b, c, d])
    blob = glb_mesh.static_glb(
        np.asarray(verts, dtype=np.float64),
        np.asarray(faces, dtype=np.int64),
        np.asarray(uvs, dtype=np.float64),
        image=_procedural_png_bytes(64),
        mime="image/png",
        name="NonHumanoidSphere",
    )
    out_path.write_bytes(blob)


def _minimal_rigged_mixamo_glb() -> bytes:
    png = _procedural_png_bytes(16)
    doc = {
        "asset": {"version": "2.0"},
        "meshes": [{"primitives": [{"material": 0}]}],
        "buffers": [{"byteLength": len(png)}],
        "bufferViews": [{"byteOffset": 0, "byteLength": len(png)}],
        "images": [{"bufferView": 0, "mimeType": "image/png"}],
        "textures": [{"source": 0}],
        "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
        "nodes": [{"name": n} for n in BASE_JOINT_NAMES],
        "skins": [{"joints": list(range(52))}],
    }
    raw = json.dumps(doc).encode("utf-8")
    raw += b" " * (-len(raw) % 4)
    png_pad = png + b"\0" * (-len(png) % 4)
    body = struct.pack("<II", len(raw), 0x4E4F534A) + raw + struct.pack("<II", len(png_pad), 0x004E4942) + png_pad
    return b"glTF" + struct.pack("<II", 2, len(body) + 12) + body


class _FallbackMiaStub(ImageBackend):
    MEDIA_TYPE = "mesh"

    def __init__(self, name: str = "mia-fallback"):
        super().__init__(name, "http://fake-mia", 1, "fake_mia", "SMOKE_MIA_")
        self.category = "mesh2rig"
        self.instance_enabled = True
        self._available = True
        self.calls: List[Dict[str, Any]] = []
        self._result = threading.local()

    def check_availability(self):
        return self.available

    @property
    def last_result_files(self):
        return getattr(self._result, "files", [])

    @property
    def last_result_rig(self):
        return "mixamo"

    @property
    def last_result_meta(self):
        return {}

    def _generate(self, prompt, negative_prompt, params):
        self.calls.append(dict(params))
        self._result.files = [
            {"name": "mia_rigged.glb", "mime": "model/gltf-binary", "kind": "model"}
        ]
        return [_minimal_rigged_mixamo_glb()]


def _make_test_service(*backends: ImageBackend):
    svc = object.__new__(ImageService)
    svc._pool = BackendPool(list(backends))
    svc.enabled = True
    svc._defaults = {}
    return svc


def check_registration_and_occasions() -> None:
    print("\n(1) Registration, config schema, env bridge & occasion eligibility")
    check(
        "BACKEND_REGISTRY registers local_template_fit",
        BACKEND_REGISTRY.get("local_template_fit") is LocalTemplateFitBackend,
    )
    check(
        "LocalTemplateFitBackend class attributes match local mesh2rig contract",
        LocalTemplateFitBackend.REQUIRES_URL is False
        and LocalTemplateFitBackend.MEDIA_TYPE == "mesh"
        and LocalTemplateFitBackend.ALLOWED_OCCASIONS == ("rig_humanoid",),
    )

    from app.core.config_schema import get_schema

    fields = get_schema()["image_generation"]["sub_arrays"]["backends"]["fields"]
    check(
        "config_schema exposes local_template_fit in api_type.choices and template_id field",
        "local_template_fit" in fields["api_type"]["choices"]
        and "local_template_fit" in fields["api_url"]["not_applicable_for"]
        and fields["template_id"]["default"] == "hm08_anny_frozen"
        and fields["template_id"]["applicable_for"] == ["local_template_fit"]
        and "local_template_fit" in fields["timeout"]["applicable_for"]
        and "local_template_fit" in fields["max_wait"]["applicable_for"]
        and fields["timeout"]["min_by_api_type"]["local_template_fit"] == 60
        and fields["timeout"]["min_by_api_type"]["local_quadruped_rig"] == 40,
    )

    env_map = config._build_env_map(
        {
            "image_generation": {
                "backends": [
                    {
                        "name": "local_template_fit",
                        "api_type": "local_template_fit",
                        "category": "mesh2rig",
                        "template_id": "custom_tpl_v1",
                    }
                ]
            }
        }
    )
    check(
        "config._build_env_map bridges template_id -> SKILL_IMAGEGEN_1_TEMPLATE_ID",
        env_map.get("SKILL_IMAGEGEN_1_TEMPLATE_ID") == "custom_tpl_v1",
        str(env_map.get("SKILL_IMAGEGEN_1_TEMPLATE_ID")),
    )

    os.environ.pop("SMOKE_TPL_DEFAULT_TEMPLATE_ID", None)
    be_default = LocalTemplateFitBackend("local_template_fit", "", 0, "SMOKE_TPL_DEFAULT_")
    os.environ["SMOKE_TPL_CUSTOM_TEMPLATE_ID"] = "custom_tpl_v2"
    try:
        be_custom = LocalTemplateFitBackend("local_template_fit_custom", "", 0, "SMOKE_TPL_CUSTOM_")
    finally:
        os.environ.pop("SMOKE_TPL_CUSTOM_TEMPLATE_ID", None)

    check(
        "template_id defaults to hm08_anny_frozen and honors TEMPLATE_ID env config",
        be_default.template_id == "hm08_anny_frozen"
        and be_custom.template_id == "custom_tpl_v2"
        and be_default.category == "mesh2rig"
        and be_default.last_result_rig == "mixamo",
    )

    live_kind = routing.describe_backend(be_default)
    cfg_kind = routing.describe_config_backend(
        {"name": "local_template_fit", "api_type": "local_template_fit"}
    )
    fitting_live = [oid for oid in occasion_ids() if backend_fits(oid, live_kind)]
    fitting_cfg = [oid for oid in occasion_ids() if backend_fits(oid, cfg_kind)]
    check(
        "selectable ONLY for rig_humanoid across all catalog occasions (live & config)",
        fitting_live == ["rig_humanoid"] and fitting_cfg == ["rig_humanoid"],
        f"live={fitting_live}, cfg={fitting_cfg}",
    )

    cfg_backends = [{"name": "local_template_fit", "api_type": "local_template_fit", "category": "mesh2rig"}]
    ok_err, ok_warn = adm._validate_image_routing(
        {"backends": cfg_backends, "routing": {"rig_humanoid": ["local_template_fit"]}}
    )
    bad_creature_err, _ = adm._validate_image_routing(
        {"backends": cfg_backends, "routing": {"rig_creature": ["local_template_fit"]}}
    )
    bad_mesh_err, _ = adm._validate_image_routing(
        {"backends": cfg_backends, "routing": {"mesh_humanoid": ["local_template_fit"]}}
    )
    check(
        "admin routing validator accepts rig_humanoid and rejects rig_creature / mesh_humanoid",
        ok_err == ""
        and ok_warn == []
        and "wrong kind" in bad_creature_err
        and "wrong kind" in bad_mesh_err,
        f"creature={bad_creature_err!r}, mesh={bad_mesh_err!r}",
    )


def check_height_and_synthetic_run() -> None:
    print("\n(2) Missing/invalid height rejection, chain fallback & synthetic end-to-end rig")
    db.init_schema()
    tpl = bt.get_template("hm08_anny_frozen")
    check("hm08_anny_frozen body template resolves", tpl is not None)
    if tpl is None:
        return
    tpl_arrays = bt.load_arrays(tpl)

    work_dir = Path(tempfile.mkdtemp(prefix="smoke-tpl-fit-be-work-"))
    executor = ThreadPoolExecutor(max_workers=1)
    active_slot = threading.Lock()
    channel_events: List[str] = []

    def single_slot_channel(b, fn, **kwargs):
        def run_in_worker():
            if not active_slot.acquire(blocking=False):
                raise AssertionError("nested or overlapping channel submission detected")
            channel_events.append(f"start:{b.name}")
            try:
                return fn()
            finally:
                channel_events.append(f"end:{b.name}")
                active_slot.release()

        return executor.submit(run_in_worker).result()

    try:
        synth_glb = work_dir / "synthetic_unrigged.glb"
        _build_synthetic_target_glb(
            tpl_arrays,
            synth_glb,
            s_raw=2.4,
            t_raw=np.array([0.35, -0.42, 0.18], dtype=np.float64),
        )
        sphere_glb = work_dir / "sphere_unrigged.glb"
        _build_isotropic_sphere_glb(sphere_glb)

        assert save_character_profile(
            "noheight",
            {"name": "noheight", "template": "human"},
            create_new=True,
        )
        assert save_character_profile(
            "badheight",
            {"name": "badheight", "template": "human", "height": "5"},
            create_new=True,
        )
        assert save_character_profile(
            "kira",
            {"name": "kira", "template": "human", "height": 175},
            create_new=True,
        )

        local_be = LocalTemplateFitBackend("local_template_fit", "", 0, "SMOKE_TPL_RUN_")
        local_be._available = True
        mia_be = _FallbackMiaStub("mia-fallback")
        svc = _make_test_service(local_be, mia_be)

        rules: Dict[str, List[str]] = {"rig_humanoid": ["local_template_fit"]}
        with (
            patch("app.core.glb_delivery.delivery_path", side_effect=lambda p, **kw: p),
            patch.object(routing, "_rules", side_effect=lambda occ: list(rules.get(occ, []))),
            patch.object(svc, "run_on_backend_channel", side_effect=single_slot_channel),
        ):
            # Explicit pick on rig_creature ('generic') must be rejected
            wrong_occ = svc.generate_rig(
                str(synth_glb),
                str(work_dir / "wrong_occ.fbx"),
                "generic",
                backend_glob="local_template_fit",
                character_name="kira",
            )
            check(
                "generate_rig refuses local_template_fit for generic/rig_creature",
                wrong_occ.get("ok") is False and "wrong category" in str(wrong_occ.get("error") or ""),
                str(wrong_occ),
            )

            # Missing character height (no character_name and no height option)
            missing_err = ""
            try:
                svc.generate_rig(str(synth_glb), str(work_dir / "no_char.glb"), "mixamo")
            except BackendNotApplicableError as exc:
                missing_err = str(exc)
            check(
                "missing character_name / height raises clear BackendNotApplicableError",
                "height" in missing_err.lower() and not (work_dir / "no_char.glb").exists(),
                missing_err,
            )

            # Character profile without height field
            no_profile_h_err = ""
            try:
                svc.generate_rig(
                    str(synth_glb),
                    str(work_dir / "no_profile_h.glb"),
                    "mixamo",
                    character_name="noheight",
                )
            except BackendNotApplicableError as exc:
                no_profile_h_err = str(exc)
            check(
                "character profile without height raises clear error and writes no output",
                "height" in no_profile_h_err.lower()
                and "noheight" in no_profile_h_err
                and not (work_dir / "no_profile_h.glb").exists(),
                no_profile_h_err,
            )

            # Character profile with out-of-range height (5 cm)
            bad_h_err = ""
            try:
                svc.generate_rig(
                    str(synth_glb),
                    str(work_dir / "bad_h.glb"),
                    "mixamo",
                    character_name="badheight",
                )
            except BackendNotApplicableError as exc:
                bad_h_err = str(exc)
            check(
                "out-of-range character height (5 cm) raises clear error",
                "height" in bad_h_err.lower()
                and "20–300 cm" in bad_h_err
                and not (work_dir / "bad_h.glb").exists(),
                bad_h_err,
            )

            # Non-humanoid target (isotropic sphere) falls through to next rig_humanoid entry without cooldown
            rules["rig_humanoid"] = ["local_template_fit", "mia-fallback"]
            mia_be.calls.clear()
            fallback_res = svc.generate_rig(
                str(sphere_glb),
                str(work_dir / "sphere_fallback.glb"),
                "mixamo",
                character_name="kira",
            )
            check(
                "non-humanoid mesh rejection advances rig_humanoid chain to next entry without cooldown",
                fallback_res.get("ok") is True
                and fallback_res.get("backend") == "mia-fallback"
                and len(mia_be.calls) == 1
                and local_be.available is True
                and not local_be.in_cooldown(),
                f"backend={fallback_res.get('backend')}, available={local_be.available}",
            )

            # Broken template_id raises real failure -> cooldown + chain fallback to next rig_humanoid entry
            bad_tpl_be = LocalTemplateFitBackend("local_template_fit_bad", "", 0, "SMOKE_TPL_BAD_")
            bad_tpl_be.template_id = "nonexistent_template_pkg"
            bad_tpl_be._available = True
            svc_bad = _make_test_service(bad_tpl_be, mia_be)
            rules["rig_humanoid"] = ["local_template_fit_bad", "mia-fallback"]
            mia_be.calls.clear()
            with patch.object(svc_bad, "run_on_backend_channel", side_effect=single_slot_channel):
                bad_fb = svc_bad.generate_rig(
                    str(synth_glb),
                    str(work_dir / "bad_tpl_fallback.glb"),
                    "mixamo",
                    character_name="kira",
                )
            check(
                "backend defect (missing template_id) cools backend down and falls back to next rig_humanoid entry",
                bad_fb.get("ok") is True
                and bad_fb.get("backend") == "mia-fallback"
                and bad_fb.get("fallback_from", {}).get("intended_spec") == "local_template_fit_bad"
                and bad_tpl_be.in_cooldown(),
                str(bad_fb.get("fallback_from")),
            )

            # Real synthetic end-to-end run on local_template_fit
            print("\n(3) Synthetic target end-to-end run on local_template_fit (height=175 cm)")
            rules["rig_humanoid"] = ["local_template_fit", "mia-fallback"]
            mia_be.calls.clear()
            channel_events.clear()
            rigged_out = work_dir / "kira_rigged.glb"
            res = svc.generate_rig(
                str(synth_glb),
                str(rigged_out),
                "mixamo",
                character_name="kira",
                rig_options=model3d._character_rig_options("kira", "base5a17e001"),
            )
            check(
                "generate_rig succeeds on local_template_fit in one non-nested channel slot",
                res.get("ok") is True
                and res.get("backend") == "local_template_fit"
                and res.get("rig") == "mixamo"
                and len(mia_be.calls) == 0
                and channel_events == ["start:local_template_fit", "end:local_template_fit"]
                and rigged_out.is_file(),
                f"events={channel_events}, path={res.get('path')}",
            )

            if rigged_out.is_file():
                glb_bytes = rigged_out.read_bytes()
                val = model_validate.validate_glb(glb_bytes)
                check(
                    "delivered GLB passes validate_glb (ok=True, rig='mixamo', joint_count=52, no errors)",
                    val.get("ok") is True
                    and val.get("rig") == "mixamo"
                    and val.get("joint_count") == 52
                    and not val.get("errors"),
                    f"rig={val.get('rig')}, joints={val.get('joint_count')}, errors={val.get('errors')}",
                )

                ref_glb = build_template_rig_reference_glb(tpl_arrays)
                rfp = model_validate.rig_frames_preserved(ref_glb, glb_bytes, tol_deg=0.05)
                check(
                    "delivered GLB passes rig_frames_preserved(tol_deg=0.05)",
                    rfp.get("ok") is True and not rfp.get("errors"),
                    str(rfp),
                )

            meta = res.get("meta") or {}
            vols = meta.get("volumes_liters") or {}
            timing = meta.get("timing_s") or {}
            check(
                "result meta contains template_id, template_version, topology_id, p95, volume, and runtime",
                meta.get("template_id") == "hm08_anny_frozen"
                and meta.get("template_version") == "b1g.3"
                and meta.get("topology_id") == EXPECTED_TOPOLOGY_ID
                and meta.get("height_m") == 1.75
                and float(meta.get("tgt_to_fit_p95_mm", 999.0)) < 1.0
                and float(meta.get("fit_to_tgt_p95_mm", 999.0)) < 1.0
                and 0.985 <= float(vols.get("ratio_rest_over_target", 0.0)) <= 1.015
                and float(timing.get("fit_body_total_s", 0.0)) > 0.0
                and float(timing.get("bake_s", 0.0)) > 0.0
                and float(timing.get("total_s", 0.0)) > 0.0,
                f"tpl={meta.get('template_id')}@{meta.get('template_version')}, "
                f"topo={str(meta.get('topology_id'))[:16]}..., "
                f"p95=({meta.get('tgt_to_fit_p95_mm')}, {meta.get('fit_to_tgt_p95_mm')}) mm, "
                f"total_s={timing.get('total_s')}",
            )

            # Verify model3d sidecar meta mapping (_rig_result_validation_meta + _auto_normalize guard)
            sidecar_fragment = model3d._rig_result_validation_meta(res)
            dummy_meta: Dict[str, Any] = {"rig": "mixamo", **sidecar_fragment}
            model3d._auto_normalize("kira", rigged_out, dummy_meta)
            check(
                "model3d sidecar carries top-level topology_id/template_id/template_version and rig_metrics, and skips MIA normalize",
                dummy_meta.get("template_id") == "hm08_anny_frozen"
                and dummy_meta.get("template_version") == "b1g.3"
                and dummy_meta.get("topology_id") == EXPECTED_TOPOLOGY_ID
                and (dummy_meta.get("rig_metrics") or {}).get("topology_id") == EXPECTED_TOPOLOGY_ID
                and (dummy_meta.get("blender") or {}).get("height_basis") == "template_fit"
                and set((dummy_meta.get("blender") or {}).get("steps") or []) >= {"normalize", "limb_weights", "hands"},
                str(dummy_meta.get("blender")),
            )

            # Verify published sidecar on disk via model3d.rerig_model with pre-populated retained source
            m3d_dir = model3d.get_model3d_dir("kira")
            (m3d_dir / "unrigged").mkdir(parents=True, exist_ok=True)
            retained = m3d_dir / "unrigged" / "base5a17e001.glb"
            retained.write_bytes(synth_glb.read_bytes())
            (retained.with_suffix(".json")).write_text(
                json.dumps({"rig": "none", "signature": "base5a17e001", "base": True}),
                encoding="utf-8",
            )
            with (
                patch("app.imagegen.service.get_image_service", return_value=svc),
                patch.object(model3d, "_auto_retexture", return_value=None),
                patch.object(model3d, "_auto_extension_rig", return_value={"ok": True}),
                patch.object(model3d, "_attach_measurement", return_value=None),
                patch.object(model3d, "request_lod", return_value=None),
                # Reuse the already-baked GLB on rerig so Blender isn't run a second 4096^2 bake unnecessarily
                patch.object(
                    svc,
                    "generate_rig",
                    side_effect=lambda mesh_path, output_path, rig, **kw: (
                        Path(output_path).parent.mkdir(parents=True, exist_ok=True),
                        Path(output_path).write_bytes(rigged_out.read_bytes()),
                        {**res, "path": str(output_path)},
                    )[-1],
                ),
            ):
                rerigged = model3d.rerig_model("kira", "base5a17e001")
            stored_sidecar = read_sidecar(m3d_dir / "base5a17e001.glb")
            check(
                "published model3d sidecar JSON on disk records topology_id, template_version, and rig_metrics",
                rerigged.get("ok") is True
                and stored_sidecar.get("topology_id") == EXPECTED_TOPOLOGY_ID
                and stored_sidecar.get("template_id") == "hm08_anny_frozen"
                and stored_sidecar.get("template_version") == "b1g.3"
                and (stored_sidecar.get("rig_metrics") or {}).get("topology_id") == EXPECTED_TOPOLOGY_ID,
                f"ok={rerigged.get('ok')}, keys={sorted(stored_sidecar.keys())}",
            )
    finally:
        executor.shutdown(wait=True)
        shutil.rmtree(work_dir, ignore_errors=True)


def check_derailed_gates() -> None:
    print("\n(5) Derailed-fit gates and the pool path")
    from types import SimpleNamespace

    from app.core.template_fit import api as fit_api
    names = [f"mixamorig:{side}{bone}" for side in ("Left", "Right")
             for bone in ("Arm", "ForeArm", "Hand", "UpLeg", "Leg", "Foot")]

    def result(left_forearm: float = 0.2, **over) -> SimpleNamespace:
        joints = []
        for sign, forearm in ((1.0, left_forearm), (-1.0, 0.2)):
            joints += [[sign * 0.2, 0, 1.4], [sign * 0.4, 0, 1.4], [sign * (0.4 + forearm), 0, 1.4],
                       [sign * 0.1, 0, 0.5], [sign * 0.1, 0, 0.3], [sign * 0.1, 0, 0.1]]
        metrics = {"fit_to_tgt_p95_mm": 3.0, "tgt_to_fit_p95_mm": 1.0, "flips_rest_tpose_pct": 0.0,
                   "volumes_liters": {"target_l": 60.0, "fit_posed_l": 60.0, "fit_rest_l": 60.0,
                                      "ratio_posed_over_target": 1.0},
                   "self_intersections": {"si_tris_hands_rest": 0, "si_tris_head_rest": 0}}
        metrics.update(over)
        return SimpleNamespace(height_m=1.7, bone_names=names, joints=np.array(joints, float), metrics=metrics)

    backend = LocalTemplateFitBackend("local_template_fit", "", 0, "SMOKE_TPL_GATE_")

    def refusal(res) -> str:
        try:
            backend._check_fit_quality(res)
        except BackendNotApplicableError as exc:
            return str(exc)
        return ""

    check("a symmetric clean fit passes", refusal(result()) == "", refusal(result()))
    check("a 4 % side difference passes", refusal(result(left_forearm=0.208)) == "")
    check("forearm ratio 0.91 is refused", "forearm" in refusal(result(left_forearm=0.182)))
    check("83 crossing hand triangles are refused",
          "hands" in refusal(result(self_intersections={"si_tris_hands_rest": 83, "si_tris_head_rest": 0})))
    check("fit->target p95 6.1 mm is refused", "fit_to_tgt_p95" in refusal(result(fit_to_tgt_p95_mm=6.1)))

    # A rejected first rigger is named with its reason: run_routed -> route_meta -> the overview's rig row.
    from app.core import model_overview
    first, second = _FallbackMiaStub("fit-first"), _FallbackMiaStub("mia-second")

    def render(b):
        if b is first:
            raise BackendNotApplicableError(b, "derailed")
        return "rig"

    def resolve(occasion, *, not_applicable=None, **_kw):
        chosen, position = (second, 2) if not_applicable else (first, 1)
        return routing.Route(occasion, chosen, position, chosen.name, first.name, 1)

    with patch.object(routing, "resolve_image_route", side_effect=resolve):
        _out, route = routing.run_routed("rig_humanoid", render)
        _out, clean = routing.run_routed("rig_humanoid", lambda b: "rig")
    meta = routing.route_meta(route)
    check("a rejected rigger and its reason are in the route meta, a clean run has no such key",
          meta.get("passed_over") == {"fit-first": "derailed"} and "passed_over" not in routing.route_meta(clean),
          str(meta))
    row = model_overview._rig_step({"rig": "mixamo", "rig_backend": "mia-second", "rig_route_meta": meta})
    check("the overview's rig row warns and names the reason",
          row.get("status") == model_overview.WARNING and "fit-first did not deliver: derailed" in str(row), str(row))
    check("a job gets at least 900 s", backend.timeout >= 900 and backend.max_wait >= 900)
    for part, ok_mm, bad_mm in (("left hand", 6.4, 10.2), ("right thigh", 1.5, 4.5), ("left foot", 10.1, 16.0)):
        check(f"{part}: p95 {ok_mm} mm passes, {bad_mm} mm is refused by name",
              refusal(result(region_p95_mm={part: ok_mm})) == ""
              and part in refusal(result(region_p95_mm={part: bad_mm})))
    crossed = {"si_tris_hands_rest": 0, "si_tris_head_rest": 0, "si_tris_rest": 81}
    check("81 crossing triangles on the body are refused", "on the body" in refusal(result(self_intersections=crossed)))
    from app.imagegen.backends.local_template_fit import CLOTHED_REASON
    with tempfile.NamedTemporaryFile(suffix=".glb") as src:
        try:
            backend._generate("", "", {"source_model_path": src.name, "rig_options": {"clothed": True}})
            refused = ""
        except BackendNotApplicableError as exc:
            refused = exc.reason
    check("a mesh in clothes is refused before the fit", refused == CLOTHED_REASON, refused)
    # Cancelled while the fit ran: the job ends as cancelled and the bake never starts.
    from app.core.template_fit import bake as fit_bake
    from app.imagegen.base import CANCEL_SCOPE, CancelScope, GenerationCancelled
    scope, baked, cancelled = CancelScope(), [], False
    token = CANCEL_SCOPE.set(scope)
    try:
        with tempfile.NamedTemporaryFile(suffix=".glb") as src, \
                patch.object(fit_api, "fit_body_pooled", side_effect=lambda *a, **k: scope.cancel() or result()), \
                patch.object(fit_bake, "bake_body", side_effect=lambda *a, **k: baked.append(1)):
            backend._generate("", "", {"source_model_path": src.name, "height_m": 1.7})
    except GenerationCancelled:
        cancelled = True
    finally:
        CANCEL_SCOPE.reset(token)
    check("a cancel during the fit stops the job before the bake", cancelled and not baked)
    quiet = model_overview._rig_step({"rig": "mixamo", "rig_backend": "mia-second",
                                      "rig_route_meta": {"passed_over": {"fit-first": CLOTHED_REASON}}})
    check("the overview does not warn about it", quiet.get("status") == model_overview.DONE, str(quiet))
    aged = model_overview._rig_step({"rig": "mixamo", "template_id": "hm08_anny_frozen", "template_version": "b1g.1"})
    check("a body on an older template version warns", aged.get("status") == model_overview.WARNING
          and "b1g.1" in str(aged), str(aged))
    public = routing._public_reason("failed at http://10.1.2.3:8080/x for /home/demo/a.glb 10.1.2.3\nTraceback")
    check("a stored reason carries no address, path or second line",
          not any(s in public for s in ("10.1.2.3", "/home", "Traceback")) and public.startswith("failed at"), public)

    calls: List[Any] = []
    with patch.object(refit_pool, "run", side_effect=lambda fn, *a, **k: calls.append((fn, a)) or "fit"):
        out = fit_api.fit_body_pooled(Path("body.glb"), 1.7)
    check("fit_body_pooled hands the job to refit_pool.run",
          out == "fit" and calls[0][0] is fit_api._fit_job and calls[0][1][:2] == ("body.glb", 1.7), str(calls))


def check_covered_variant_keeps_template() -> None:
    """The covered variant is built from the same body, so its build must see the template (else its chest region
    falls back to the surface measurement) and must want the same outline source as the base body."""
    print("\n(6) The covered variant knows the template")
    from app.core import extension_rig
    groups = [{"id": "pair", "op": "pair_protrusion", "chains": []},
              {"id": "bare", "op": "pair_tip", "chains": [], "exposed_only": True}]
    seen: Dict[str, Any] = {}

    def build(_name, path, meta, *, force=False):
        seen.update(meta)
        meta["extension_rig"] = {"status": "applied"}
        return {"ok": True}

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "base5a17e001.glb"
        (Path(tmp) / "prerig").mkdir()
        for p in (path, Path(tmp) / "prerig" / path.name):
            p.write_bytes(b"glTF")
        meta = {"rig": "mixamo", "base": True, "template_id": "hm08_anny_frozen", "template_version": "b1g.3",
                "rig_metrics": {"template_id": "hm08_anny_frozen"}}
        with patch.object(extension_rig, "rig_groups_for", return_value=groups), \
                patch.object(model3d, "_extension_rig_once", side_effect=build):
            built = model3d._auto_covered_variant("kira", path, meta, force=True)
    wanted = model3d._extension_groups_for(seen, groups)
    check("its build gets the template id and only the kept group, marked with the template",
          built and seen.get("template_id") == "hm08_anny_frozen"
          and [(g["id"], bool(g.get("template_source"))) for g in wanted] == [("pair", True)], str(wanted))


def main() -> int:
    check_registration_and_occasions()
    check_derailed_gates()
    check_covered_variant_keeps_template()
    check_height_and_synthetic_run()
    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        for _d in (_STORAGE_TMP, _INSTANCE_TMP, _CLIPS_TMP, _POSES_TMP):
            shutil.rmtree(_d, ignore_errors=True)
