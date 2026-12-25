#!/usr/bin/env python3
"""Smoke: atomic writes and corrupt-file guards for the shared surface library.

Usage:
    ./.venv/bin/python scripts/smoke_surface_library_safety.py

Runs WITHOUT the server against throwaway world and shared directories
(``paths.init`` and ``paths.get_shared_dir`` are redirected BEFORE importing
``app.core.surface_textures`` or any route module, so neither ``worlds/demo``
nor the tracked ``shared/surface_textures`` is ever touched).

Hand-derived expected values from the specification:

  [1] Partial update preserves sibling kinds and their material fields:
      ``kinds.json`` starts with 2 kinds:
        - ``"cobble"``: ``{"name": "Old cobble", "description": "worn grey stones"}``
        - ``"frozen_lake"``: ``{"name": "Frozen lake", "description": "clear blue ice",
          "material": {"class": "ice", "map_strength": 0.6, "wave_m": 4.0,
          "speed": 0.0, "flow_speed": 0.0, "sky_mix": 0.7, "roughness": 0.05}}``
      ``set_kind_meta("cobble", name="Wet cobble", description="dark wet cobblestones")``
      updates only ``"cobble"``; ``kinds.json`` still has 2 keys and
      ``"frozen_lake"`` keeps ``class == "ice"`` and all 6 numeric dials
      (``wave_m == 4.0``, ``speed == 0.0``, ``flow_speed == 0.0``,
      ``sky_mix == 0.7``, ``roughness == 0.05``, ``map_strength == 0.6``).

  [2] Corrupt ``kinds.json`` (both ``b""`` = 0 bytes and ``b"{kaputt"`` = 7 bytes)
      with an existing texture file ``cobble_1780000000.jpg`` on disk:
        - ``set_kind_meta`` raises ``SurfaceLibraryCorrupt`` with message
          ``"surface library file is corrupt: kinds.json; fix or restore it from git"``,
          and the file bytes on disk remain 0 / 7 bytes unchanged.
        - ``ensure_kind_meta`` raises ``SurfaceLibraryCorrupt``, bytes unchanged.
        - Route ``_surface_texture_meta_sync`` maps ``SurfaceLibraryCorrupt`` to
          ``HTTPException(status_code=409, detail="surface library file is corrupt: kinds.json; fix or restore it from git")``.
        - ``migrate_kind_meta_once()`` catches ``SurfaceLibraryCorrupt``, emits
          1 ``ERROR`` log on the boot logger (``boot_steps.step_failed``) containing the ``kinds.json`` path, returns ``{}``,
          and leaves the file bytes unchanged (does NOT seed from the texture
          file on disk).
        - Pure readers ``get_kind_meta()`` (``-> {}``) and ``list_textures()``
          (``-> 1`` entry for ``"cobble"`` with fallback name ``"cobble"``)
          succeed without raising, and repeated pure reads of the unchanged
          file emit exactly 1 ``ERROR`` log record per file+mtime.

  [3] Missing ``kinds.json`` is the normal empty state:
      When ``kinds.json`` does not exist, ``set_kind_meta("moss", name="Forest moss",
      description="soft green moss")`` creates it with 1 key ``"moss"``.

  [4] Atomic write & concurrent read-modify-write under ``_meta_lock``:
      - ``_write_kind_meta`` leaves 0 ``.tmp`` files in ``<shared>/surface_textures``.
      - Starting from a missing ``kinds.json``, 8 threads (``t = 0..7``,
        ``kind_{t}``) x 25 iterations (``i = 0..24``) run ``set_kind_meta``
        concurrently across a ``Barrier(8)`` (8 x 25 = 200 writes total).
        Result: 0 thread errors, 0 leftover ``.tmp`` files, valid JSON object
        with all 8 kinds ``kind_0`` .. ``kind_7`` present at their final
        iteration ``i = 24`` (``name == f"Kind {t} v24"``,
        ``description == f"desc-{t}-24"``).

  [5] Corrupt ``blends.json`` (``b"{kaputt"``) and ``selection.json`` (``b""``):
      - ``set_blend`` and ``delete_blend`` raise ``SurfaceLibraryCorrupt``,
        route ``_surface_texture_blend_set_sync`` raises HTTP 409 naming
        ``blends.json``, ``get_blends()`` returns ``{}`` without raising, and
        ``blends.json`` stays ``b"{kaputt"`` (7 bytes).
      - ``select_texture`` and ``delete_texture`` raise ``SurfaceLibraryCorrupt``
        when ``selection.json`` is ``b""``, route ``_surface_texture_select_sync``
        raises HTTP 409 naming ``selection.json``, ``selection.json`` stays
        ``b""`` (0 bytes), and the texture file on disk is NOT unlinked by the
        aborted ``delete_texture``.
"""
import json
import logging
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

