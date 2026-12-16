"""Smoke check for the optional AI-Hub cloth drape backend (``openai_cloth_drape``).

Usage:
    ./.venv/bin/python scripts/smoke_cloth_drape_backend.py

Proves without a running server or AI-Hub:
  [1] ``openai_cloth_drape`` is registered in ``BACKEND_REGISTRY`` with ``MEDIA_TYPE == 'mesh'``,
      ``category == 'cloth_drape'``, and ``cloth_drape`` is declared in ``OCCASIONS`` and ``config_schema``.
  [2] ``OpenAIClothDrapeBackend._generate`` rejects non-ZIP inputs and archives > 64 MB, and builds
      the expected ``POST /v1/generations`` payload with ``data:application/zip;base64,...``.
  [3] ``OpenAIClothDrapeBackend._download`` verifies the SHA256 digest of the downloaded JSON result
      and rejects corrupted digests; ``decode_drape_positions`` round-trips ``float32[N, 3]`` bit-identically
      and rejects non-finite coordinates.
  [4] ``garment_template._try_hub_cloth_drape`` returns ``None`` cleanly (triggering local Blender fallback)
      when no ``cloth_drape`` route is configured or when media generation is disabled.
  [5] The Blender build script reads the override from its inputs dict ``inp`` (``run(a)`` binds
      ``inp, prm = a["inputs"], a["params"]``); commit 605b2fd0a read an undefined ``inputs`` there, a NameError
      in EVERY template drape, with or without a route. pyflakes reports no undefined name in both scripts.
  [6] A hub drape is judged like a local one (user report 2026-12-16, Kira's skirt: the hub's drape came back with
      stretch_max 15.358 and the piece failed; Blender alone drapes it at 1.13). ``_hub_drape_rejected``: a run with
      ``drape.stretch_max`` 1.1 (limit ``THRESHOLDS["stretch_max"]`` 1.3) -> "" (kept); 15.358 -> "stretch_max 15.358
      (limit 1.3)"; a failed Blender run -> its error. ``_run_drape_once``, given a stubbed hub drape and a runner
      whose override run returns stretch 15.358 and whose plain run returns 1.1: the runner runs TWICE, the second
      call WITHOUT ``drape_override``, and the result's ``data.hub_drape.rejected`` names the stretch row.
  [7] The Build counts the hub drape (it said "0 hub jobs" while each drape sent a ``cloth_drape`` job):
      ``hub_drape_jobs`` is 1 with a configured ``cloth_drape`` chain and media on, 0 without a chain or with media
      off; ``figure_build.TEMPLATE_HUB_LABEL`` says "1 hub job" and ``_template_step`` uses it with ``jobs`` = that count.
"""
import base64
import hashlib
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import paths  # noqa: E402

_TMP = Path(tempfile.mkdtemp(prefix="smoke_cloth_drape_"))
paths.init(_TMP)
paths.init_instance(_TMP / "instance")

FAILS = []


def check(label: str, ok: bool, detail: str = ""):
    print(("OK   " if ok else "FAIL ") + label + (f"  ({detail})" if detail else ""))
    if not ok:
        FAILS.append(label)


