#!/usr/bin/env python3
"""Scene and pair orders: the order kind ``pair``, the ``scene`` and ``pair``
blocks and the stepped tempo revision (plan E5 Task 1, decisions 2, 6, 11).

Usage: ./.venv/bin/python scripts/smoke_scene_orders.py

Part 1 is pure: no world, no server, no model call (``paths.init(<tmp>)`` runs
first anyway, before any app import). Every expected number below is derived
by hand from the plan, never copied from an output.

[K1] ``new_order("pair", ...)`` without a ``pair`` block raises ValueError, and
     so does one without a ``scene`` block (a pair always plays a scene).
[K2] ``scene_block`` clamps the tempo into the band [0.2, 1]: 1.3 -> 1.0 and
     0.05 -> 0.2; ``clip_s`` -1 -> 0 (a clip clock never runs backwards
     below its start). Numbers are rounded to 3 places: clip_s 12.34567 ->
     12.346, clip_at_motion_s 100.00049 -> 100.0. A finale through
     ``finale_entry`` lands under its name in ``finales`` with the fields
     {id, kind, role, alt, tempo, duration_s, loop_count, started_motion_s}
     (started 101.2346 -> 101.235); a solo finale has role None and alt "".
[K3] The public view of a ``pair`` order (a non-participant, decision 11)
     keeps ``scene`` and ``pair`` and per actor ``clip_role``, ``alt`` and
     ``held``; it drops ``awaits``, the actor's ``role`` and the target
     fields ``execution_id``, ``slot`` and ``invite_id`` (the other target
     fields, here ``location_id``, stay). ``actor_row`` always writes
     ``held`` (default False) and ``alt`` (default "").
[T]  The stepped tempo (decision 6). The provider gives 0.2 + 0.8 * m / 100;
     the measure m starts at 0 and rises by 2 per beat, so the tempo rises by
     0.8 * 2 / 100 = 0.016 per beat: beat k -> 0.2 + 0.016 k (rounded to 3
     places as published). Published at the start: 0.2. A revision is due
     when |new - published| >= TEMPO_STEP = 0.05 (or a band edge is reached).
       beat 1: 0.216, delta 0.016 -> none;  beat 2: 0.232, 0.032 -> none;
       beat 3: 0.248, delta 0.048 < 0.05 -> none;
       beat 4: 0.264, delta 0.064 -> revision, published 0.264;
     the pattern repeats every 4 beats (each delta 4 * 0.016 = 0.064), so
     over 20 beats exactly 5 revisions, at beats 4, 8, 12, 16, 20 (the last
     publishes 0.2 + 0.32 = 0.52). Band edge: published 0.97, new 1.0 ->
     revision although delta 0.03 < 0.05; published 1.0, new 1.0 -> none;
     published 0.23, new 0.2 -> revision (lower edge, delta 0.03).
"""
from __future__ import annotations

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp(prefix="smoke_scene_orders_")
from app.core import paths  # noqa: E402

paths.init(_TMP)

from app.core import motion_orders as mo  # noqa: E402

FAILURES: list[str] = []


def check(ok: bool, label: str) -> None:
    print(("  ok   " if ok else "  FAIL ") + label)
    if not ok:
        FAILURES.append(label)


def raises(label: str, fn) -> None:
    try:
        fn()
    except ValueError:
        check(True, f"{label} raises ValueError")
        return
    check(False, f"{label} raises ValueError")


def _actor(name: str, clip_role: str, *, alt: str = "", held: bool = False) -> dict:
    return mo.actor_row(name, "partner", clip_role, 170,
                        {"x": 1, "y": 0, "z": 2, "yaw": 0, "room_id": "", "level": 0},
                        access={"x": 1.5, "y": 0, "z": 2, "yaw": 90},
                        sequence=[mo.step("walk"), mo.step("loop", "pair", "hug")],
                        alt=alt, held=held)


def _blocks() -> tuple[dict, dict]:
    scene = mo.scene_block("int-1", "pair:hug:a", 0.6, 3.0, 100.0)
    pair = mo.pair_block("int-1", "hug", {"x": 2.0, "z": 3.0, "yaw": 45.0, "place_id": ""},
                         True, 4.0, None)
    return scene, pair


def _common(**over) -> dict:
    base = dict(issued_s=100.0, eta_s=104.0, flip_s=104.0, deadline_s=114.0,
                actors=[_actor("Ann", "a", alt="b"), _actor("Ben", "b", held=True)],
                target={"location_id": "", "execution_id": "x-1", "slot": "s-1",
                        "invite_id": "inv-1"},
                speed_m_s=1.4, gait="walk", status="approaching")
    base.update(over)
    return base


def part_k1() -> None:
    print("\n[K1] pair needs its pair and scene blocks")
    scene, pair = _blocks()
    raises("pair without pair block", lambda: mo.new_order("pair", scene=scene, **_common()))
    raises("pair without scene block", lambda: mo.new_order("pair", pair=pair, **_common()))
    order = mo.new_order("pair", scene=scene, pair=pair, **_common())
    check(order["kind"] == "pair" and order["scene"] == scene and order["pair"] == pair,
          "pair with both blocks: kind pair, the blocks on top")
    check("pair" in mo.KINDS and mo.KINDS == ("prop_action", "walk", "pair", "cancel"),
          f"KINDS = prop_action, walk, pair, cancel (got {mo.KINDS})")


