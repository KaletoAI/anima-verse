#!/usr/bin/env python3
"""Smoke: the garment dialog has one draft, and one Save asks for at most one Build.

Usage:
    ./.venv/bin/python scripts/smoke_garment_save_once.py

No server, no GPU: the dialog's own draft (frontend/src/tabs/characters/garmentDraft.ts, bundled with esbuild and run by node)
says what its Save sends; the real routes of a temporary world take it. Writes of the character profile, writes of the item and
Build requests are counted; the Build itself is replaced by the counter.

EXPECTED, DERIVED BY HAND
Stored: every fit setting at its default (Auto, 0), a coat in mode own_mesh with slots [outer].
[1] Five changed fields (left sleeve fitted, trunk generated, allowance 6, depth 3, rot_x 2) -> ONE request, 1 profile write, 1 Build
    request, all five stored; the right sleeve, which nobody touched, is not sent.
[2] The same five one by one, as the dialog did before -> 5 requests, 5 writes, 5 Build requests.
[3] Five fields of both sides (the two sleeves and the depth; the back's piece view and the piece-only text) -> TWO requests,
    the item first: 1 item write, 1 profile write, 1 Build request. The item keeps its slots.
[4] Only the image choices changed -> 1 request, 1 item write, 0 profile writes, 0 Build requests.
[5] Said after a Save: "One Build is requested for it" exactly when the server requested one.
[6] The item is stored and the fit settings are refused -> exactly the fit fields failed. The fit settings alone refused, or the
    item refused -> the Save throws, and after a refused item nothing else is sent.
[7] The frontend posts to /fit-settings from one place; on the old code (pinned: d2ceaea6e) from at least three.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="garment-save-")
os.environ.update(STORAGE_DIR=TMP, INSTANCE_DIR=TMP, ANIMATION_CLIPS_DIR=str(Path(TMP) / "clips"))
from app.core import paths  # noqa: E402
paths.init(TMP)
paths.init_instance(TMP)
from app.core.db import init_schema  # noqa: E402
init_schema()

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app.core import figure_build, garment_fit_settings, garments  # noqa: E402
from app.core.auth_dependency import require_admin  # noqa: E402
from app.models import character, inventory  # noqa: E402
from app.routes.characters import router as characters_router  # noqa: E402
from app.routes.inventory import router as inventory_router  # noqa: E402

FAILS = []


def check(label, got, want):
    ok = got == want
    print(f"  {'OK  ' if ok else 'FAIL'} {label}" + ("" if ok else f": got {got!r}, want {want!r}"))
    if not ok:
        FAILS.append(label)


NODE = """
import { createRequire } from 'node:module';
import { join } from 'node:path';
const [root, dir, input] = process.argv.slice(2);
const esbuild = createRequire(join(root, 'frontend/package.json'))('esbuild');
const outfile = join(dir, 'draft.mjs');
await esbuild.build({ entryPoints: [join(root, 'frontend/src/tabs/characters/garmentDraft.ts')], outfile, bundle: true,
  format: 'esm', platform: 'neutral', logLevel: 'error' });
const m = await import('file://' + outfile);
const { garment, changed, answer } = JSON.parse(input);
const sent = [];
const send = (side) => async (body) => {
  sent.push([side, body]);
  if (answer[side] === null) throw new Error('refused');
  return answer[side];
};
let result = null, thrown = null;
try {
  result = await m.saveGarmentDraft(changed, garment, { piece: send('piece'), fit: send('fit') }, (s) => s);
} catch (e) { thrown = e.message; }
console.log(JSON.stringify({ draft: m.garmentDraftOf(garment), sent, result, thrown }));
"""
SCRIPT = Path(TMP) / "save.mjs"
SCRIPT.write_text(NODE)


def dialog(garment, changed, answer):
    """The dialog's Save over these changed fields: what it sends and what it says."""
    out = subprocess.run(["node", str(SCRIPT), str(ROOT), TMP,
                          json.dumps({"garment": garment, "changed": changed, "answer": answer})],
                         capture_output=True, text=True, check=False)
    if out.returncode:
        raise SystemExit(out.stderr)
    return json.loads(out.stdout)


app = FastAPI()
app.include_router(characters_router)
app.include_router(inventory_router)
app.dependency_overrides[require_admin] = lambda: {"role": "admin"}
client = TestClient(app)

character.save_character_profile("Demo", {"name": "Demo", "template": "human-roleplay"}, create_new=True)
coat = inventory.add_item("Coat", category="outfit_piece", outfit_piece={"slots": ["outer"], "mesh_mode": "own_mesh"})["id"]
inventory.add_to_inventory("Demo", coat)
URL = {"fit": ("POST", f"/characters/Demo/garments/{coat}/fit-settings"),
       "piece": ("PATCH", f"/inventory/items/{coat}/outfit-piece")}

counts = {}
real_profile, real_item = character.save_character_profile, inventory._save_items


def counted(key, real):
    def run(*args, **kwargs):
        counts[key] += 1
        return real(*args, **kwargs)
    return run


def requested(*_args, **_kwargs):
    counts["build"] += 1
    return True


