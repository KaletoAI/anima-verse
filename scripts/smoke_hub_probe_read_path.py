#!/usr/bin/env python3
"""Smoke: hub schema fail-hold, 30 s schema timeout, and non-probing read paths.

Usage:
    ./.venv/bin/python scripts/smoke_hub_probe_read_path.py

No server, no network, temporary storage only.

Expected values, derived by hand from the specification:

[a] Schema fail-hold & timeout on ``OpenAIMeshBackend`` (``category ==
    "face_retexture"``, ``api_key`` set, ``DISCOVERY_FAIL_HOLD_S == 60.0``,
    ``DISCOVERY_HOLD_S == 300.0``, ``SCHEMA_TIMEOUT_S == 30``):
    With ``/v1/models`` answering HTTP 200 (timeout 10) and
    ``/v1/generations/<alias>/schema`` raising ``requests.Timeout``:
      - t = 0     check -> available False, schema calls == 1, schema timeout == 30
                           (``_mark_unavailable`` calls ``_forget_discovery``,
                           which leaves ``_discovery_fail_at`` intact)
      - t = 10    check -> available False, schema calls == 1  (10 - 0 < 60)
      - t = 59.9  check -> available False, schema calls == 1  (59.9 - 0 < 60)
      - t = 60    check -> available False, schema calls == 2  (60 - 0 >= 60;
                           new failure recorded at t = 60)
    With ``/schema`` then answering HTTP 200 with a valid face schema
    (``files: [input_mesh_path]``, ``images: [reference_image]``,
    ``params: [strength, feather, render_resolution, yaw]``):
      - t = 120   check -> available True, schema calls == 3   (120 - 60 >= 60;
                           ``_discovery_done`` clears fail-hold and starts 300 s hold)
      - t = 130   check -> available True, schema calls == 3   (130 - 120 < 300)

[b] Read-path vs. run-path probing in ``app.core.face_retexture``:
    Pool with ``FaceIntended`` (mesh / face_retexture, cost 0, available True),
    ``FaceFallback`` (mesh / face_retexture, cost 1, available True), and
    ``Rigger`` (mesh / mesh2rig, cost 0, available True); routing rules
    ``face_retexture: ["Nope*", "FaceIntended", "FaceFallback"]`` (``Nope*`` is
    ``no_match``, so ``FaceIntended`` is the intended entry) and
    ``rig_humanoid: ["Rigger"]``:
      - ``runnable("demo")`` -> ok True, probe counts (0, 0, 0)
      - ``photo_controls_supported("demo")`` and
        ``skin_recolor_supported("demo")`` -> probe counts still (0, 0, 0)
      - ``runnable("demo", probe=True)`` -> ok True, probe counts (1, 0, 0)
        (exact intended candidate probed once, fallback and rigger 0)
"""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import paths  # noqa: E402

FAILS = []


def check(label, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + f"{label}: got {got!r}, want {want!r}")
    if not ok:
        FAILS.append(label)


class _Clock:
    t = 0.0

    def monotonic(self):
        return self.t

    def time(self):
        return 1_000_000.0 + self.t

    def __getattr__(self, name):
        import time as _time
        return getattr(_time, name)


