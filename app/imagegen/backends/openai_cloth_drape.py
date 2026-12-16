"""Authenticated AI-Hub cloth-drape alias (e.g. NeDO) over native async generations/jobs."""
import base64
import hashlib
import io
import json
import re

import numpy as np
import requests

from app.imagegen.backends.openai_mesh_animation import OpenAIMeshAnimationBackend
from app.imagegen.backends._gateway_job import submit_job, stage_kwargs, stage_cancel


class OpenAIClothDrapeBackend(OpenAIMeshAnimationBackend):
    """Submits a pre-cloth garment+collider ZIP/NPZ archive to an AI-Hub cloth-drape alias
    (e.g. ``cloth-nedo-drape``) and returns verified draped vertex positions + metrics."""

    MEDIA_TYPE = "mesh"

    def __init__(self, name, api_url, cost, env_prefix):
        super().__init__(name, api_url, cost, env_prefix)
        self.api_type = "openai_cloth_drape"
        self.category = "cloth_drape"
        self.max_variants = 1

    def _generate(self, prompt, negative_prompt, params):
        self._tls.job_id = ""
        self._tls.result_meta = []
        scene_bytes = params["scene_bytes"]
        if not isinstance(scene_bytes, (bytes, bytearray)) or not scene_bytes.startswith(b"PK"):
            raise ValueError("invalid cloth drape scene archive (expected ZIP/NPZ)")
        if len(scene_bytes) > 64 * 1024 * 1024:
            raise ValueError("cloth drape scene archive exceeds 64 MB limit")
        params_json = params.get("params_json") or "{}"
        payload = {
            "model": self.model,
            "mode": "async",
            "prompt": "drape",
            "params": {"input_params": params_json},
            "files": {
                "input_scene_path": "data:application/zip;base64," + base64.b64encode(scene_bytes).decode("ascii"),
            },
        }
        job_id = submit_job(
            self,
            f"{self.api_url}{self.mesh_endpoint}",
            payload,
            "ClothDrape",
            **stage_kwargs(params, {"variants": 1}),
        )
        if not job_id:
            return []
        self._tls.job_id = job_id
        if callable(params.get("on_job_id")):
            params["on_job_id"](job_id)
        return self._collect(
            job_id,
            1,
            should_cancel=params.get("should_cancel") or stage_cancel(params),
        )

    def _fetch(self, job_id, result):
        want = result.get("sha256")
        if not isinstance(want, str) or not re.fullmatch("[0-9a-fA-F]{64}", want):
            raise ValueError("missing or malformed sha256")
        response = requests.get(
            f"{self.api_url}/v1/jobs/{job_id}/result/{result['n']}",
            headers=self._headers(),
            timeout=300,
            allow_redirects=False,
        )
        if response.status_code != 200:
            raise ValueError(f"download HTTP {response.status_code}")
        blob = response.content
        if hashlib.sha256(blob).hexdigest() != want.lower():
            raise ValueError("sha256 mismatch")
        return blob

    def _download(self, sd, job_id, variants=1):
        results = sorted(sd.get("results") or [], key=lambda r: r.get("n", -1))
        if not results:
            raise ValueError("cloth drape job returned no results")
        entry = {"n": 0, "ok": False, "reason": ""}
        try:
            res = results[0]
            name = str(res.get("name", "")).lower()
            mime = str(res.get("mime", "")).lower()
            blob = self._fetch(job_id, res)
            if name.endswith(".npz"):
                with np.load(io.BytesIO(blob)) as z:
                    pos = np.asarray(z["positions"], dtype=np.float32)
                    metrics = json.loads(str(z["metrics"])) if "metrics" in z.files else {}
                out = {
                    "positions_b64": base64.b64encode(np.ascontiguousarray(pos, dtype="<f4").tobytes()).decode("ascii"),
                    "shape": list(pos.shape),
                    "dtype": "float32",
                    "metrics": metrics,
                }
                encoded = json.dumps(out).encode("utf-8")
            elif name.endswith(".json") or mime.startswith("application/json"):
                parsed = json.loads(blob)
                if not isinstance(parsed, dict):
                    raise ValueError("cloth drape result JSON must be an object")
                encoded = blob
            else:
                raise ValueError(f"unexpected cloth drape result type: name={name!r} mime={mime!r}")
            entry["ok"] = True
            self._tls.result_meta = [entry]
            return [encoded]
        except (ValueError, KeyError, UnicodeError, requests.RequestException) as exc:
            entry["reason"] = str(exc)
            self._tls.result_meta = [entry]
            raise ValueError(f"cloth drape download failed: {exc}") from exc


def decode_drape_positions(payload: dict) -> np.ndarray:
    """Decode the ``float32`` vertex array from a ``cloth-nedo-drape`` JSON result."""
    b64 = payload.get("positions_b64") or payload.get("vertices_b64") or payload.get("cloth_positions_b64")
    if not b64:
        raise ValueError("cloth drape result missing positions_b64")
    raw = base64.b64decode(b64)
    shape = payload.get("shape") or payload.get("positions_shape")
    arr = np.frombuffer(raw, dtype="<f4").copy()
    if shape:
        arr = arr.reshape(tuple(int(d) for d in shape))
    else:
        arr = arr.reshape(-1, 3)
    if not np.isfinite(arr).all():
        raise ValueError("cloth drape result contains non-finite coordinates")
    return arr
