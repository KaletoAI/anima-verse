#!/usr/bin/env python3
"""Usage: ./.venv/bin/python scripts/smoke_clip_pack.py

One file with every library clip (app/core/clip_pack.py). Temporary storage only, no server, no network.

Library of the check, bodies chosen by hand:

    free/idle.fbx           "abc"     sha256 ba7816bf8f01cfea…
    free/female/walk.fbx    "xyz12"   5 bytes
    free/hug__a.fbx         "A"       a pair half
    free/hug__b.fbx         "BB"
    free/hug__b~wave.fbx    "CCC"     an alt half: listed under alt_clips
    licensed/idle.fbx       "LICENSED" 8 bytes: replaces the free idle in the listing (same rel)

So the pack holds 5 clips — the licensed idle, not the free one — with 8 + 5 + 1 + 2 + 3 = 19 body bytes, and

    offset of a clip = sum of the lengths before it, first 0
    file size        = 8 (magic) + 4 (index length) + index + 19 = the listing's "size"

Every url of the index is a url of the listing (clips + alt_clips), and the bytes behind it are the bytes the single
route serves. Nothing is written until the pack is asked for.

Address: its own v is immutable for a year; an old or missing v gets today's pack with no-cache; If-None-Match 304.
A changed clip moves the version and the pack of before is deleted (one file stays). A clip that is replaced while the
pack is written (the hook replaces it once, after the plan) never lands under the old index: the pack is started over.
An answer holds its pack open: a library change and the next request delete that file, the answer still sends all of it.
No clips: "pack" is None and the route 404.
"""
import asyncio
import json
import os
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FAILED = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f" — {detail}"))
    if not ok:
        FAILED.append(name)


def request(url="", etag=""):
    from starlette.requests import Request
    query = url.partition("?")[2]
    return Request({"type": "http", "method": "GET", "query_string": query.encode(),
                    "headers": [(b"if-none-match", etag.encode())] if etag else []})


def body_of(response):
    """The bytes an ASGI response sends."""
    out = []

    async def send(message):
        if message["type"] == "http.response.body":
            out.append(message.get("body", b""))

    async def receive():
        await asyncio.sleep(3600)

    asyncio.run(response({"type": "http", "method": "GET", "headers": []}, receive, send))
    return b"".join(out)


def read_pack(data):
    assert data[:8] == b"ANIMAPK1", data[:8]
    n = struct.unpack("<I", data[8:12])[0]
    rows = json.loads(data[12:12 + n])["clips"]
    base = 12 + n
    return rows, {r["url"]: data[base + r["offset"]:base + r["offset"] + r["length"]] for r in rows}, n