class _NoMonitor:
    def force_poll(self):
        pass

    def note_recovered(self, channel_key):
        pass


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="hub_probe_read_") as tmp:
        root = Path(tmp)
        os.environ["STORAGE_DIR"] = str(root / "world")
        os.environ["INSTANCE_DIR"] = str(root / "instance")
        paths.init(root / "world")
        paths.init_instance(root / "instance")

        import requests
        import app.core.channel_health as ch
        from app.core import face_retexture
        from app.imagegen import base as base_mod
        from app.imagegen import routing
        from app.imagegen.backends.openai_mesh import OpenAIMeshBackend, SCHEMA_TIMEOUT_S
        from app.imagegen.base import ImageBackend
        from app.imagegen.selection import BackendPool

        # ── [a] Schema fail-hold & 30 s timeout ─────────────────────────────
        clock = _Clock()
        valid_face_schema = {
            "files": [{"name": "input_mesh_path"}],
            "images": [{"name": "reference_image"}],
            "params": [{"name": k} for k in ("strength", "feather", "render_resolution", "yaw")],
        }
        state = {"schema_ok": False, "schema_calls": 0, "schema_timeouts": [], "models_timeouts": []}

        def fake_get(url, headers=None, timeout=None, **kw):
            if url.endswith("/v1/models"):
                state["models_timeouts"].append(timeout)
                return SimpleNamespace(status_code=200, content=b"{}", json=lambda: {"data": []}, headers={})
            if url.endswith("/schema"):
                state["schema_calls"] += 1
                state["schema_timeouts"].append(timeout)
                if not state["schema_ok"]:
                    raise requests.Timeout("schema hung")
                return SimpleNamespace(status_code=200, content=b"{}", json=lambda: valid_face_schema, headers={})
            raise AssertionError(f"unexpected URL: {url}")

        backend = OpenAIMeshBackend(
            "face-hub", "https://gateway.invalid", 1.0, "SMOKE_HUB_PROBE_",
            api_key="smoke-key", model="face-alias",
        )
        backend.category = "face_retexture"

        with patch.object(base_mod, "time", clock), \
             patch.object(ch, "get_monitor", lambda: _NoMonitor()), \
             patch("app.imagegen.backends.openai_mesh.requests.get", side_effect=fake_get):
            clock.t = 0.0
            r0 = backend.check_availability()
            check("[a1] t=0 schema timeout queries once and stays unavailable",
                  (r0, backend.available, state["schema_calls"]), (False, False, 1))
            check("[a2] schema request uses timeout=30 (models stays 10)",
                  (SCHEMA_TIMEOUT_S, state["schema_timeouts"][-1], state["models_timeouts"][-1]),
                  (30, 30, 10))

            clock.t = 10.0
            r10 = backend.check_availability()
            check("[a3] t=10 fail-hold suppresses schema retry",
                  (r10, backend.available, state["schema_calls"]), (False, False, 1))

            clock.t = 59.9
            r59 = backend.check_availability()
            check("[a4] t=59.9 fail-hold still active",
                  (r59, backend.available, state["schema_calls"]), (False, False, 1))

            clock.t = 60.0
            r60 = backend.check_availability()
            check("[a5] t=60 fail-hold expired -> 2nd schema query",
                  (r60, backend.available, state["schema_calls"]), (False, False, 2))

            state["schema_ok"] = True
            clock.t = 120.0
            r120 = backend.check_availability()
            check("[a6] t=120 valid schema -> 3rd query and available True",
                  (r120, backend.available, state["schema_calls"]), (True, True, 3))

            clock.t = 130.0
            r130 = backend.check_availability()
            check("[a7] t=130 300 s success hold keeps schema calls at 3",
                  (r130, backend.available, state["schema_calls"]), (True, True, 3))

        # ── [b] Read path vs. run path probing ──────────────────────────────
        class _CountingBackend(ImageBackend):
            def __init__(self, name: str, category: str, cost: float = 0.0):
                super().__init__(name, "http://gateway.invalid", cost, "fake", "SMOKE_ROUTE_")
                self.MEDIA_TYPE = "mesh"
                self.category = category
                self.instance_enabled = True
                self._available = True
                self.probes = 0

            def check_availability(self) -> bool:
                self.probes += 1
                return self.available

            def _generate(self, prompt, negative_prompt, params):
                raise AssertionError("generate must not run")

        face_intended = _CountingBackend("FaceIntended", "face_retexture", cost=0.0)
        face_fallback = _CountingBackend("FaceFallback", "face_retexture", cost=1.0)
        rigger = _CountingBackend("Rigger", "mesh2rig", cost=0.0)
        pool = BackendPool([face_intended, face_fallback, rigger])
        service = SimpleNamespace(pool=pool)
        rules = {
            "face_retexture": ["Nope*", "FaceIntended", "FaceFallback"],
            "rig_humanoid": ["Rigger"],
        }

        with patch("app.imagegen.service.get_image_service", return_value=service), \
             patch.object(routing, "_rules", side_effect=lambda occ: list(rules.get(occ, []))), \
             patch.object(routing, "_character_spec", return_value=""):
            read_verdict = face_retexture.runnable("demo")
            check("[b1] runnable('demo') probes no backend",
                  (read_verdict, face_intended.probes, face_fallback.probes, rigger.probes),
                  ({"ok": True, "problems": []}, 0, 0, 0))

            face_retexture.photo_controls_supported("demo")
            face_retexture.skin_recolor_supported("demo")
            check("[b2] capability read helpers probe no backend",
                  (face_intended.probes, face_fallback.probes, rigger.probes),
                  (0, 0, 0))

            run_verdict = face_retexture.runnable("demo", probe=True)
            check("[b3] runnable('demo', probe=True) probes only the intended candidate",
                  (run_verdict, face_intended.probes, face_fallback.probes, rigger.probes),
                  ({"ok": True, "problems": []}, 1, 0, 0))

    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