JPEG_STUB = b"\xff\xd8\xff\xe0" + b"surface-safety" * 4

FAILURES: List[str] = []
CHECKS = 0


def check(label: str, actual, expected) -> None:
    global CHECKS
    CHECKS += 1
    ok = actual == expected
    print(f"  {'PASS' if ok else 'FAIL'} {label}: {actual!r}"
          + ("" if ok else f" (expected {expected!r})"))
    if not ok:
        FAILURES.append(label)


def check_raises(label: str, exc_type, fn):
    global CHECKS
    CHECKS += 1
    try:
        fn()
    except exc_type as exc:
        print(f"  PASS {label}: raised {exc_type.__name__}({exc})")
        return exc
    except Exception as exc:
        print(f"  FAIL {label}: raised {type(exc).__name__} ({exc}) instead of {exc_type.__name__}")
        FAILURES.append(label)
        return None
    print(f"  FAIL {label}: did not raise {exc_type.__name__}")
    FAILURES.append(label)
    return None


class _ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.records: List[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="smoke-surface-safety-") as tmp:
        root = Path(tmp)
        world_dir = root / "world"
        shared_dir = root / "shared"
        clips_dir = root / "clips"
        for d in (world_dir, shared_dir, clips_dir):
            d.mkdir(parents=True, exist_ok=True)
        os.environ["ANIMATION_CLIPS_DIR"] = str(clips_dir)

        from app.core import paths
        paths.init(world_dir)
        # Redirect get_shared_dir before importing surface_textures so _dir()
        # points inside the temp directory rather than the repo's shared/.
        paths.get_shared_dir = lambda: shared_dir  # type: ignore[assignment]

        from fastapi import HTTPException
        from app.core import boot_steps
        from app.core import surface_textures as st
        from app.routes.world import (
            _surface_texture_blend_set_sync,
            _surface_texture_meta_sync,
            _surface_texture_select_sync,
        )

        lib_dir = st._dir(create=True)
        check("_dir() redirected into temp shared dir", lib_dir, shared_dir / "surface_textures")

        kinds_path = lib_dir / "kinds.json"
        blends_path = lib_dir / "blends.json"
        sel_path = lib_dir / "selection.json"
        tex_path = lib_dir / "cobble_1780000000.jpg"
        tex_path.write_bytes(JPEG_STUB)

        print("\n[1] set_kind_meta updates only target kind; sibling + ice material survive")
        ice_material = {
            "class": "ice",
            "map_strength": 0.6,
            "wave_m": 4.0,
            "speed": 0.0,
            "flow_speed": 0.0,
            "sky_mix": 0.7,
            "roughness": 0.05,
        }
        initial_kinds = {
            "cobble": {"name": "Old cobble", "description": "worn grey stones"},
            "frozen_lake": {
                "name": "Frozen lake",
                "description": "clear blue ice",
                "material": dict(ice_material),
            },
        }
        kinds_path.write_text(json.dumps(initial_kinds, indent=2), encoding="utf-8")

        res = st.set_kind_meta("cobble", name="Wet cobble", description="dark wet cobblestones")
        check("set_kind_meta return for cobble", res, {
            "kind": "cobble",
            "name": "Wet cobble",
            "description": "dark wet cobblestones",
        })
        stored = json.loads(kinds_path.read_text(encoding="utf-8"))
        check("both kinds remain in kinds.json", sorted(stored.keys()), ["cobble", "frozen_lake"])
        check("cobble updated on disk", stored["cobble"], {
            "name": "Wet cobble",
            "description": "dark wet cobblestones",
        })
        check("frozen_lake name preserved", stored["frozen_lake"].get("name"), "Frozen lake")
        check("frozen_lake description preserved", stored["frozen_lake"].get("description"), "clear blue ice")
        check("frozen_lake ice material preserved", stored["frozen_lake"].get("material"), ice_material)

        print("\n[2] corrupt kinds.json (empty and truncated) blocks writers, leaves bytes intact")
        expected_kinds_409 = "surface library file is corrupt: kinds.json; fix or restore it from git"
        for label, raw_bytes in (("empty", b""), ("truncated", b"{kaputt")):
            kinds_path.write_bytes(raw_bytes)

            exc = check_raises(
                f"({label}) set_kind_meta raises SurfaceLibraryCorrupt",
                st.SurfaceLibraryCorrupt,
                lambda: st.set_kind_meta("cobble", name="Overwrite"),
            )
            check(f"({label}) exception message", str(exc), expected_kinds_409)
            check(f"({label}) bytes untouched after set_kind_meta", kinds_path.read_bytes(), raw_bytes)

            check_raises(
                f"({label}) ensure_kind_meta raises SurfaceLibraryCorrupt",
                st.SurfaceLibraryCorrupt,
                lambda: st.ensure_kind_meta("new_kind", name="New"),
            )
            check(f"({label}) bytes untouched after ensure_kind_meta", kinds_path.read_bytes(), raw_bytes)

            http_exc = check_raises(
                f"({label}) route _surface_texture_meta_sync raises HTTPException",
                HTTPException,
                lambda: _surface_texture_meta_sync("cobble", {"name": "Overwrite"}),
            )
            check(f"({label}) route status_code == 409", getattr(http_exc, "status_code", None), 409)
            check(f"({label}) route detail", getattr(http_exc, "detail", None), expected_kinds_409)
            check(f"({label}) bytes untouched after route", kinds_path.read_bytes(), raw_bytes)

            handler = _ListHandler()
            boot_handler = _ListHandler()
            st.logger.addHandler(handler)
            boot_steps.logger.addHandler(boot_handler)
            try:
                mig = st.migrate_kind_meta_once()
                check(f"({label}) migrate_kind_meta_once returns {{}}", mig, {})
                check(f"({label}) bytes untouched after migrate_kind_meta_once", kinds_path.read_bytes(), raw_bytes)
                check(f"({label}) migrate_kind_meta_once logged 1 error", len(boot_handler.records), 1)
                check(
                    f"({label}) migration error names kinds.json path",
                    str(kinds_path) in (boot_handler.records[0].getMessage() if boot_handler.records else ""),
                    True,
                )

                handler.records.clear()
                # Repeated pure reads on the unchanged corrupt file must not raise
                # and must log at most 1 ERROR for this file+mtime.
                meta_read = st.get_kind_meta()
                listed_1 = st.list_textures()
                _ = st.get_kind_meta()
                _ = st.list_textures()
                _ = st.kind_name("cobble")
                check(f"({label}) get_kind_meta returns {{}}", meta_read, {})
                check(f"({label}) list_textures still lists stored texture", [e["kind"] for e in listed_1], ["cobble"])
                check(f"({label}) pure readers logged once per file+mtime", len(handler.records), 1)
            finally:
                st.logger.removeHandler(handler)
                boot_steps.logger.removeHandler(boot_handler)

        print("\n[3] missing kinds.json is created cleanly by set_kind_meta")
        kinds_path.unlink()
        check("kinds.json absent before write", kinds_path.exists(), False)
        created = st.set_kind_meta("moss", name="Forest moss", description="soft green moss")
        check("set_kind_meta created entry", created, {
            "kind": "moss",
            "name": "Forest moss",
            "description": "soft green moss",
        })
        check("kinds.json exists on disk", kinds_path.is_file(), True)
        check("kinds.json content", json.loads(kinds_path.read_text(encoding="utf-8")), {
            "moss": {"name": "Forest moss", "description": "soft green moss"},
        })

        print("\n[4] atomic writes leave no .tmp files; 8 threads x 25 writes preserve all 8 kinds")
        st._write_kind_meta({"moss": {"name": "Forest moss", "description": "soft green moss"}})
        leftover_tmps = [p.name for p in lib_dir.iterdir() if ".tmp" in p.name]
        check("no .tmp files after _write_kind_meta", leftover_tmps, [])

        kinds_path.unlink()
        num_threads = 8
        iters_per_thread = 25
        barrier = threading.Barrier(num_threads)
        thread_errors: List[BaseException] = []
        err_lock = threading.Lock()

        def _worker(tid: int) -> None:
            try:
                barrier.wait(timeout=10.0)
                for i in range(iters_per_thread):
                    st.set_kind_meta(
                        f"kind_{tid}",
                        name=f"Kind {tid} v{i}",
                        description=f"desc-{tid}-{i}",
                    )
            except BaseException as exc:
                with err_lock:
                    thread_errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(t,)) for t in range(num_threads)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(timeout=30.0)

        check("0 thread exceptions during 8x25 parallel writes", thread_errors, [])
        check(
            "no .tmp files left after parallel writes",
            [p.name for p in lib_dir.iterdir() if ".tmp" in p.name],
            [],
        )
        final_kinds = json.loads(kinds_path.read_text(encoding="utf-8"))
        expected_parallel = {
            f"kind_{t}": {
                "name": f"Kind {t} v{iters_per_thread - 1}",
                "description": f"desc-{t}-{iters_per_thread - 1}",
            }
            for t in range(num_threads)
        }
        check("all 8 kinds present with final values", final_kinds, expected_parallel)

        print("\n[5] corrupt blends.json and selection.json block writers and preserve bytes")
        raw_blend_corrupt = b"{kaputt"
        blends_path.write_bytes(raw_blend_corrupt)
        valid_blend = {
            "toward": "water",
            "zones": [{"kind": "sand", "until": 0.4}, {"kind": "neighbor"}],
        }
        expected_blends_409 = "surface library file is corrupt: blends.json; fix or restore it from git"

        b_exc = check_raises(
            "set_blend raises SurfaceLibraryCorrupt on corrupt blends.json",
            st.SurfaceLibraryCorrupt,
            lambda: st.set_blend("coast", valid_blend),
        )
        check("blends exception message", str(b_exc), expected_blends_409)
        check("blends.json bytes untouched after set_blend", blends_path.read_bytes(), raw_blend_corrupt)

        check_raises(
            "delete_blend raises SurfaceLibraryCorrupt on corrupt blends.json",
            st.SurfaceLibraryCorrupt,
            lambda: st.delete_blend("coast"),
        )
        check("blends.json bytes untouched after delete_blend", blends_path.read_bytes(), raw_blend_corrupt)

        b_http = check_raises(
            "route _surface_texture_blend_set_sync raises HTTP 409",
            HTTPException,
            lambda: _surface_texture_blend_set_sync("coast", {"blend": valid_blend}),
        )
        check("blend route status_code == 409", getattr(b_http, "status_code", None), 409)
        check("blend route detail", getattr(b_http, "detail", None), expected_blends_409)
        check("get_blends returns {} without raising", st.get_blends(), {})
        check("blends.json bytes still untouched", blends_path.read_bytes(), raw_blend_corrupt)

        sel_path.write_bytes(b"")
        expected_sel_409 = "surface library file is corrupt: selection.json; fix or restore it from git"
        check_raises(
            "select_texture raises SurfaceLibraryCorrupt on empty selection.json",
            st.SurfaceLibraryCorrupt,
            lambda: st.select_texture("cobble", tex_path.name),
        )
        s_http = check_raises(
            "route _surface_texture_select_sync raises HTTP 409",
            HTTPException,
            lambda: _surface_texture_select_sync("cobble", {"file": tex_path.name}),
        )
        check("select route status_code == 409", getattr(s_http, "status_code", None), 409)
        check("select route detail", getattr(s_http, "detail", None), expected_sel_409)
        check_raises(
            "delete_texture raises SurfaceLibraryCorrupt before unlinking image",
            st.SurfaceLibraryCorrupt,
            lambda: st.delete_texture("cobble", tex_path.name),
        )
        check("selection.json bytes still empty", sel_path.read_bytes(), b"")
        check("texture image preserved when selection.json is corrupt", tex_path.is_file(), True)

    print(f"\nChecked {CHECKS} assertions, {len(FAILURES)} failed.")
    if FAILURES:
        print("FAILURES:", ", ".join(FAILURES))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
