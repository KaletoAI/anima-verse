"""The first map requests after a server start find their inputs ready (review 2026-12-25, client-loading #9).

The worldmap's inputs, the world heightfield with its tile statistics and the ground's layer index are derived data that
live in the process: the first client after a start used to wait seconds for each. One background thread builds them once
after boot, through the same readers the routes use, so there is nothing of its own to keep in step.

It only fills caches. While a World Dev turn or a sync of a variant changes the world it waits, before every step; whoever
asks meanwhile builds what they need themselves, as before. An error is logged and the next step goes on."""
import threading
import time
from typing import Callable, List, Tuple

from app.core.log import get_logger

logger = get_logger("map_warmup")

#: How often a waiting warm-up looks again, and after how long it gives up: by then the clients have done it.
_POLL_S = 2.0
_GIVE_UP_S = 900.0

_stop = threading.Event()


def _worldmap() -> None:
    from app.core.worldmap_payload import build_worldmap_payload
    build_worldmap_payload("", show_all=True)


def _heightfield() -> None:
    from app.core import heightfield
    heightfield.get_field()
    heightfield.index_stats_payload()


def _layer_index() -> None:
    from app.core.terrain_layers import index_payload
    index_payload()


STEPS: List[Tuple[str, Callable[[], None]]] = [
    ("worldmap", _worldmap), ("heightfield", _heightfield), ("layer index", _layer_index)]


def world_is_changing() -> bool:
    """A World Dev turn runs, or a sync waits for or holds the write gate."""
    from app.core import world_dev_runs, write_gate
    return write_gate.sync_in_progress() or (world_dev_runs.open_run() or {}).get("status") == "running"


def run() -> bool:
    """Every step once; False when it was stopped or gave up waiting. Blocks."""
    waited, end = False, time.monotonic() + _GIVE_UP_S
    took = []
    for name, step in STEPS:
        try:
            while world_is_changing():
                if not waited:
                    logger.info("Map warm-up waits: the world is being changed")
                    waited = True
                if time.monotonic() >= end:
                    logger.info("Map warm-up given up before %s: the world is still being changed", name)
                    return False
                if _stop.wait(_POLL_S):
                    return False
            if _stop.is_set():
                return False
            started = time.monotonic()
            step()
            took.append(f"{name} {time.monotonic() - started:.1f} s")
        except Exception:  # noqa: BLE001 — the request that needs it says what is wrong
            logger.warning("Map warm-up: %s failed", name, exc_info=True)
    logger.info("Map warm-up: %s", ", ".join(took) or "nothing")
    return True


def start() -> threading.Thread:
    """Run it in the background; returns at once."""
    _stop.clear()
    thread = threading.Thread(target=run, name="map-warmup", daemon=True)
    thread.start()
    return thread


def stop() -> None:
    _stop.set()
