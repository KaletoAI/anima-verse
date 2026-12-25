#!/usr/bin/env python3
"""Smoke: every picture of the prop library has its own version, and what runs is asked for without the library.

Usage:
    ./.venv/bin/python scripts/smoke_prop_pictures.py

Throwaway storage, no server, no LLM, no image backend. The addresses the Game-Admin builds from these versions are
checked by ``smoke_prop_pictures.mjs``, the open page by the case "pictures" of ``smoke_admin_saving_browser.mjs``.

EXPECTED, BY HAND
 1. Three props A, B, C with a picture each; B gets a new one -> of the three ``source_version`` exactly B's changes.
 2. A second variant of B gets its own picture -> none of the three changes (the library shows the primary variant);
    in ``list_variants`` the variant 1 has a version that is not variant 0's. A new back view of variant 0 leaves the
    version of its front.
 3. A prop without a picture has the version "" and no address.
 4. ``generation_status`` with A's variants 2 and 0 and B's variant 1 running: pending [A, B] (sorted), the indices
    sorted, one stamp for each of the two. A picture stored for A moves A's stamp and leaves B's.
 5. It reads no record: with ``read_sidecar`` and ``list_props`` raising it still answers. Nothing runs -> all empty.
 6. ``GET /world/prop-status`` is a route of its own: a prop of the id "prop-status" or "pending" stays readable.
"""
import io
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
STORAGE = Path(tempfile.mkdtemp(prefix="prop-pictures-"))
os.environ["STORAGE_DIR"] = str(STORAGE)
os.environ["INSTANCE_DIR"] = str(STORAGE / "instance")

from app.core import paths  # noqa: E402

paths.init(STORAGE)

from PIL import Image  # noqa: E402

from app.core import props  # noqa: E402

FAILURES = []


def check(label, got, want):
    ok = got == want
    print(f"  [{'ok ' if ok else 'FAIL'}] {label}: got={got!r} want={want!r}")
    if not ok:
        FAILURES.append(label)


def store(pid, colour, variant=0, view="front"):
    time.sleep(0.01)      # two writes never share a clock tick
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), colour).save(buf, "PNG")
    assert props.save_source_image(pid, buf.getvalue(), variant, view=view)


def versions():
    return {p["id"]: p["source_version"] for p in props.list_props(full=True)}


def changed(before, after):
    return sorted(k for k in after if after[k] != before.get(k))


def main():
    a, b, c = (props.create_prop(name=n)["id"] for n in ("A chair", "B chair", "C chair"))
    for pid in (a, b, c):
        store(pid, (10, 20, 30))
    print("1) one finished prop changes one version")
    first = versions()
    store(b, (200, 20, 30))
    second = versions()
    check("changed", changed(first, second), [b])

    print("2) variants and views")
    props.add_variant(b)
    store(b, (1, 2, 3), variant=1)
    front = props.list_variants(b)[0]["images"]["front"]["version"]
    check("library", changed(second, versions()), [])
    check("variant 1 has its own", props.list_variants(b)[1]["images"]["front"]["version"] not in ("", front), True)
    store(b, (4, 5, 6), view="back")
    images = props.list_variants(b)[0]["images"]
    check("front after a new back", (images["front"]["version"] == front, images["back"]["version"] != front), (True, True))

    print("3) no picture")
    bare = props.create_prop(name="Bare")["id"]
    record = props.get_prop(bare)
    check("version, address", (record["source_version"], record["source_url"]), ("", ""))

    print("4) what runs")
    running = {props._gen_key(a, 2, "x"), props._gen_key(a, 0, "x"), props._gen_key(b, 1, "x")}
    props._generating.update(running)
    try:
        status = props.generation_status()
        check("pending", status["pending"], [a, b])
        check("variants", status["generating_variants"], {a: [0, 2], b: [1]})
        check("stamps", (sorted(status["stamps"]), all(status["stamps"].values())), ([a, b], True))
        store(a, (7, 7, 7))
        check("stamps that moved", changed(status["stamps"], props.generation_status()["stamps"]), [a])

        print("5) no record is read")
        kept = props.read_sidecar, props.list_props

        def boom(*_a, **_k):
            raise AssertionError("a record was read")
        props.read_sidecar = props.list_props = boom
        try:
            check("answers", props.generation_status()["pending"], [a, b])
        finally:
            props.read_sidecar, props.list_props = kept
    finally:
        props._generating.difference_update(running)
    check("nothing runs", props.generation_status(), {"pending": [], "generating_variants": {}, "stamps": {}})

    print("6) the route hides no prop")
    from app.routes import world
    first_match = {}
    from starlette.routing import Match
    for path in ("/world/prop-status", "/world/props/pending", "/world/props/prop-status"):
        scope = {"type": "http", "method": "GET", "path": path, "headers": []}
        first_match[path] = next(r.name for r in world.router.routes if r.matches(scope)[0] == Match.FULL)
    check("routes", list(first_match.values()), ["prop_status", "prop_detail", "prop_detail"])

    print("\nFAILED: " + ", ".join(FAILURES) if FAILURES else "\nOK")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        import shutil
        shutil.rmtree(STORAGE, ignore_errors=True)
