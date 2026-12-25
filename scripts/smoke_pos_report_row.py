#!/usr/bin/env python3
"""The foreign avatar's report stamp in the world-map row (plan E4, Task 6).

Usage: ./.venv/bin/python scripts/smoke_pos_report_row.py

Every accepted ``POST /play/pos`` report of an avatar is noted process-locally
(``app/core/avatar_reports``) with the TECHNICAL clock (``time.monotonic`` of
``app.routes.play``, faked here) — never the motion clock, which stands still
while the world is frozen (decision 10). Every row of ``build_worldmap_payload``
carries ``pos_report`` = ``{n, at_s, reason}`` while the row's ``pos`` (2 places)
is the noted point, else null. Throwaway storage; reports go straight into
``avatar_position.judge_report`` under the avatar lock (as smoke_pos_origin.py does).

Seed (wilderness, no location): walker at (0.5, 0.5), viewer at (1, 1), npc at
(2, 2); the viewer has explored the 64 m cell (0, 0) around all of them, so its
fogged view shows all three rows.

Hand-derived expectations:
  [R1] walker reports (1.5, 0.5) "tick" at clock 100.0 (the first report: no
       step baseline) -> accepted; the walker row seen by the viewer carries
       {n: 1, at_s: 100.0, reason: "tick"}.
  [R3] the npc row -> null (no avatar ever reported for it).
  [R4] walker reports (100, 0.5) at clock 102.0: 98.5 m in 2.0 s is far past the
       step allowance max(5 m floor, 3 x 1.5 m/s x 2 s) = 9 m -> 409 too_far
       (8.4 m at the 1.4 m/s walk of 2026-12-10, 20.4 m at the 3.4 m/s before);
       the block stays {n: 1, at_s: 100.0, reason: "tick"}.
  [R2] an admin writer moves the walker to (3, 0.5) (set_character_pos): the row
       pos (3, 0.5) is not the noted (1.5, 0.5) -> null.
  [R5] the walker reports where it stands, (3, 0.5) at 150.0 -> accepted, n 2.
       Building the map with the stamp costs exactly the SQL statements of a
       build whose row_block always answers None (no lookup per row): equal
       statement counts on the connection's trace callback.
  [R6] world frozen (motion_time() stands): reports at clock 200.0 to
       (3.5, 0.5) and 202.0 to (4.5, 0.5) (50 s and 2 s after the last ACCEPTED
       report at 150.0 -> both inside the allowance; 2.0 s > the 1.5 s tick
       throttle) -> {n: 3, at_s: 200.0} then {n: 4, at_s: 202.0}: n differs,
       at_s rises, motion_time() equal before and after.
  [R7] unfrozen; report (5.5, 0.5) "stop" at 300.0 -> {n: 5, at_s: 300.0,
       reason: "stop"}; then release_character for the walker's user: the walker
       is not avatar-only, so its pos stays (5.5, 0.5) — and pos_report is null.
  The three other ways an avatar goes back to the server drop the stamp the same
  way (review Important 1; the forget lives in apply_presence_transition and the
  reaper). Before each, the user takes the walker over again and it reports a
  "stop" 10 s after the previous one, 1 m further (inside the allowance):
  forget dropped the whole entry in R7, so every report after a release counts
  from n 1 again (the client tells reports apart by the pair (n, at_s)).
  [R8] (6.5, 0.5) at 310.0 -> {n: 1, at_s: 310.0, reason: "stop"}; /auth/logout
       -> pos kept, null.
  [R9] (7.5, 0.5) at 320.0 -> {n: 1, at_s: 320.0, ...}; switch to "viewer"
       (set_active_character, the write of /account/switch-character) -> null.
  [R10] (8.5, 0.5) at 330.0 -> {n: 1, at_s: 330.0, ...}; reap_orphaned_avatars (the user has
       no session row) clears active_character -> pos kept, null.
"""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_tmp = tempfile.TemporaryDirectory(prefix="pos-report-row-")
os.environ["STORAGE_DIR"] = _tmp.name
os.environ["INSTANCE_DIR"] = str(Path(_tmp.name) / "instance")
os.environ["ANIMATION_CLIPS_DIR"] = str(Path(_tmp.name) / "clips")
from app.core import paths
paths.init(_tmp.name)
paths.init_instance(Path(_tmp.name) / "instance")
from app.core import db
db.init_schema()
from app.core import avatar_position
from app.core import users, auth_dependency as auth
from app.core.keyed_lock import keyed_lock
from app.core.exploration import mark_explored
from app.core.timeutils import motion_time
from app.core.worldmap_payload import build_worldmap_payload
from app.models.character import save_character_profile, set_character_pos, get_character_pos
from app.models.world import set_world_frozen
from app.core import avatar_reports
from app.models.account import reap_orphaned_avatars, set_active_character
from app.routes import account as account_routes, auth as auth_routes
from starlette.requests import Request
from starlette.responses import Response

failures = []


def check(label, got, want):
    ok = got == want
    print(f"{'PASS' if ok else 'FAIL'} {label}: {got!r}" + ("" if ok else f" (expected {want!r})"))
    if not ok:
        failures.append(label)


for name in ("walker", "viewer", "npc"):
    with keyed_lock("character_profile", name):
        assert save_character_profile(name, {"name": name}, create_new=True)
set_character_pos("walker", 0.5, 0.5)
set_character_pos("viewer", 1.0, 1.0)
set_character_pos("npc", 2.0, 2.0)
mark_explored("viewer", 1.0, 1.0)


