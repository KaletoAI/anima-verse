"""Local humanoid body-template fitting and 4096^2 PBR baking, on the mesh channel.

Fits an unrigged humanoid character GLB onto a frozen body template (default
``hm08_anny_frozen``) at the character's profile height (``height`` in cm),
unposes into the canonical Mixamo T-pose, and bakes 4096x4096 PBR textures
into a validated 52-joint Mixamo GLB.

Runs directly inside the caller's ``run_on_backend_channel`` worker slot (no
nested channel submission). Any target/humanoid/metric rejection raises
``BackendNotApplicableError`` (no cooldown) and any template/Blender/export
validation error raises ``TemplateBakeError`` / ``RuntimeError`` so the
``rig_humanoid`` routing chain advances to the next configured rigger without
ever delivering an unvalidated fallback mesh.
"""
from __future__ import annotations

import math
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict

from app.blender import outcome
from app.imagegen.base import (
    BackendBusyError,
    BackendNotApplicableError,
    GenerationCancelled,
    ImageBackend,
)
from app.imagegen.backends._gateway_job import stage_cancel
from app.core.log import get_logger

logger = get_logger("local_template_fit")


#: Gates against a derailed fit. A live figure with a broken left wrist and a dented thigh had fit->target p95
#: 5.9 mm, 83 self-intersecting hand triangles and forearms of 0.187 / 0.206 m (ratio 0.91); sound fits of the
#: same and of other characters have p95 below 3.3 mm, no crossing and side ratios within 1 %.
FIT_TO_TGT_P95_MAX_MM = 6.0
SELF_INTERSECTION_MAX_TRIS = 10
SELF_INTERSECTION_MAX_TRIS_ALL = 60
LIMB_SIDE_RATIO_MAX = 1.05
#: fit->target p95 per body part, mm, without the armpit and groin folds. Twelve plain bodies: thighs to 1.5, torso to
#: 1.2, upper arms to 3.6, hands to 6.4 (a fit with one hand beside the target 10.2), head to 6.2, feet to 9.9.
REGION_P95_MAX_MM = {"hand": 8.0, "forearm": 6.0, "upper arm": 6.0, "thigh": 4.0, "shin": 6.0, "foot": 13.0,
                     "torso": 4.0, "head": 9.0}
#: Seconds a job gets at least, whatever the backend entry says: the wait for a pool worker, fit and bake.
MIN_JOB_S = 900
#: Seconds the bake must have left.
MIN_BAKE_S = 60
#: Reason of a mesh made from a dressed picture: expected, so the model overview does not warn about it.
CLOTHED_REASON = "the mesh wears clothing, a body template fits plain bodies only"
_LIMBS = (("upper arm", "Arm", "ForeArm"), ("forearm", "ForeArm", "Hand"),
          ("thigh", "UpLeg", "Leg"), ("shin", "Leg", "Foot"))


def limb_side_ratios(fit_res: Any) -> Dict[str, float]:
    """Left / right length of each limb segment of the fitted rest skeleton."""
    index = {str(name).rsplit(":", 1)[-1]: j for j, name in enumerate(fit_res.bone_names)}

    def length(side: str, a: str, b: str) -> float:
        return math.dist(fit_res.joints[index[side + a]], fit_res.joints[index[side + b]])

    return {limb: length("Left", a, b) / max(length("Right", a, b), 1e-9) for limb, a, b in _LIMBS}