def part_k2() -> None:
    print("\n[K2] scene_block clamps and rounds")
    hi = mo.scene_block("s", "k", 1.3, -1.0, 100.00049)
    check(hi["tempo"] == 1.0, f"tempo 1.3 -> 1.0, got {hi['tempo']}")
    check(hi["clip_s"] == 0.0, f"clip_s -1 -> 0, got {hi['clip_s']}")
    check(hi["clip_at_motion_s"] == 100.0, f"clip_at 100.00049 -> 100.0, got {hi['clip_at_motion_s']}")
    lo = mo.scene_block("s", "k", 0.05, 12.34567, 0.0)
    check(lo["tempo"] == 0.2, f"tempo 0.05 -> 0.2, got {lo['tempo']}")
    check(lo["clip_s"] == 12.346, f"clip_s 12.34567 -> 12.346, got {lo['clip_s']}")
    check(set(lo) == {"scene_id", "clip_key", "tempo", "clip_s", "clip_at_motion_s", "finales"}
          and lo["finales"] == {}, f"scene block keys, no finales -> {{}} (got {sorted(lo)})")
    fin = mo.finale_entry("fin-1", "pair", role="a", alt="", tempo=0.5, duration_s=2.4,
                          loop_count=2, started_s=101.2346)
    with_f = mo.scene_block("s", "k", 0.5, 1.0, 100.0, finales={"Ann": fin})
    got = with_f["finales"].get("Ann") or {}
    check(set(got) == {"id", "kind", "role", "alt", "tempo", "duration_s", "loop_count",
                       "started_motion_s"}, f"finale keys (got {sorted(got)})")
    check((got.get("id"), got.get("role"), got.get("loop_count"), got.get("started_motion_s"))
          == ("fin-1", "a", 2, 101.235), f"finale values (got {got})")
    solo = mo.finale_entry("fin-2", "solo")
    check(solo["role"] is None and solo["alt"] == "", f"solo finale: role None, alt '' (got {solo})")


def part_k3() -> None:
    print("\n[K3] the public view of a pair order")
    plain = mo.actor_row("Cid", "solo", "", 170, {"x": 0, "y": 0, "z": 0, "yaw": 0})
    check(plain.get("held") is False and plain.get("alt") == "",
          f"actor_row defaults held False, alt '' (got {plain.get('held')!r}, {plain.get('alt')!r})")
    scene, pair = _blocks()
    order = mo.new_order("pair", scene=scene, pair=pair, awaits="reaction",
                         **_common(status="waiting"))
    view = mo._public_view(order)
    check(view.get("scene") == scene and view.get("pair") == pair, "scene and pair are public")
    check("awaits" not in view, "no awaits")
    for key in ("execution_id", "slot", "invite_id"):
        check(key not in view["target"], f"no target.{key}")
    check(view["target"].get("location_id") == "", "target.location_id stays")
    ann, ben = view["actors"]
    check((ann.get("clip_role"), ann.get("alt"), ann.get("held")) == ("a", "b", False),
          f"Ann: clip_role a, alt b, held False (got {ann})")
    check((ben.get("clip_role"), ben.get("alt"), ben.get("held")) == ("b", "", True),
          f"Ben: clip_role b, alt '', held True (got {ben})")
    check("role" not in ann, "no actor role")


def part_t() -> None:
    print("\n[T] the stepped tempo")
    check(mo.TEMPO_STEP == 0.05, f"TEMPO_STEP 0.05 (got {mo.TEMPO_STEP})")
    published = 0.2
    revisions = []
    for beat in range(1, 21):
        new = round(0.2 + 0.8 * (2 * beat) / 100, 3)
        if mo.tempo_due(published, new):
            revisions.append(beat)
            published = new
        if beat == 3:
            check(not mo.tempo_due(0.2, new), f"beat 3: 0.248 vs 0.2, delta 0.048 -> none (new {new})")
    check(revisions == [4, 8, 12, 16, 20], f"revisions at beats 4, 8, 12, 16, 20 (got {revisions})")
    check(published == 0.52, f"last published 0.52 (got {published})")
    check(mo.tempo_due(0.97, 1.0), "0.97 -> 1.0: band edge, revision")
    check(not mo.tempo_due(1.0, 1.0), "1.0 -> 1.0: none")
    check(mo.tempo_due(0.23, 0.2), "0.23 -> 0.2: lower band edge, revision")


def main() -> int:
    for part in (part_k1, part_k2, part_k3, part_t):
        try:
            part()
        except Exception as exc:  # noqa: BLE001
            check(False, f"{part.__name__} raised {type(exc).__name__}: {exc}")
    if FAILURES:
        print(f"\nFAILED: {len(FAILURES)} check(s)")
        return 1
    print("\nall scene-order checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
