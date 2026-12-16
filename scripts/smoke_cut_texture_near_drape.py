#!/usr/bin/env python3
"""A re-drape whose template is the same request re-posts the former answers (``garment_cut_texture.near_answers``).

Usage: ./.venv/bin/python scripts/smoke_cut_texture_near_drape.py

Live symptom (Glut, item_glut_schurz, 2026-12-13): every base change re-draped the apron, the new islands made a new
csig, and the front and back the owner had accepted with "Use this answer" (csig d5d84d74b334) were rendered again and
refused ("coverage 0.72 < 0.97"). The three drapes' templates agree at IoU 0.9984 / 0.9985.

Throwaway storage, no world, no hub. Fixture (atlas 1024): islands A = front rectangle (10, 10)-(500, 1000) and back
rectangle (520, 10)-(1010, 1000), two triangles each. A former record of csig S_A (islands sha "a", item "m", back "k",
prompt "p") with READY front (accepted) and back, its templates written by ``job_template`` of A, raw answers present.

Expected, derived by hand (shapes, not positions — ``job_frame`` may zoom a job onto its islands, a corner shape
survives any zoom):
  [1] islands B = A with the front's lower-right corner moved 2 px in (500, 1000) -> (498, 998): the front differs by
      a sliver of ~ (2 x 990) / 2 + (2 x 490) / 2 = 1 480 px of ~ 485 100 -> IoU ~ 0.997 >= 0.99; the back is
      unchanged -> 1.0. With current sha "b" and the record's item / back / prompt, csig S_B: both jobs come back,
      ``reused_from`` S_A, the front still ``accepted``, ``raw_from`` the former raw file.
  [2] islands C = A with the front cut to an L (its lower-right quarter gone, the rectangle split at (255, 505)):
      front IoU ~ 0.75 < 0.99 -> no front; the back (unchanged) still comes back.
  [3] another item picture ("m2"): the csig with the current islands differs -> nothing.
  [4] the former record's back is "rejected" -> only its front comes back.
  [6] islands D = A with the front's bottom raised 30 px (1000 -> 970; 2026-12-16, Kira's skirt: a layer under it
      changed, IoU 0.972 .. 0.986): front IoU = 490 x 960 / (490 x 990) = 0.9697 -> >= ``NEAR_TEMPLATE_IOU`` 0.95 ->
      both jobs come back (fails on 55556c1b6, where the limit was 0.99: only the back).
  [5] ``reused_jobs`` with islands: the near answers fill a job the current csig has not judged, and one whose FRESH
      render it rejected (the owner's accepted answer stands); one it rejected as a re-post (``reused_from``) is not
      taken again, and Redo (``only``) renders its job.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="near-drape-")
os.environ["STORAGE_DIR"] = TMP
from app.core import paths  # noqa: E402
paths.init(TMP)

from app.core import garment_cut_texture as ct  # noqa: E402

FAILS = []


def check(label, got, want):
    ok = got == want
    print(f"  {'OK  ' if ok else 'FAIL'} {label}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok:
        FAILS.append(label)


def rect(name, part, x0, y0, x1, y1):
    return {"name": name, "part": part, "verts_px": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
            "tris": [[0, 1, 2], [0, 2, 3]]}


def payload(front):
    return {"atlas_px": 1024, "px_per_cm": 10.0, "islands": front + [rect("back", 2, 520, 10, 1010, 1000)]}


A = payload([rect("front", 1, 10, 10, 500, 1000)])
B = payload([{"name": "front", "part": 1, "verts_px": [[10, 10], [500, 10], [498, 998], [10, 1000]],
              "tris": [[0, 1, 2], [0, 2, 3]]}])
C = payload([{"name": "front", "part": 1,
              "verts_px": [[10, 10], [500, 10], [500, 505], [255, 505], [255, 1000], [10, 1000]],
              "tris": [[0, 1, 2], [0, 2, 3], [0, 3, 4], [0, 4, 5]]}])

CHAR, ITEM = "Demo", "item_demo_apron"
folder = ct.cut_dir(CHAR)
folder.mkdir(parents=True, exist_ok=True)
S_A = ct.csig("a", "m", "k", "p")


def write_former(back_state="ready"):
    stem = ct._stem(CHAR, ITEM, S_A)
    parts = ct.split_islands(A)
    rec = {"csig": S_A, "islands_sha": "a", "item_sha": "m", "back_sha": "k", "prompt_sha": "p",
           "post_version": ct.cut_texture_post.POST_VERSION, "back_forced": False, "held": False,
           "sleeve_print": "plain", "fabric": {"prefill": [16, 16, 16]}, "created_at": "2026-12-13T15:32:49+00:00",
           "state": "ready",
           "jobs": {"front": {"state": "ready", "accepted": True, "accepted_over": "coverage 0.54 < 0.97"},
                    "back": {"state": back_state}}}
    for job in ("front", "back"):
        ct.job_template(A, parts, job, 1024, fill=(16, 16, 16)).save(ct._file(stem, f".template_{job}.png"))
        ct._file(stem, f".raw_{job}.png").write_bytes(b"raw " + job.encode())
    ct._file(stem, ".json").write_text(json.dumps(rec))
    ct._near_iou_cache.clear()


write_former()

print("[1] a re-drape with the same template")
S_B = ct.csig("b", "m", "k", "p")
got = ct.near_answers(CHAR, ITEM, S_B, B, "b", ["front", "back"])
check("both jobs", sorted(got), ["back", "front"])
check("from the former csig", {j: e.get("reused_from") for j, e in got.items()}, {"front": S_A, "back": S_A})
check("front stays accepted", got.get("front", {}).get("accepted"), True)
check("raw file", Path(got.get("front", {}).get("raw_from", "")).name, f"{ITEM}_{S_A}.raw_front.png")
check("IoU at or above the limit", all(e["near_iou"] >= ct.NEAR_TEMPLATE_IOU for e in got.values()), True)

print("[2] another shape")
S_C = ct.csig("c", "m", "k", "p")
got = ct.near_answers(CHAR, ITEM, S_C, C, "c", ["front", "back"])
check("only the unchanged back", sorted(got), ["back"])

print("[3] another item picture")
check("nothing", ct.near_answers(CHAR, ITEM, ct.csig("b", "m2", "k", "p"), B, "b", ["front", "back"]), {})

print("[4] a rejected former back")
write_former("rejected")
check("front only", sorted(ct.near_answers(CHAR, ITEM, S_B, B, "b", ["front", "back"])), ["front"])
write_former()

print("[6] a layer under the piece changed (IoU ~ 0.97)")
D = payload([rect("front", 1, 10, 10, 500, 970)])
got = ct.near_answers(CHAR, ITEM, ct.csig("d", "m", "k", "p"), D, "d", ["front", "back"])
check("both jobs", sorted(got), ["back", "front"])
check("front IoU between 0.95 and 0.99", 0.95 <= got.get("front", {}).get("near_iou", 0) < 0.99, True)

print("[5] reused_jobs")
reuse = ct.reused_jobs(CHAR, ITEM, S_B, ["front", "back"], islands=B, islands_sha="b")
check("both filled", sorted(reuse), ["back", "front"])
check("without islands: nothing", ct.reused_jobs(CHAR, ITEM, S_B, ["front", "back"]), {})
ct._file(ct._stem(CHAR, ITEM, S_B), ".json").write_text(json.dumps(
    {"csig": S_B, "jobs": {"front": {"state": "rejected", "reason": "coverage 0.72 < 0.97"}}}))
reuse = ct.reused_jobs(CHAR, ITEM, S_B, ["front", "back"], islands=B, islands_sha="b")
check("a FRESH front the current csig rejected: the accepted answer is tried", sorted(reuse), ["back", "front"])
ct._file(ct._stem(CHAR, ITEM, S_B), ".json").write_text(json.dumps(
    {"csig": S_B, "jobs": {"front": {"state": "rejected", "reused_from": S_A}}}))
reuse = ct.reused_jobs(CHAR, ITEM, S_B, ["front", "back"], islands=B, islands_sha="b")
check("a re-posted front the current csig rejected is not taken again", sorted(reuse), ["back"])
check("Redo front renders it", sorted(ct.reused_jobs(CHAR, ITEM, S_B, ["front", "back"], only="front", islands=B,
                                                     islands_sha="b")), ["back"])

print()
print("ALL OK" if not FAILS else f"{len(FAILS)} failure(s): {', '.join(FAILS)}")
sys.exit(1 if FAILS else 0)