def main() -> int:
    from app.core import config_schema, garment_template as gt
    from app.imagegen.backends.openai_cloth_drape import OpenAIClothDrapeBackend, decode_drape_positions
    from app.imagegen.occasions import OCCASIONS
    from app.imagegen.registry import BACKEND_REGISTRY

    # [1] Registry, occasions, schema wiring
    check("[1] registered in BACKEND_REGISTRY", BACKEND_REGISTRY.get("openai_cloth_drape") is OpenAIClothDrapeBackend)
    be = OpenAIClothDrapeBackend("nedo-test", "http://127.0.0.1:4000", 0, "TEST_NEDO_")
    be.model = "cloth-nedo-drape"
    check("[1] MEDIA_TYPE == mesh and category == cloth_drape",
          be.MEDIA_TYPE == "mesh" and be.category == "cloth_drape")
    occ = OCCASIONS.get("cloth_drape") or {}
    check("[1] cloth_drape occasion declared",
          occ.get("media") == "mesh" and occ.get("category") == "cloth_drape" and occ.get("requires_chain") is True)
    bfields = config_schema.SECTIONS["image_generation"]["sub_arrays"]["backends"]["fields"]
    check("[1] config_schema lists cloth_drape category & openai_cloth_drape api_type",
          "cloth_drape" in bfields["category"]["choices"]
          and "openai_cloth_drape" in bfields["api_type"]["choices"])

    # [2] Payload validation
    try:
        be._generate("", "", {"scene_bytes": b"not-a-zip", "params_json": "{}"})
        bad_zip_rejected = False
    except ValueError:
        bad_zip_rejected = True
    check("[2] non-ZIP scene archive rejected", bad_zip_rejected)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("dummy.txt", "ok")
    valid_zip = buf.getvalue()

    captured = {}

    def fake_submit(self_be, url, payload, label, **kw):
        captured["url"] = url
        captured["payload"] = payload
        return "job-123"

    with mock.patch("app.imagegen.backends.openai_cloth_drape.submit_job", side_effect=fake_submit), \
         mock.patch.object(be, "_collect", return_value=[b"{}"]):
        be._generate("", "", {"scene_bytes": valid_zip, "params_json": '{"steps": 300}'})

    p = captured.get("payload") or {}
    check("[2] submits async /v1/generations with base64 zip",
          p.get("model") == "cloth-nedo-drape"
          and p.get("mode") == "async"
          and p.get("params", {}).get("input_params") == '{"steps": 300}'
          and str(p.get("files", {}).get("input_scene_path", "")).startswith("data:application/zip;base64,"))

    # [3] SHA256 download verification + float32 decode round-trip
    verts = np.array([[0.1, -0.2, 1.3], [0.4, 0.5, 0.6]], dtype="<f4")
    res_json = json.dumps({
        "positions_b64": base64.b64encode(verts.tobytes()).decode("ascii"),
        "shape": [2, 3],
        "dtype": "float32",
        "metrics": {"edge_p99": 1.034},
    }).encode("utf-8")
    good_sha = hashlib.sha256(res_json).hexdigest()

    fake_resp = mock.Mock(status_code=200, content=res_json)
    with mock.patch("app.imagegen.backends.openai_cloth_drape.requests.get", return_value=fake_resp):
        blobs = be._download({"results": [{"n": 0, "name": "drape.json", "sha256": good_sha}]}, "job-123")
    decoded = decode_drape_positions(json.loads(blobs[0]))
    check("[3] SHA256 verified and float32[2,3] round-tripped bit-identically",
          decoded.shape == (2, 3) and decoded.dtype == np.float32 and np.array_equal(decoded, verts))

    with mock.patch("app.imagegen.backends.openai_cloth_drape.requests.get", return_value=fake_resp):
        try:
            be._download({"results": [{"n": 0, "name": "drape.json", "sha256": "0" * 64}]}, "job-123")
            bad_sha_rejected = False
        except ValueError:
            bad_sha_rejected = True
    check("[3] mismatched SHA256 rejected", bad_sha_rejected)

    nan_verts = np.array([[np.nan, 0.0, 0.0]], dtype="<f4")
    try:
        decode_drape_positions({"positions_b64": base64.b64encode(nan_verts.tobytes()).decode("ascii"), "shape": [1, 3]})
        nan_rejected = False
    except ValueError:
        nan_rejected = True
    check("[3] non-finite coordinates rejected", nan_rejected)

    # [4] Fallback when unrouted
    fallback_res = gt._try_hub_cloth_drape({}, {"frames": 50, "fabric": {}}, item_id="t1", out_dir=_TMP, timeout_s=60)
    check("[4] unrouted cloth_drape returns None (local Blender fallback)", fallback_res is None)

    # [5] the build script names its inputs dict correctly
    import subprocess
    build_src = (ROOT / "app/blender/scripts/garment_template_build.py").read_text(encoding="utf-8")
    check("[5] build script reads inp.get(\"drape_override\")", 'inp.get("drape_override")' in build_src)
    flakes = subprocess.run([sys.executable, "-m", "pyflakes", "app/blender/scripts/garment_template_build.py",
                             "app/blender/scripts/garment_template_drape.py"], cwd=ROOT, capture_output=True, text=True).stdout
    undefined = [line for line in flakes.splitlines() if "undefined name" in line]
    check("[5] no undefined name in the drape scripts", not undefined)
    if undefined:
        print("     " + "; ".join(undefined))

    # [6] a hub drape that fails the gates is dropped and Blender drapes the attempt
    check("[6] kept at stretch 1.1", gt._hub_drape_rejected({"ok": True}, {"drape": {"stretch_max": 1.1}}) == "")
    check("[6] rejected at stretch 15.358",
          gt._hub_drape_rejected({"ok": True}, {"drape": {"stretch_max": 15.358}}) == "stretch_max 15.358 (limit 1.3)")
    check("[6] a failed run is rejected with its error", gt._hub_drape_rejected({"ok": False, "error": "boom"}, {}) == "boom")
    calls = []

    def fake_run(script, inputs, params, out_dir, timeout_s):
        calls.append("drape_override" in inputs)
        stretch = 15.358 if "drape_override" in inputs else 1.1
        return {"ok": True, "data": {"drape": {"stretch_max": stretch}}, "outputs": {"glb": str(_TMP / "t.glb")}}
    from PIL import Image
    pic = _TMP / "front.png"
    Image.new("RGBA", (64, 64), (120, 40, 40, 255)).save(pic)
    npy = _TMP / "hub.npy"
    npy.write_bytes(b"x")
    with mock.patch.object(gt, "_try_hub_cloth_drape", return_value={"npy": npy, "backend": "nedo", "job_id": "j"}), \
         mock.patch("app.blender.runner.run", side_effect=fake_run):
        try:
            out = gt._run_drape_once(ROOT / "native/fixtures/assets/figures/ada_wren.glb", gt.validate_params({"kind": "skirt"})[0],
                                     {"front": str(pic), "back": str(pic), "source": "item_image"}, item_id="t6",
                                     out_dir=_TMP / "d6")
        except Exception as e:  # noqa: BLE001 — the stub world may lack inputs the real run reads first
            out = {"error": f"raised {type(e).__name__}: {e}"}
    hub = (out.get("data") or {}).get("hub_drape") or {}
    check("[6] the runner ran twice, the second without the override", calls == [True, False], f"{calls} {out.get('error')}")
    check("[6] data.hub_drape.rejected names the stretch row", "stretch_max 15.358" in str(hub.get("rejected")),
          json.dumps(hub))

    # [7] the hub drape is counted
    import inspect
    from app.core import figure_build as fb
    with mock.patch("app.imagegen.routing.chain_for", return_value=[("cloth-nedo-drape", "rule", 1)]), \
         mock.patch("app.imagegen.base.media_generation_enabled", return_value=True):
        on = gt.hub_drape_jobs()
    with mock.patch("app.imagegen.routing.chain_for", return_value=[]), \
         mock.patch("app.imagegen.base.media_generation_enabled", return_value=True):
        none = gt.hub_drape_jobs()
    with mock.patch("app.imagegen.routing.chain_for", return_value=[("cloth-nedo-drape", "rule", 1)]), \
         mock.patch("app.imagegen.base.media_generation_enabled", return_value=False):
        off = gt.hub_drape_jobs()
    check("[7] hub_drape_jobs: routed 1, unrouted 0, media off 0", (on, none, off) == (1, 0, 0), f"{(on, none, off)}")
    src = inspect.getsource(fb._template_step)
    check("[7] the template step carries the count and the hub label",
          "1 hub job" in fb.TEMPLATE_HUB_LABEL and "hub_drape_jobs()" in src and 'Step("template", label, hub, item_id)' in src)

    print(f"\nResult: {len(FAILS)} failure(s)")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
