#!/usr/bin/env python3
"""Smoke: the media backends are probed side by side and no request waits for it.

Usage: ./.venv/bin/python scripts/smoke_backend_probes_parallel.py

No network: every backend is a fake whose probe sleeps. Expected, by hand:

  [1] Ten configured backends of 1 s each. One after the other that is 10 s; side by side (16 at a time) all ten
      run at once, so the round is over after about 1 s and must be under 2 s. The FIRST request
      (``get_image_service()``) returns before any probe answered: under 0.5 s.
  [2] While nothing has answered: ``available`` True, ``checked`` False, the service is enabled. Afterwards all
      are checked; the one that is down is unavailable. 10 probes in total, one per backend.
  [3] A reset with one changed entry (cost of B3): the nine others are the SAME objects with their state (B0 still
      down, B1 still in its cooldown), B3 is new and unchecked, and the request again does not wait.
  [4] A render right after a start waits for ITS backends only: with a chain "P*" of two unchecked backends of
      0.3 s and an unrelated one of 1 s it routes in under 0.8 s (0.3 s side by side), never to the dead P0, and
      each P backend is asked exactly once.
  [5] All of them down: the service is not enabled. A cooldown alone does not switch it off.
  [6] Media master switch off: building the pool probes nothing, and neither does a channel-health poll; on again,
      the poll probes.
  [7] Two askers of one unchecked backend send ONE probe, and both see the answer.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FAILS = []


def check(name, ok, detail=""):
    print(f"  {'OK  ' if ok else 'FAIL'} {name}" + ("" if ok or not detail else f" ({detail})"))
    if not ok:
        FAILS.append(name)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="backend_probes_"))
    os.environ["STORAGE_DIR"] = str(tmp / "world")
    os.environ["INSTANCE_DIR"] = str(tmp / "instance")
    from app.core import paths
    paths.init(tmp / "world")
    paths.init_instance(tmp / "instance")

    from app.core import channel_health, config
    from app.imagegen import routing, service
    from app.imagegen.base import ImageBackend
    from app.imagegen.selection import BackendPool

    calls = {}
    down = set()
    delay = {}

    class Fake(ImageBackend):
        def __init__(self, name, api_url, cost, env_prefix):
            super().__init__(name, api_url, cost, "fake", env_prefix)
            self.category = "txt2img"

        def check_availability(self):
            calls[self.name] = calls.get(self.name, 0) + 1
            time.sleep(delay.get(self.name, 1.0))
            self.available = self.name not in down
            return self.available

        def _generate(self, prompt, negative_prompt, params):
            return []

    service.BACKEND_REGISTRY["fake"] = Fake

    def switch(on):
        config._CONFIG.setdefault("image_generation", {})["enabled"] = on

    def configure(n):
        for key in [k for k in os.environ if k.startswith("SKILL_IMAGEGEN_")]:
            del os.environ[key]
        for i in range(n):
            pre = f"SKILL_IMAGEGEN_{i + 1}_"
            os.environ.update({pre + "API_TYPE": "fake", pre + "NAME": f"B{i}", pre + "API_URL": f"http://b{i}",
                               pre + "COST": "0", pre + "ENABLED": "true"})

    def wait_checked(svc, limit):
        t = time.monotonic()
        while time.monotonic() - t < limit and not all(b.checked for b in svc.backends):
            time.sleep(0.02)
        return time.monotonic() - t

    print("[1] ten backends of 1 s")
    switch(True)
    configure(10)
    down.add("B0")
    t0 = time.monotonic()
    svc = service.get_image_service()
    took = time.monotonic() - t0
    check("the request does not wait", took < 0.5, f"{took:.2f} s")
    print("[2] the state meanwhile and after")
    check("unchecked counts as available", all(b.available and not b.checked for b in svc.backends))
    check("runtime_status says so", all(b.runtime_status()["checked"] is False for b in svc.backends))
    check("the service is enabled meanwhile", svc.enabled)
    wait_checked(svc, 5)
    total = time.monotonic() - t0
    check("the round is done in under 2 s", total < 2.0, f"{total:.2f} s")
    check("one probe per backend", calls == {f"B{i}": 1 for i in range(10)}, repr(calls))
    check("the dead one is unavailable", [b.name for b in svc.backends if not b.available] == ["B0"])

    print("[3] a reset keeps what is known")
    svc.backends[1].mark_unhealthy("smoke", 300)
    os.environ["SKILL_IMAGEGEN_4_COST"] = "5"
    service.reset_image_service()
    t0 = time.monotonic()
    svc2 = service.get_image_service()
    took = time.monotonic() - t0
    check("the request does not wait", took < 0.5, f"{took:.2f} s")
    check("a new service", svc2 is not svc)
    kept = [b.name for a, b in zip(svc.backends, svc2.backends) if a is b]
    check("nine objects kept", kept == [f"B{i}" for i in range(10) if i != 3], repr(kept))
    check("B0 still known as down", svc2.backends[0].available is False)
    check("B1 still cooling down", svc2.backends[1].in_cooldown())
    check("B3 is new, with its new cost", svc2.backends[3].cost == 5 and not svc2.backends[3].checked)
    wait_checked(svc2, 5)
    check("B3 checked by the round", svc2.backends[3].checked)

    print("[4] a render waits for its own backends only")
    calls.clear()
    p0, p1, other = (Fake(n, "http://x", 0, "SMOKE_X_") for n in ("P0", "P1", "OTHER"))
    delay.update({"P0": 0.3, "P1": 0.3, "OTHER": 1.0})
    down.add("P0")
    config._CONFIG["image_generation"]["routing"] = {"photo": ["P*"]}
    chain = routing.chain_for("photo")
    check("the chain is read", [c[0] for c in chain] == ["P*"], repr(chain))
    t0 = time.monotonic()
    route = routing.resolve_image_route("photo", probe=True, pool=BackendPool([p0, p1, other]))
    took = time.monotonic() - t0
    check("routed in under 0.8 s", took < 0.8, f"{took:.2f} s")
    check("not to the dead backend", route.backend is p1)
    check("each asked once, the unrelated one not", calls == {"P0": 1, "P1": 1}, repr(calls))

    print("[5] enabled follows the known state")
    svc2._pool = BackendPool([p0])
    check("all down: not enabled", svc2.enabled is False)
    svc2._pool = BackendPool([p0, p1])
    p1.mark_unhealthy("smoke", 300)
    check("a cooldown does not switch it off", svc2.enabled is True)

    print("[6] media generation off: nothing is probed in the background")
    switch(False)
    configure(2)
    delay.update({"B0": 0.05, "B1": 0.05})
    os.environ["SKILL_IMAGEGEN_1_COST"] = os.environ["SKILL_IMAGEGEN_2_COST"] = "7"
    calls.clear()
    service.reset_image_service()
    svc3 = service.get_image_service()
    monitor = channel_health.ChannelHealthMonitor()
    monitor._poll_channel("backend:B1")
    time.sleep(0.4)
    check("no probe", calls == {}, repr(calls))
    check("still unchecked", not any(b.checked for b in svc3.backends))
    switch(True)
    monitor._poll_channel("backend:B1")
    check("on again: the poll probes", calls == {"B1": 1}, repr(calls))

    print("[7] one probe per backend at a time")
    from app.imagegen import probes
    calls.clear()
    q = Fake("Q", "http://x", 0, "SMOKE_X_")
    delay["Q"] = 0.3
    seen = []
    askers = [threading.Thread(target=lambda: (probes.ensure_checked([q]), seen.append(q.checked)))
              for _ in range(2)]
    for t in askers:
        t.start()
    for t in askers:
        t.join()
    check("one request, both waited", calls == {"Q": 1} and seen == [True, True], f"{calls} {seen}")

    print("\nALL PASS" if not FAILS else f"\nFAILED: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
