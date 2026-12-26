#!/usr/bin/env python3
"""The map after a server start: warmed in the background, and answered 304 while it stands still
(review 2026-12-25, client-loading #9).

Usage: PYTHONPATH=. ./.venv/bin/python scripts/smoke_map_warmup.py
A temporary world with one 20 m hill in a corner of tile 0:0 and one painted patch; no server.

[1] ``GET /play/heightfield`` carries an ETag. The same request with it: 304, no body, the same ETag, and no raster is
    asked for (``get_field`` 0 calls), also in the weak form gzip makes of it. A moved hill: 200 with another one.
[2] ``GET /play/terrain-layers`` likewise (``index_payload`` 0 calls); a repainted patch: 200 with another one. The
    batch (``keys=``) has none.
[3] The warm-up on cold caches: afterwards the relief, its tile statistics (1 tile), the layer index and the worldmap's
    location block are there, and the first request builds none of them.
[4] It waits while a World Dev turn runs or a sync is at the gate, and goes on after it; an interrupted run or one that
    waits for its review writes nothing and holds nobody up. Stopped while it waits, it ends without a step.
[5] A step that fails is logged with its traceback, the others still run; ``start()`` returns before the first step ends.
[6] The server starts it after everything else at boot and stops it (source text)."""
import logging
import os
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="map-warmup-")
os.environ.update(STORAGE_DIR=f"{TMP}/world", INSTANCE_DIR=f"{TMP}/instance")
from app.core import paths  # noqa: E402
paths.init(Path(TMP) / "world")
paths.init_instance(Path(TMP) / "instance")
from app.core import db  # noqa: E402
db.init_schema()
from app.core import heightfield, terrain_layers, world_dev_runs, worldmap_payload, write_gate  # noqa: E402
from app.models import heightfield as heights  # noqa: E402
from app.models import terrain  # noqa: E402
from app.routes import play  # noqa: E402

FAILS = []
USER = {"role": "user"}


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}"[:300] + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


def ask(route, etag="", **kw):
    return route(SimpleNamespace(headers={"if-none-match": etag} if etag else {}), user=USER, **kw)


def ring(x, z, size):
    return [[x, z], [x + size, z], [x + size, z + size], [x, z + size]]


def conditional(label, route, module, builder, change):
    first = ask(route)
    etag = first.headers.get("etag") or ""
    check(f"{label} 200 with an ETag", (first.status_code, bool(etag)), (200, True))
    with patch.object(module, builder, wraps=getattr(module, builder)) as built:
        again = ask(route, etag or '"none"')
        check(f"{label} the same again", (again.status_code, again.body if again.status_code == 304 else "a body",
                                          again.headers.get("etag"), built.call_count), (304, b"", etag, 0))
        check(f"{label} the weak form", ask(route, f"W/{etag or 'x'}").status_code, 304)
    change()
    moved = ask(route, etag or '"none"')
    check(f"{label} changed", (moved.status_code, moved.headers.get("etag") not in (None, etag)), (200, True))


