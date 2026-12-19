"""Smoke: a backend's recovery marks only its own channel healthy — it never probes the other backends.

Usage: ./.venv/bin/python scripts/smoke_channel_recovery_no_cascade.py

Incident 2026-12-19: ``ImageBackend._mark_available`` called ``channel_health.force_poll()`` on a recovery. That polls
EVERY ``backend:*`` channel through its backend's ``check_availability()`` on the caller's thread, and each backend
found recovered there called ``force_poll()`` again. With a flapping hub a garment render thread sat in that cascade
for 16+ minutes (stack: resolve_image_route -> check_availability -> _mark_available -> force_poll -> _poll_channel ->
check_availability -> _mark_available -> force_poll -> ...).

Expected, derived by hand: three fake backends A, B, C, all down before (``_was_available`` False, their channels
recorded unhealthy). A recovers (``_mark_available``):
  [1] the number of ``check_availability`` calls made by that recovery is 0 (the old code: B and C probed — 2, plus
      A itself via its channel — 3, and B/C each recovering would recurse);
  [2] channel ``backend:A`` is healthy afterwards;
  [3] channels ``backend:B`` and ``backend:C`` stay unhealthy (nobody probed them);
  [4] a recovery on a channel never seen before records it healthy (no prior entry, no crash);
  [5] ``_mark_available`` on a backend that was already available leaves the monitor untouched (no recovery).
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FAILS = []


def check(name, got, want):
    ok = got == want
    print(f"  {'OK  ' if ok else 'FAIL'} {name}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok:
        FAILS.append(name)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="channel_recovery_") as tmp:
        os.environ["STORAGE_DIR"] = str(Path(tmp) / "world")
        os.environ["INSTANCE_DIR"] = str(Path(tmp) / "instance")
        from app.core import paths
        paths.init(Path(tmp) / "world")
        paths.init_instance(Path(tmp) / "instance")

        import app.core.channel_health as ch
        from app.imagegen.base import ImageBackend

        monitor = ch.ChannelHealthMonitor()
        ch.get_monitor = lambda: monitor
        probes = []

        class Fake(ImageBackend):
            def __init__(self, name):
                self.name = name
                self._was_available = False
                self._last_unreachable_warn_ts = 0.0
                self.available = False

            def _generate(self, prompt, negative_prompt, params):
                return []

            def check_availability(self):  # what a full poll would call
                probes.append(self.name)
                self._mark_available()
                return True

        fakes = {n: Fake(n) for n in "ABC"}
        monitor._backend_for_channel = staticmethod(lambda key: fakes.get(key.split(":", 1)[1]))
        for n in "ABC":
            monitor._status[f"backend:{n}"] = (False, 0.0)

        fakes["A"]._mark_available("test")
        check("[1] probes made by A's recovery", probes, [])
        check("[2] backend:A healthy", monitor.is_healthy("backend:A"), True)
        check("[3] backend:B still unhealthy", monitor.is_healthy("backend:B"), False)
        check("[3] backend:C still unhealthy", monitor.is_healthy("backend:C"), False)

        fresh = Fake("D")
        fresh._mark_available()
        check("[4] unseen channel recorded healthy", monitor._status.get("backend:D", (None,))[0], True)

        before = dict(monitor._status)
        fakes["A"]._mark_available()  # already available: no recovery
        check("[5] no change without a recovery", monitor._status == before, True)
        check("[5] still no probes", probes, [])

    print("\nALL PASS" if not FAILS else f"\nFAILED: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
