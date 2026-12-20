#!/usr/bin/env python3
"""The package capability ``section_view.art`` (``app/core/section_art.py``) and its route
``GET /play/section-art`` (contract docs/schnittstellen-3d.md § A1.10).

Usage:
    ./.venv/bin/python scripts/smoke_section_art.py

Fake contributors are registered through ``hooks.register_provider(..., multiple=True)``
under owners of this smoke and removed again. Storage is a temp dir (``paths.init`` before
the route module is imported); no world DB is read, no server runs.

Expected, derived by hand from the schema rules (keep what the schema allows, drop the rest;
a raising contributor counts as nothing; registration order is kept):

* no contributor -> {"version": 1, "channels": [], "parts": []}
* contributor A answers one channel {"ids": ["c1"], "up": "body_front", "rest_lumen": 0.5,
  "layers": [L1, L2, L3, L4]} with
    L1 polygon, 3 points, fill "#AABBCC", sharp, flatten
                                           -> kept, fill lower-cased "#aabbcc", sharp and flatten kept
    L2 polygon, 2 points                   -> dropped (a polygon needs 3)
    L3 polyline without stroke             -> dropped (a line needs a stroke)
    L4 ellipse center [1, 2] radii [0.5, 0.5], stroke "#ffffff", z "over", repeat {count 3.4, step 0.1}
                                           -> kept, repeat count rounded to 3
  -> 1 channel with 2 layers; "up" and "rest_lumen" kept; its "backdrop": "receiver" is kept
* a channel with an unknown backdrop word ("face") loses the word; a part's "backdrop" is no
  part field and is dropped
* the part's "capture": true (measure the part's outline from the owner's mesh) is kept; "capture" on a channel (c1 carries "capture": true) is no
  channel field and is dropped
* plus one part {"ops": ["p1"], "profile": [[0, 1], [0, 0, "tip"]], "fill": "#f1dcc0",
  "layers": [{"shape": "polygon", "points": [[0,0],[1,0],[0,1,"end"]], "fill": "#000000"}]}
    -> the profile is kept (2 points); the layer is dropped ("end" is a channel anchor,
       a part knows only fraction/tip/root) -> 1 part with 0 layers
* entries without ids / ops, or with an unknown up word -> the entry dropped / the word dropped
* contributor B raises, contributor C answers a list (not an object) -> both count as nothing
* contributor D (registered after A) answers one channel ["c2"] -> channels in order c1, c2
* etag: the same payload twice -> the same tag; one more layer -> a different tag
* the route: 200 with an ETag header and the payload; the same request with
  If-None-Match = that tag -> 304 with no body; it needs a signed-in user (Depends
  get_current_user) and its path is on no anonymous allowlist of auth_dependency
* after every smoke owner is unregistered -> no channels, no parts again
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILS = []
OWNERS = ("smoke_sa_a", "smoke_sa_b", "smoke_sa_c", "smoke_sa_d")


def check(label, got, want):
    ok = got == want
    print(("  OK   " if ok else "  FAIL ") + f"{label}: {got!r}" + ("" if ok else f" — expected {want!r}"))
    if not ok:
        FAILS.append(label)


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="smoke-section-art-")
    from app.core import paths
    paths.init(tmp)
    paths.init_instance(Path(tmp) / "instance")
    from app.core import hooks
    from app.core import section_art as sa

    def reset():
        for owner in OWNERS:
            hooks.unregister_owned_providers(owner)

    def reg(owner, fn):
        hooks.register_provider(sa.CAPABILITY, fn, owner=owner, multiple=True)

    check("capability name", sa.CAPABILITY, "section_view.art")
    reset()
    try:
        check("no contributor", sa.payload(), {"version": 1, "channels": [], "parts": []})

        answer_a = {
            "channels": [
                {"ids": ["c1"], "up": "body_front", "rest_lumen": 0.5, "backdrop": "receiver", "capture": True, "layers": [
                    {"shape": "polygon", "points": [[0, 1], [1, 1], [0, 2, "open"]], "fill": "#AABBCC",
                     "sharp": True, "flatten": True},
                    {"shape": "polygon", "points": [[0, 1], [1, 1]], "fill": "#000000"},
                    {"shape": "polyline", "points": [[0, 1], [1, 1]]},
                    {"shape": "ellipse", "center": [1, 2], "radii": [0.5, 0.5], "stroke": "#ffffff",
                     "z": "over", "repeat": {"count": 3.4, "step": 0.1}},
                ]},
                {"layers": []},
                {"ids": ["c9"], "up": "sideways", "backdrop": "face", "layers": []},
            ],
            "parts": [
                {"ops": ["p1"], "profile": [[0, 1], [0, 0, "tip"]], "fill": "#f1dcc0", "backdrop": "receiver", "capture": True, "layers": [
                    {"shape": "polygon", "points": [[0, 0], [1, 0], [0, 1, "end"]], "fill": "#000000"},
                ]},
            ],
        }
        reg("smoke_sa_a", lambda: answer_a)
        got = sa.payload()
        check("channel ids", [c["ids"] for c in got["channels"]], [["c1"], ["c9"]])
        c1 = got["channels"][0]
        check("c1 layers kept", [layer["shape"] for layer in c1["layers"]], ["polygon", "ellipse"])
        check("colour lower-cased", c1["layers"][0]["fill"], "#aabbcc")
        check("anchor kept", c1["layers"][0]["points"][2], [0.0, 2.0, "open"])
        check("sharp and flatten kept on a channel layer", (c1["layers"][0].get("sharp"), c1["layers"][0].get("flatten")), (True, True))
        check("repeat rounded", c1["layers"][1]["repeat"], {"count": 3, "step": 0.1})
        check("over kept", c1["layers"][1].get("z"), "over")
        check("up / rest lumen", (c1["up"], c1["rest_lumen"]), ("body_front", 0.5))
        check("unknown up word dropped", "up" in got["channels"][1], False)
        check("receiver backdrop kept on a channel", c1.get("backdrop"), "receiver")
        check("unknown backdrop word dropped", "backdrop" in got["channels"][1], False)
        check("no backdrop on a part", "backdrop" in got["parts"][0], False)
        check("capture kept on a part", got["parts"][0].get("capture"), True)
        check("no capture on a channel", "capture" in c1, False)
        part = got["parts"][0]
        check("part profile", part["profile"], [[0.0, 1.0], [0.0, 0.0, "tip"]])
        check("part layer with a channel anchor dropped", part["layers"], [])

        def boom():
            raise RuntimeError("broken contributor")
        reg("smoke_sa_b", boom)
        reg("smoke_sa_c", lambda: ["not", "an", "object"])
        reg("smoke_sa_d", lambda: {"channels": [{"ids": ["c2"], "layers": []}]})
        got2 = sa.payload()
        check("order and isolation", [c["ids"][0] for c in got2["channels"]], ["c1", "c9", "c2"])

        tag = sa.etag(got2)
        check("etag stable", sa.etag(sa.payload()), tag)
        reg("smoke_sa_d", lambda: {"channels": [{"ids": ["c2"], "layers": [
            {"shape": "polyline", "points": [[0, 1], [1, 1]], "stroke": "#ffffff"}]}]})
        check("etag follows the content", sa.etag(sa.payload()) != tag, True)

        # The route, called directly with a built request (no server, no session needed for the call itself).
        from starlette.requests import Request
        from app.routes import play

        def request(headers):
            return Request({"type": "http", "method": "GET", "path": "/play/section-art",
                            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]})

        first = play.play_section_art(request({}), _user={"id": 1})
        etag = first.headers.get("etag")
        check("route 200", first.status_code, 200)
        check("route etag = content hash", etag, f'"{sa.etag(sa.payload())}"')
        check("route no-cache", first.headers.get("cache-control"), "no-cache")
        second = play.play_section_art(request({"If-None-Match": etag}), _user={"id": 1})
        check("route 304", (second.status_code, second.body), (304, b""))

        import inspect
        src = inspect.getsource(play.play_section_art)
        check("route needs a signed-in user", "Depends(get_current_user)" in src, True)
        from app.core import auth_dependency as ad
        anon = inspect.getsource(ad)
        check("not on an anonymous allowlist", "section-art" in anon, False)
    finally:
        reset()
    check("after unregister", sa.payload()["channels"], [])
    print("FAIL" if FAILS else "ok", len(FAILS) or "")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