def post(sent):
    """The requests at the real routes -> (statuses, profile writes, item writes, Build requests, last fit answer)."""
    counts.update(profile=0, item=0, build=0)
    codes, last = [], None
    with patch.object(character, "save_character_profile", counted("profile", real_profile)), \
            patch.object(inventory, "_save_items", counted("item", real_item)), \
            patch.object(figure_build, "request", requested):
        for side, body in sent:
            method, url = URL[side]
            r = client.request(method, url, json=body)
            codes.append(r.status_code)
            if side == "fit":
                last = r.json()
    return codes, counts["profile"], counts["item"], counts["build"], last


def reset():
    profile = character.get_character_profile("Demo")
    profile.pop(garment_fit_settings.SETTINGS_KEY, None)
    real_profile("Demo", profile)


def stored():
    return garment_fit_settings.fit_settings(character.get_character_profile("Demo"), coat)


INFO = garments.fit_settings_info("Demo", coat, "", "", character.get_character_profile("Demo"))
GARMENT = {"fit_settings": INFO, "piece_views": {"back": {"choice": "auto"}}, "ghost_text": {"choice": "auto"}}
ANSWER = {"piece": {"ok": True}, "fit": {"fit_settings": INFO, "build_requested": True}}

print("[1] five fields of the fit")
five = {"sleeves_left": "fitted", "trunk": "generated", "allowance": 6, "depth": 3, "rot_x": 2}
out = dialog(GARMENT, five, ANSWER)
check("the draft holds all five fields", [k in out["draft"] for k in five], [True] * 5)
check("one request with exactly them", out["sent"], [["fit", five]])
codes, profile_writes, item_writes, builds, last = post(out["sent"])
check("status, profile writes, item writes, Build requests", (codes, profile_writes, item_writes, builds), ([200], 1, 0, 1))
check("the server says it requested one", last["build_requested"], True)
now = stored()
check("all five stored", {k: now[k] for k in five}, five)
check("the right sleeve stays", now["sleeves_right"], "auto")

print("[2] one by one")
reset()
codes, profile_writes, _items, builds, _last = post([["fit", {k: v}] for k, v in five.items()])
check("five requests, five writes, five Build requests", (codes, profile_writes, builds), ([200] * 5, 5, 5))

print("[3] five fields of both sides")
reset()
both = {"sleeves_left": "fitted", "sleeves_right": "fitted", "depth": 3, "view_back": "generated", "ghost_text": "plain"}
choices = {"piece_views": {"back": "generated"}, "ghost_text": "plain"}
out = dialog(GARMENT, both, ANSWER)
check("the item first, then the fit", [[side, body if side == "fit" else dict(sorted(body.items(), reverse=True))]
                                      for side, body in out["sent"]],
      [["piece", dict(sorted(choices.items(), reverse=True))],
       ["fit", {"sleeves_left": "fitted", "sleeves_right": "fitted", "depth": 3}]])
codes, profile_writes, item_writes, builds, _last = post(out["sent"])
check("status, profile writes, item writes, Build requests", (codes, profile_writes, item_writes, builds), ([200, 200], 1, 1, 1))
piece = inventory.get_item(coat)["outfit_piece"]
check("the item has the choices and its slots", (piece.get("piece_views"), piece.get("ghost_text"), piece["slots"]),
      ({"back": "generated"}, "plain", ["outer"]))

print("[4] only image choices")
out = dialog(GARMENT, {"view_back": "worn"}, ANSWER)
codes, profile_writes, item_writes, builds, _last = post(out["sent"])
check("status, profile writes, item writes, Build requests", (codes, profile_writes, item_writes, builds), ([200], 0, 1, 0))

print("[5] what is said")
SAID = "One Build is requested for it"
check("requested", SAID in dialog(GARMENT, five, ANSWER)["result"]["message"], True)
quiet = {**ANSWER, "fit": {"fit_settings": INFO, "build_requested": False}}
check("not requested", SAID in dialog(GARMENT, five, quiet)["result"]["message"], False)

print("[6] refused")
out = dialog(GARMENT, both, {**ANSWER, "fit": None})
check("exactly the fit fields failed", sorted(out["result"]["failed"]), ["depth", "sleeves_left", "sleeves_right"])
check("the fit alone refused throws", dialog(GARMENT, five, {**ANSWER, "fit": None})["thrown"], "refused")
out = dialog(GARMENT, both, {**ANSWER, "piece": None})
check("the item refused: thrown, nothing else sent", (out["thrown"], len(out["sent"])), ("refused", 1))

print("[7] one place posts")
NEEDLE = "/fit-settings`"
now_in = [p.name for p in (ROOT / "frontend/src").rglob("*.ts*") if NEEDLE in p.read_text()]
check("today", now_in, ["WardrobeGarment.tsx"])
old_in = subprocess.run(["git", "grep", "-l", "fit-settings`", "d2ceaea6e", "--", "frontend/src"], cwd=ROOT,
                        capture_output=True, text=True, check=False).stdout.split()
check("before: at least three files", len(old_in) >= 3, True)

if FAILS:
    raise SystemExit(f"FAILED: {len(FAILS)}")
print("ALL OK")