class LocalTemplateFitBackend(ImageBackend):
    REQUIRES_URL = False
    MEDIA_TYPE = "mesh"
    FIXED_CATEGORY = "mesh2rig"
    ALLOWED_OCCASIONS = ("rig_humanoid",)
    DEFAULT_TEMPLATE_ID = "hm08_anny_frozen"

    def __init__(self, name, api_url, cost, env_prefix):
        super().__init__(name, api_url, cost, "local_template_fit", env_prefix)
        self.category = "mesh2rig"
        # The schema default (120 s) is meant for HTTP backends; a fit plus bake takes 90-190 s here.
        self.timeout = max(MIN_JOB_S, int(os.environ.get(f"{env_prefix}TIMEOUT", "") or 600))
        self.max_wait = max(MIN_JOB_S, int(os.environ.get(f"{env_prefix}MAX_WAIT", "") or 600))
        self.template_id = (
            os.environ.get(f"{env_prefix}TEMPLATE_ID", "") or ""
        ).strip() or self.DEFAULT_TEMPLATE_ID
        self.model = self.template_id
        self._result = threading.local()
        self.last_result_files = []
        self.last_result_rig = "mixamo"
        self.last_result_meta = {}

    @property
    def last_result_files(self):
        return getattr(self._result, "files", [])

    @last_result_files.setter
    def last_result_files(self, value):
        self._result.files = value

    @property
    def last_result_meta(self):
        return getattr(self._result, "meta", {})

    @last_result_meta.setter
    def last_result_meta(self, value):
        self._result.meta = value

    def check_availability(self):
        # Probe the channel, not Blender: an unavailable/unsupported executable
        # enters the ordinary failure/cooldown path when the job runs.
        self._mark_available()
        return True

    def _resolve_height_m(self, params: Dict[str, Any]) -> float:
        """Resolve character height in metres from explicit rig params or profile ``height`` (cm).

        Never guesses or substitutes a default height when missing or invalid.
        """
        from app.core.height import parse_cm
        from app.models.character import get_character_profile

        options = params.get("rig_options") or {}

        for source_dict in (params, options):
            if not isinstance(source_dict, dict):
                continue
            raw_m = source_dict.get("height_m")
            if raw_m is not None and str(raw_m).strip() != "":
                if isinstance(raw_m, bool):
                    raise BackendNotApplicableError(
                        self, f"invalid character height {raw_m!r} (expected 20–300 cm)"
                    )
                try:
                    h_m = float(raw_m)
                except (TypeError, ValueError) as exc:
                    raise BackendNotApplicableError(
                        self, f"invalid character height {raw_m!r} m (expected 0.20–3.00 m)"
                    ) from exc
                if not math.isfinite(h_m) or not (0.20 <= h_m <= 3.00):
                    raise BackendNotApplicableError(
                        self, f"character height {h_m!r} m out of range (expected 0.20–3.00 m)"
                    )
                return h_m

        for source_dict in (params, options):
            if not isinstance(source_dict, dict):
                continue
            for key in ("height_cm", "height"):
                raw_cm = source_dict.get(key)
                if raw_cm is not None and str(raw_cm).strip() != "":
                    cm = parse_cm(raw_cm)
                    if cm is None:
                        raise BackendNotApplicableError(
                            self,
                            f"invalid character height {raw_cm!r} (expected 20–300 cm)",
                        )
                    return cm / 100.0

        character_name = str(params.get("character_name") or "").strip()
        if not character_name:
            raise BackendNotApplicableError(
                self,
                "missing character height: character profile 'height' (cm) is required for local_template_fit",
            )

        profile = get_character_profile(character_name)
        if not isinstance(profile, dict):
            raise BackendNotApplicableError(
                self,
                f"missing character height: profile not found for '{character_name}'",
            )
        raw_profile_height = profile.get("height")
        if raw_profile_height is None or str(raw_profile_height).strip() == "":
            raise BackendNotApplicableError(
                self,
                f"missing character height: profile field 'height' (cm) is not set for '{character_name}'",
            )
        cm = parse_cm(raw_profile_height)
        if cm is None:
            raise BackendNotApplicableError(
                self,
                f"invalid character height {raw_profile_height!r} for '{character_name}' (expected 20–300 cm)",
            )
        return cm / 100.0

    def _check_fit_quality(self, fit_res: Any) -> None:
        """Reject non-humanoid targets or out-of-bounds fit metrics."""
        metrics = fit_res.metrics or {}
        h = max(float(fit_res.height_m), 0.20)

        prep = metrics.get("prepare") or {}
        lo = prep.get("norm_bbox_min_m")
        hi = prep.get("norm_bbox_max_m")
        if isinstance(lo, (list, tuple)) and isinstance(hi, (list, tuple)) and len(lo) == 3 and len(hi) == 3:
            dx = float(hi[0]) - float(lo[0])
            dy = float(hi[1]) - float(lo[1])
            horiz_max = max(dx, dy)
            horiz_min = min(dx, dy)
            if not (0.22 * h <= horiz_max <= 1.40 * h) or not (0.07 * h <= horiz_min <= 0.85 * h):
                raise BackendNotApplicableError(
                    self,
                    f"not a humanoid body: normalized horizontal extent ({dx:.2f} m x {dy:.2f} m) "
                    f"is incompatible with height {h:.2f} m",
                )
            if horiz_min / max(horiz_max, 1e-9) > 0.88:
                raise BackendNotApplicableError(
                    self,
                    f"not a humanoid body: horizontal aspect ratio {horiz_min / horiz_max:.2f} "
                    f"is isotropic ({dx:.2f} m x {dy:.2f} m)",
                )

        stages = ((metrics.get("shape_init") or {}).get("stages")) or []
        if stages:
            last_stage = stages[-1]
            in1 = float(last_stage.get("in1", 0.0))
            in2 = float(last_stage.get("in2", 0.0))
            if in1 < 0.45 or in2 < 0.35:
                raise BackendNotApplicableError(
                    self,
                    f"not a humanoid body: shape-space correspondence too low "
                    f"(template->target={in1:.2f}, target->template={in2:.2f})",
                )

        fit_to_tgt_p95 = float(metrics.get("fit_to_tgt_p95_mm", float("inf")))
        tgt_to_fit_p95 = float(metrics.get("tgt_to_fit_p95_mm", float("inf")))
        fit_to_tgt_limit = FIT_TO_TGT_P95_MAX_MM
        tgt_to_fit_limit = max(50.0, 40.0 * h)
        if not math.isfinite(fit_to_tgt_p95) or fit_to_tgt_p95 > fit_to_tgt_limit:
            raise BackendNotApplicableError(
                self,
                f"template fit deviation too high: fit_to_tgt_p95={fit_to_tgt_p95:.1f} mm "
                f"(limit {fit_to_tgt_limit:.1f} mm)",
            )
        if not math.isfinite(tgt_to_fit_p95) or tgt_to_fit_p95 > tgt_to_fit_limit:
            raise BackendNotApplicableError(
                self,
                f"template fit deviation too high: tgt_to_fit_p95={tgt_to_fit_p95:.1f} mm "
                f"(limit {tgt_to_fit_limit:.1f} mm)",
            )

        volumes = metrics.get("volumes_liters") or {}
        target_l = float(volumes.get("target_l", 0.0))
        posed_l = float(volumes.get("fit_posed_l", 0.0))
        rest_l = float(volumes.get("fit_rest_l", 0.0))
        ratio_posed = float(volumes.get("ratio_posed_over_target", 0.0))
        if target_l <= 0.0 or not (0.55 <= ratio_posed <= 1.45):
            raise BackendNotApplicableError(
                self,
                f"template fit volume mismatch: posed/target={ratio_posed:.3f} "
                f"(posed={posed_l:.1f} L, target={target_l:.1f} L)",
            )
        # a body set down from tiptoe was scaled back to its height: that growth is no drift
        rest_over_posed = rest_l / max(posed_l * float(volumes.get("rest_growth", 1.0)) ** 3, 1e-9)
        if not (0.85 <= rest_over_posed <= 1.15):
            raise BackendNotApplicableError(
                self,
                f"template unpose volume drift out of bounds: rest/posed={rest_over_posed:.3f} "
                f"(rest={rest_l:.1f} L, posed={posed_l:.1f} L)",
            )

        flips_pct = float(metrics.get("flips_rest_tpose_pct", 0.0))
        if not math.isfinite(flips_pct) or flips_pct > 1.0:
            raise BackendNotApplicableError(
                self,
                f"template fit rest-pose triangle flips too high ({flips_pct:.2f}% > 1.00%)",
            )

        crossings = metrics.get("self_intersections") or {}
        for key, part in (("si_tris_hands_rest", "hands"), ("si_tris_head_rest", "head")):
            count = int(crossings.get(key) or 0)
            if count > SELF_INTERSECTION_MAX_TRIS:
                raise BackendNotApplicableError(
                    self, f"template fit derailed: {count} self-intersecting triangles in the {part} "
                          f"(limit {SELF_INTERSECTION_MAX_TRIS})")

        count = int(crossings.get("si_tris_rest") or 0)
        if count > SELF_INTERSECTION_MAX_TRIS_ALL:
            raise BackendNotApplicableError(
                self, f"template fit derailed: {count} self-intersecting triangles on the body "
                      f"(limit {SELF_INTERSECTION_MAX_TRIS_ALL})")
        for part, p95 in (metrics.get("region_p95_mm") or {}).items():
            limit = REGION_P95_MAX_MM[part.removeprefix("left ").removeprefix("right ")]
            if not math.isfinite(p95) or p95 > limit:
                raise BackendNotApplicableError(
                    self, f"template fit derailed: {part} p95 {p95:.1f} mm beside the mesh (limit {limit:.1f} mm)")

        for limb, ratio in limb_side_ratios(fit_res).items():
            if not (1.0 / LIMB_SIDE_RATIO_MAX <= ratio <= LIMB_SIDE_RATIO_MAX):
                raise BackendNotApplicableError(
                    self, f"template fit derailed: left/right {limb} length ratio {ratio:.3f} "
                          f"(limit {LIMB_SIDE_RATIO_MAX:.2f})")

    def _generate(self, prompt, negative_prompt, params):
        from app.blender import runner
        from app.core import body_templates as bt
        from app.core import refit_pool
        from app.core.template_fit import partner
        from app.core.template_fit.api import fit_body_pooled, save_fit_artifact
        from app.core.template_fit.bake import TemplateBakeError, bake_body

        t0 = time.perf_counter()
        self.last_result_files = []
        self.last_result_meta = {}

        source_raw = params.get("source_model_path") or ""
        source_path = Path(source_raw)
        if not source_raw or not source_path.is_file():
            raise FileNotFoundError(f"source unrigged GLB not found: {source_raw!r}")

        # Checked between the steps: a pool worker and a Blender run are not interrupted halfway.
        should_cancel = stage_cancel(params) or (lambda: False)
        options = params.get("rig_options") or {}
        if options.get("clothed"):
            raise BackendNotApplicableError(self, CLOTHED_REASON)
        height_m = self._resolve_height_m(params)
        template_id = (
            str(options.get("template_id") or self.template_id or "").strip()
            or self.DEFAULT_TEMPLATE_ID
        )

        tpl = bt.get_template(template_id)
        if tpl is None:
            raise RuntimeError(f"unknown body template {template_id!r}")
        if not bt.verify_topology(tpl):
            raise RuntimeError(f"body template topology verification failed for {template_id!r}")
        if not (isinstance(tpl.capabilities, dict) and tpl.capabilities.get("shape_basis") is True):
            raise RuntimeError(f"body template {template_id!r} does not declare capabilities.shape_basis=true")

        if not runner.is_available():
            raise RuntimeError(runner.status().get("error") or "Blender 5.2–5.x is unavailable")

        with tempfile.TemporaryDirectory(prefix="av-tpl-fit-") as tmp:
            tmp_dir = Path(tmp)
            try:
                fit_res = fit_body_pooled(source_path, height_m=height_m, template_id=template_id)
            except refit_pool.RefitInterrupted as exc:
                raise BackendBusyError(f"template fit interrupted: {exc}") from exc
            except ValueError as exc:
                raise BackendNotApplicableError(self, f"target mesh rejected: {exc}") from exc
            except Exception as exc:
                # The template and Blender were checked above: what fails here is this one mesh, so the next
                # rigger takes it and the backend stays available for the others.
                raise BackendNotApplicableError(self, f"template fit failed: {type(exc).__name__}: {exc}") from exc

            if should_cancel():
                raise GenerationCancelled("template fit cancelled before the bake")
            self._check_fit_quality(fit_res)
            try:
                # The pose of the source on the template's vertices: clothing is fitted on that pair.
                partner.remember(source_path.read_bytes(), fit_res)
            except Exception as exc:  # noqa: BLE001 — it is fitted again when a piece needs it
                logger.warning("template fit: the fitted pose was not kept: %s", exc)

            fit_npz = save_fit_artifact(fit_res, tmp_dir / "fit.npz")
            artifact_dst = params.get("fit_artifact_path") or options.get("fit_artifact_path")
            if artifact_dst:
                save_fit_artifact(fit_res, Path(artifact_dst))

            out_glb = tmp_dir / "template_fit_rigged.glb"
            # The watchdog counts from the start of the job, so the bake only gets what the fit left.
            left_s = int(max(self.timeout, self.max_wait) - (time.perf_counter() - t0)) - 10
            if left_s < MIN_BAKE_S:
                raise BackendBusyError(f"template fit took too long under load: {left_s} s left for the bake")
            try:
                bake_info = bake_body(
                    source_path,
                    fit_npz,
                    out_glb,
                    height_m=height_m,
                    template_id=template_id,
                    timeout_s=left_s,
                )
            except TemplateBakeError as exc:
                first_line, _, tail = str(exc).partition("\nBlender log tail:\n")
                if any(
                    f"Blender template_bake failed ({o}):" in first_line
                    for o in (outcome.TIMEOUT, outcome.INTERRUPTED, outcome.UNAVAILABLE)
                ):
                    raise BackendBusyError(first_line) from exc
                clean_err = TemplateBakeError(first_line)
                clean_err.log_tail = tail
                raise clean_err from exc

            bake_s = round(float(bake_info.get("seconds") or 0.0), 3)
            total_s = round(time.perf_counter() - t0, 3)
            timing_s = dict(fit_res.metrics.get("timing_s") or {})
            timing_s["bake_s"] = bake_s
            timing_s["total_s"] = total_s

            self.last_result_meta = {
                "template_id": tpl.id,
                "template_version": tpl.version,
                "topology_id": tpl.topology_id,
                "height_m": round(float(height_m), 4),
                "tgt_to_fit_p95_mm": fit_res.metrics.get("tgt_to_fit_p95_mm"),
                "fit_to_tgt_p95_mm": fit_res.metrics.get("fit_to_tgt_p95_mm"),
                "region_p95_mm": dict(fit_res.metrics.get("region_p95_mm") or {}),
                "face_p95_mm": fit_res.metrics.get("face_p95_mm"),
                "volumes_liters": dict(fit_res.metrics.get("volumes_liters") or {}),
                "timing_s": timing_s,
                "self_intersections": dict(fit_res.metrics.get("self_intersections") or {}),
                "flips_rest_tpose_pct": fit_res.metrics.get("flips_rest_tpose_pct"),
                "limb_side_ratio": {k: round(v, 4) for k, v in limb_side_ratios(fit_res).items()},
                "compute": dict(fit_res.metrics.get("compute") or {}),
                "finger_axis_dev_deg": dict(fit_res.metrics.get("finger_axis_dev_deg") or {}),
            }
            self.last_result_files = [
                {
                    "name": "template_fit_rigged.glb",
                    "mime": "model/gltf-binary",
                    "kind": "model",
                },
            ]
            return [out_glb.read_bytes()]