def report(x, z, clock, reason="tick"):
    with patch.object(avatar_position.time, "monotonic", return_value=clock), avatar_position.pos_lock("walker"):
        try:
            return avatar_position.judge_report("walker", {"x": x, "z": z, "reason": reason})
        except avatar_position.PositionRefused as exc:
            return exc.status_code


def rows():
    return {c["name"]: c for c in build_worldmap_payload("viewer")["characters"]}


def block(name):
    return rows()[name].get("pos_report", "absent")


print("[R1] an accepted tick")
check("R1 accepted", report(1.5, 0.5, 100.0).get("ok"), True)
check("R1 walker row", block("walker"), {"n": 1, "at_s": 100.0, "reason": "tick"})
print("[R3] an NPC row")
check("R3 npc row", block("npc"), None)
print("[R4] a refused report")
check("R4 refused", report(100.0, 0.5, 102.0), 409)
check("R4 block unchanged", block("walker"), {"n": 1, "at_s": 100.0, "reason": "tick"})
print("[R2] an admin move")
set_character_pos("walker", 3.0, 0.5)
check("R2 admin move clears", block("walker"), None)

print("[R5] no extra statement per row")
check("R5 accepted", report(3.0, 0.5, 150.0).get("ok"), True)   # an entry again (n 2); the two others none


def statements():
    seen = []
    conn = db.get_connection()
    conn.set_trace_callback(seen.append)
    try:
        build_worldmap_payload("viewer")
    finally:
        conn.set_trace_callback(None)
    return len(seen)


build_worldmap_payload("viewer")
build_worldmap_payload("viewer")
with_field = statements()
with patch.object(avatar_reports, "row_block", lambda name, pos: None):
    without = statements()
again = statements()
check("R5 statements with the stamp = without it", (with_field, again), (without, without))

print("[R6] frozen world, technical clock")
set_world_frozen(True)
m0 = motion_time()
check("R6 report 1", report(3.5, 0.5, 200.0).get("ok"), True)
b1 = block("walker")
check("R6 report 2", report(4.5, 0.5, 202.0).get("ok"), True)
b2 = block("walker")
check("R6 motion clock stands", motion_time(), m0)
check("R6 first block", b1, {"n": 3, "at_s": 200.0, "reason": "tick"})
check("R6 second block", b2, {"n": 4, "at_s": 202.0, "reason": "tick"})
set_world_frozen(False)

print("[R7] release forgets the stamp")
uid = users.create_user("walkerplayer", "test-password", allowed_characters=["walker"])
users.update_user(uid, settings={"active_character": "walker", "current_character": "walker",
                                 "default_character": "walker"})
check("R7 stop accepted", report(5.5, 0.5, 300.0, "stop").get("ok"), True)
check("R7 block before release", block("walker"), {"n": 5, "at_s": 300.0, "reason": "stop"})
user = users.get_user_by_id(uid)
token = auth.current_user_ctx.set(user)
try:
    out = account_routes.release_character(user=user)
finally:
    auth.current_user_ctx.reset(token)
check("R7 released", out.get("previous_character"), "walker")
check("R7 pos kept", get_character_pos("walker"), {"x": 5.5, "z": 0.5})
check("R7 block after release", block("walker"), None)


def take_over():
    users.update_user(uid, settings={"active_character": "walker", "current_character": "walker",
                                     "default_character": "walker", "avatar_released": False})


def as_user(fn):
    u = users.get_user_by_id(uid)
    tok = auth.current_user_ctx.set(u)
    try:
        return fn()
    finally:
        auth.current_user_ctx.reset(tok)


print("[R8] logout forgets the stamp")
take_over()
check("R8 stop accepted", report(6.5, 0.5, 310.0, "stop").get("ok"), True)
check("R8 block before logout", block("walker"), {"n": 1, "at_s": 310.0, "reason": "stop"})
req = Request({"type": "http", "method": "POST", "path": "/auth/logout", "headers": [], "query_string": b""})
check("R8 logout", as_user(lambda: auth_routes.logout(req, Response())).get("status"), "success")
check("R8 pos kept", get_character_pos("walker"), {"x": 6.5, "z": 0.5})
check("R8 block after logout", block("walker"), None)

print("[R9] switching to another avatar forgets the stamp")
take_over()
check("R9 stop accepted", report(7.5, 0.5, 320.0, "stop").get("ok"), True)
check("R9 block before switch", block("walker"), {"n": 1, "at_s": 320.0, "reason": "stop"})
as_user(lambda: set_active_character("viewer"))
check("R9 pos kept", get_character_pos("walker"), {"x": 7.5, "z": 0.5})
check("R9 block after switch", block("walker"), None)

print("[R10] the reaper forgets the stamp")
take_over()
check("R10 stop accepted", report(8.5, 0.5, 330.0, "stop").get("ok"), True)
check("R10 block before reap", block("walker"), {"n": 1, "at_s": 330.0, "reason": "stop"})
reap_orphaned_avatars()   # the user has no session row at all -> its avatar is freed
check("R10 freed", (users.get_user_by_id(uid).get("settings") or {}).get("active_character"), "")
check("R10 pos kept", get_character_pos("walker"), {"x": 8.5, "z": 0.5})
check("R10 block after reap", block("walker"), None)

print(f"pos_report row: {len(failures)} failures")
_tmp.cleanup()
raise SystemExit(bool(failures))