def main():
    with tempfile.TemporaryDirectory(prefix="clip-pack-") as tmp:
        root = Path(tmp)
        free, licensed = root / "clips", root / "licensed"
        os.environ["ANIMATION_CLIPS_DIR"] = str(free)
        os.environ["ANIMATION_CLIPS_LICENSED_DIR"] = str(licensed)
        from app.core import paths
        paths.init(root / "world")
        paths.init_instance(root / "instance")
        from app.core import animation_clips, clip_pack, db
        from app.routes import assets
        db.init_schema()
        (free / "female").mkdir(parents=True)
        licensed.mkdir()

        listing = assets.list_animation_clips()
        check("no clips: no pack in the listing", listing["pack"] is None, listing["pack"])
        check("no clips: the route is a 404", assets.get_animation_pack(request()).status_code == 404)

        bodies = {free / "idle.fbx": b"abc", free / "female" / "walk.fbx": b"xyz12", free / "hug__a.fbx": b"A",
                  free / "hug__b.fbx": b"BB", free / "hug__b~wave.fbx": b"CCC", licensed / "idle.fbx": b"LICENSED"}
        for path, data in bodies.items():
            path.write_bytes(data)
        animation_clips.reload_clip_caches()

        folder = root / "world" / ".cache" / "clip_pack"
        listing = assets.list_animation_clips()
        pack = listing["pack"]
        check("the listing writes no pack", not folder.exists())
        check("the address carries a version of 16 hex digits",
              pack["url"].startswith("/assets/animation-pack?v=") and len(pack["url"].rsplit("=", 1)[1]) == 16, pack)

        res = assets.get_animation_pack(request(pack["url"]))
        data = body_of(res)
        rows, clips, n = read_pack(data)
        urls = [c["url"] for c in listing["clips"] + listing["alt_clips"]]
        check("five clips, the listing's own urls in its order", [r["url"] for r in rows] == urls and len(urls) == 5, rows)
        check("the licensed idle replaces the free one", b"LICENSED" in clips.values() and b"abc" not in clips.values())
        check("offsets are the running sum of the lengths",
              [r["offset"] for r in rows] == [sum(r["length"] for r in rows[:i]) for i in range(5)], rows)
        check("19 body bytes, size as announced", len(data) == 8 + 4 + n + 19 == pack["size"], (len(data), pack["size"]))
        for url in urls:
            rel = url.split("?")[0].removeprefix("/assets/animation-clips/")
            single = body_of(assets.get_animation_clip(rel, request(url)))
            check(f"same bytes as the single route: {rel}", single == clips[url], (single, clips[url]))

        cache = "public, max-age=31536000, immutable"
        check("own version: immutable", res.headers["cache-control"] == cache, res.headers["cache-control"])
        for query in ("", "?v=0123456789abcdef"):
            other = assets.get_animation_pack(request("/x" + query))
            check(f"address '{query}': no-cache", other.headers["cache-control"] == "no-cache", other.headers["cache-control"])
        again = assets.get_animation_pack(request(pack["url"], res.headers["etag"]))
        check("If-None-Match: 304, still immutable", again.status_code == 304 and again.headers["cache-control"] == cache)
        check("not in the gzip allowlist", res.headers["content-type"] == "application/octet-stream")
        check("one pack file", len(list(folder.iterdir())) == 1, list(folder.iterdir()))

        def replace(path, data):
            tmp_file = path.with_name("." + path.name)
            tmp_file.write_bytes(data)
            os.replace(tmp_file, path)
            animation_clips.reload_clip_caches()

        replace(free / "hug__a.fbx", b"Z")
        moved = assets.list_animation_clips()["pack"]
        check("a changed clip of the same length moves the version", moved["url"] != pack["url"])
        data = body_of(assets.get_animation_pack(request(moved["url"])))
        check("the new pack holds the new clip", b"Z" in read_pack(data)[1].values())
        check("the pack of before is gone", [p.stem for p in folder.iterdir()] == [moved["url"].rsplit("=", 1)[1]],
              list(folder.iterdir()))

        # The library goes on between the answer and its body: the next request deletes the pack of the first.
        held = assets.get_animation_pack(request(moved["url"]))
        replace(free / "hug__a.fbx", b"Y")
        body_of(assets.get_animation_pack(request(assets.list_animation_clips()["pack"]["url"])))
        try:
            late = body_of(held)
        except Exception as exc:  # noqa: BLE001 — the old route answered 500 here
            late = repr(exc)
        check("an answer under way outlives its file", held.status_code == 200 and late == data, late if isinstance(late, str) else len(late))
        gone = assets.get_animation_pack(request(moved["url"]))
        check("the old address now answers with today's pack, not kept", gone.headers["cache-control"] == "no-cache"
              and b"Y" in read_pack(body_of(gone))[1].values())

        # A clip replaced between the plan and the copy.
        replace(free / "hug__a.fbx", b"Q")
        plan, calls = clip_pack._plan, []

        def racing():
            out = plan()
            calls.append(1)
            if len(calls) == 1:
                replace(free / "hug__b.fbx", b"NEW")
            return out

        clip_pack._plan = racing
        try:
            pack_now, version = clip_pack.open_pack()
        finally:
            clip_pack._plan = plan
        with pack_now:
            rows, clips, _ = read_pack(pack_now.read())
        import hashlib
        check("a race starts over: two plans", len(calls) == 2, calls)
        check("every body matches the version in its url",
              all(hashlib.sha256(b).hexdigest()[:16] == u.rsplit("=", 1)[1] for u, b in clips.items()))
        check("the raced clip is the new one", b"NEW" in clips.values())
        check("no stage file is left", [p.name for p in folder.iterdir()] == [f"{version}.pack"], list(folder.iterdir()))
    print("FAILED: " + ", ".join(FAILED) if FAILED else "all passed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