def main() -> int:
    hill = {"id": "hill", "name": "Hill", "polygon": ring(10, 10, 20), "height_m": 4.0, "falloff_m": 2.0}
    patch_area = {"id": "patch", "kind": "grass", "polygon": ring(40, 40, 30), "z_order": 1}
    heights.save_height_area(hill)
    terrain.save_area(patch_area)

    print("[1] the relief")
    conditional("[1]", play.get_heightfield_route, heightfield, "get_field",
                lambda: heights.save_height_area({**hill, "polygon": ring(12, 10, 20)}))
    print("[2] the layer index")
    conditional("[2]", play.get_terrain_layers_route, terrain_layers, "index_payload",
                lambda: terrain.save_area({**patch_area, "polygon": ring(44, 40, 30)}))
    check("[2] a batch has none", ask(play.get_terrain_layers_route, keys="0:0").headers.get("etag"), None)

    from app.core import map_warmup
    map_warmup._POLL_S = 0.02

    def cold():
        heightfield.invalidate_cache()
        heightfield._TILE_STATS = None
        terrain_layers.invalidate_cache()
        worldmap_payload._loc_block_cache = None

    print("[3] warmed")
    cold()
    check("[3] cold", heightfield.cached_sig(), None)
    check("[3] it ran", map_warmup.run(), True)
    check("[3] the location block", worldmap_payload._loc_block_cache is not None, True)
    check("[3] the relief, 1 tile", (heightfield.cached_sig() is not None, len(heightfield._TILE_STATS[2])), (True, 1))
    with patch.object(heightfield, "rasterize", side_effect=AssertionError("built again")), \
            patch.object(heightfield, "rasterize_tile", side_effect=AssertionError("built again")), \
            patch.object(terrain_layers, "overview_mask", side_effect=AssertionError("built again")), \
            patch.object(worldmap_payload, "_build_location_block", side_effect=AssertionError("built again")):
        try:
            found = [ask(play.get_heightfield_route).status_code, ask(play.get_terrain_layers_route).status_code,
                     bool(worldmap_payload.build_worldmap_payload("", show_all=True))]
        except AssertionError as e:
            found = str(e)
        check("[3] the first request builds nothing", found, [200, 200, True])

    print("[4] it waits for whoever changes the world")
    ran = []
    steps = [("one", lambda: ran.append("one")), ("two", lambda: ran.append("two"))]

    def held(by, release):
        """What ran while ``by`` held it up, and after the release."""
        ran.clear()
        with patch.object(map_warmup, "STEPS", steps):
            thread = map_warmup.start()
            thread.join(0.3)
            before = list(ran)
            release()
            thread.join(5)
        check(f"[4] {by}: held, then done", (before, list(ran), thread.is_alive()), ([], ["one", "two"], False))

    run = {"status": "running"}
    with patch.object(world_dev_runs, "open_run", lambda: dict(run)):
        held("a World Dev turn", lambda: run.update(status="awaiting_review"))
        for status in ("awaiting_review", "interrupted"):
            run["status"] = status
            check(f"[4] {status} holds nobody", map_warmup.world_is_changing(), False)
        run["status"] = "running"
        ran.clear()
        with patch.object(map_warmup, "STEPS", steps):
            thread = map_warmup.start()
            map_warmup.stop()
            thread.join(5)
        check("[4] stopped while waiting", (list(ran), thread.is_alive()), ([], False))
    inside, leave = threading.Event(), threading.Event()

    def sync():
        with write_gate.exclusive():
            inside.set()
            leave.wait(10)

    syncing = threading.Thread(target=sync)
    syncing.start()
    inside.wait(5)

    def end_sync():
        leave.set()
        syncing.join(5)

    held("a sync", end_sync)

    print("[5] a step that fails")
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    map_warmup.logger.addHandler(handler)

    def fail():
        raise OSError("refused")

    ran.clear()
    with patch.object(map_warmup, "STEPS", [("bad", fail), steps[1]]):
        map_warmup._stop.clear()
        check("[5] the next one runs", (map_warmup.run(), list(ran)), (True, ["two"]))
    check("[5] logged with its traceback", [(r.levelname, bool(r.exc_info)) for r in records if r.levelno >= 30],
          [("WARNING", True)])
    gate = threading.Event()
    with patch.object(map_warmup, "STEPS", [("slow", lambda: gate.wait(5))]):
        thread = map_warmup.start()
        check("[5] start() does not wait", thread.is_alive(), True)
        gate.set()
        thread.join(5)

    print("[6] the server")
    source = (ROOT / "app" / "server.py").read_text()
    boot, _, rest = source[source.index("async def lifespan"):].partition("\n    yield\n")
    check("[6] the last thing at boot", boot.rstrip().endswith("map_warmup.start()"), True)
    check("[6] stopped", "map_warmup.stop()" in rest, True)
    print("\nALL GREEN" if not FAILS else "\nFAILED: " + ", ".join(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
