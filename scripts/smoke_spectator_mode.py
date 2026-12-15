#!/usr/bin/env python3
"""Spectator mode (2026-12-15): an admin without a character is the spectator.

Isolated storage + instance, the real routers behind the real auth gate (same
inline-threadpool harness as smoke_release_character.py). Expectations by hand:

World: location X with rooms r1 "Hall" and r2 "Kitchen", location Y that no
character knows. Utterances (oldest first, ids u1..u7):
  u1 Resident  X/r1 normal  "hello"
  u2 Cook      X/r2 normal  "kitchen talk"
  u3 Resident  X/r1 whisper "secret" -> Cook
  u4 Storyteller X/r1       "narration"
  u5 Resident  X/r1 private line (meta.private)
  u6 Resident  X/r1 quiet line (meta.quiet)
  u7 Cook      Y/""         "elsewhere"

A. admin A, no avatar: /play/worldmap -> spectator "admin", fogged False, Y listed.
   player P (released Resident, knows only X): spectator "lens", Y NOT listed.
B. /play/spectate/scene?location_id=X&room_id=r1 -> ids [u1,u3,u4,u5]
   (u2 other room, u6 quiet, u7 other location); u3 volume whisper with its
   content "secret" and addressees [Cook]; u4 meta.narrator True; room_name Hall.
   room_id="" -> [u1,u2,u3,u4,u5]. Unknown location -> 404.
C. anonymous -> 401, player P -> 403, admin A while playing Resident -> 409.
D. login: A released through "Spectate" (spectator flag) stays released;
   P released is restored; A playing Resident, then LOGGING OUT (a release
   without the spectator flag), gets Resident back at the next login.
E. motion_orders overseer: a non-travel order comes back as its public view
   (no awaits, target without execution_id, actor without role); before
   2026-12-15 it was None (plan E7 decision 5).
F. Watching: an admin connection without avatar watching X takes "scene" from
   a recorded utterance in X and from a private line in X, nothing from one in
   Y; it also matches AtLocation(X) (presence/orders reach it); a player
   connection with a forced watch=X takes nothing; the lease runs out
   WATCH_LEASE_S after the last read; rebind to an avatar clears the lease.

Usage: timeout 600 .venv/bin/python scripts/smoke_spectator_mode.py
"""
import asyncio
import os
import shutil
import sys
import tempfile
import atexit
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_tmp = tempfile.TemporaryDirectory(prefix="spectator-")
_storage = Path(tempfile.mkdtemp(prefix="spectator-world-"))
_instance = Path(tempfile.mkdtemp(prefix="spectator-instance-"))
atexit.register(shutil.rmtree, _storage, ignore_errors=True)
atexit.register(shutil.rmtree, _instance, ignore_errors=True)
os.environ["STORAGE_DIR"] = str(_storage)
os.environ["INSTANCE_DIR"] = str(_instance)
os.environ["ANIMATION_CLIPS_DIR"] = str(Path(_tmp.name) / "clips")
from app.core import paths
paths.init(_storage)
paths.init_instance(_instance)
from app.core import db, users, sessions, auth_dependency as auth, sync_topics, motion_orders
from app.models import account, perception_store
from app.routes import account as account_routes, play, auth as auth_routes
from fastapi import FastAPI
import httpx


async def inline(func, *args, **kwargs):
    return func(*args, **kwargs)
import fastapi.routing
import fastapi.dependencies.utils
fastapi.routing.run_in_threadpool = inline
fastapi.dependencies.utils.run_in_threadpool = inline
asyncio.to_thread = inline

db.init_schema()
from app.models import character, world as world_model
from app.core.keyed_lock import keyed_lock
from app.core.perception import STORYTELLER_SPEAKER

X = world_model.add_location("Spectated Hall", "A hall.", create_new=True)["id"]
world_model.update_location_position(X, 10, 20)
Y = world_model.add_location("Unknown Grotto", "Nobody knows it.", create_new=True)["id"]
world_model.update_location_position(Y, 400, 400)
r1 = world_model.add_room(X, "Hall", sync_world=False)["id"]
r2 = world_model.add_room(X, "Kitchen", sync_world=False)["id"]
for name, room in (("Resident", r1), ("Cook", r2)):
    with keyed_lock("character_profile", name):
        assert character.save_character_profile(name, {"name": name, "template": "human-default"}, create_new=True)
    character.save_character_current_location(name, X, _skip_compliance=True)
    character.save_character_current_room(name, room)
    character.set_known_locations(name, [X])

# Placing them wrote movement traces; the transcript below is exactly u1..u7.
with perception_store.transaction() as _conn:
    _conn.execute("DELETE FROM perceptions")
    _conn.execute("DELETE FROM utterances")


def utter(speaker, loc, room, content, volume="normal", addressees=(), meta=None):
    return perception_store.insert_utterance(
        ts=f"2026-12-15T10:00:{len(ids):02d}+00:00", speaker=speaker, location_id=loc,
        room_id=room, volume=volume, addressees=list(addressees), content=content, meta=meta)

ids = []
ids.append(utter("Resident", X, r1, "hello"))
ids.append(utter("Cook", X, r2, "kitchen talk"))
ids.append(utter("Resident", X, r1, "secret", volume="whisper", addressees=["Cook"]))
ids.append(utter(STORYTELLER_SPEAKER, X, r1, "narration"))
ids.append(utter("Resident", X, r1, "only for two", meta={"private": True}))
ids.append(utter("Resident", X, r1, "sits down", meta={"quiet": True}))
ids.append(utter("Cook", Y, "", "elsewhere"))
u1, u2, u3, u4, u5, u6, u7 = ids

admin = users.create_user("watcher", "test-password", role=users.ROLE_ADMIN)
player = users.create_user("player", "test-password", allowed_characters=["Resident"])
users.update_user(admin, settings={"avatar_released": True, "spectator": True, "default_character": "Resident"})
users.update_user(player, settings={"avatar_released": True, "default_character": "Resident"})

app = FastAPI()
for router in (account_routes.router, play.router, auth_routes.router):
    app.include_router(router)
app.middleware("http")(auth.auth_gate_middleware)
app.middleware("http")(auth.user_context_middleware)


async def main():
    T = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=T, base_url="http://f") as anon, \
            httpx.AsyncClient(transport=T, base_url="http://f") as a, \
            httpx.AsyncClient(transport=T, base_url="http://f") as p:
        a.cookies.set(sessions.SESSION_COOKIE_NAME, sessions.create_session(admin))
        p.cookies.set(sessions.SESSION_COOKIE_NAME, sessions.create_session(player))
        url = f"/play/spectate/scene?location_id={X}&room_id={r1}"

        # A
        m = (await a.get("/play/worldmap")).json()
        assert m["spectator"] == "admin" and m["fogged"] is False and m["avatar"] == "", m.get("spectator")
        assert Y in {loc["id"] for loc in m["locations"]}, "admin spectator is fogged"
        m = (await p.get("/play/worldmap")).json()
        assert m["spectator"] == "lens" and m["fogged"] is True, (m.get("spectator"), m.get("fogged"))
        assert Y not in {loc["id"] for loc in m["locations"]}, "player spectator saw an unknown place"

        # B
        r = await a.get(url + "&lang=en")
        assert r.status_code == 200, r.text
        body = r.json()
        got = [ln["id"] for ln in body["scene"]]
        assert got == [u1, u3, u4, u5], got
        whisper = body["scene"][1]
        assert whisper["volume"] == "whisper" and whisper["content"] == "secret", whisper
        assert whisper["addressees"] == ["Cook"], whisper
        assert body["scene"][2]["meta"]["narrator"] is True
        assert "narrator" not in body["scene"][0]["meta"]
        assert body["room_name"] == "Hall" and body["avatar"] == "", body["room_name"]
        assert body["present"] == ["Resident"], body["present"]
        whole = [ln["id"] for ln in (await a.get(f"/play/spectate/scene?location_id={X}")).json()["scene"]]
        assert whole == [u1, u2, u3, u4, u5], whole
        assert (await a.get("/play/spectate/scene?location_id=nowhere")).status_code == 404

        # C
        assert (await anon.get(url)).status_code == 401
        assert (await p.get(url)).status_code == 403
        users.update_user(admin, settings={"active_character": "Resident", "current_character": "Resident"})
        r = await a.get(url)
        assert r.status_code == 409 and r.json()["detail"] == "has_avatar", r.text
        m = (await a.get("/play/worldmap")).json()
        assert m["spectator"] == "" and m["fogged"] is True, "a playing admin is not a spectator"

        # D
        users.update_user(admin, settings={"avatar_released": True, "spectator": True,
                                           "default_character": "Resident"})
        assert (await anon.post("/auth/login", json={"username": "watcher", "password": "test-password"})).status_code == 200
        s = users.get_user_by_id(admin)["settings"]
        assert s.get("avatar_released") is True and account.get_active_character_for_user(admin) == "", s
        assert (await anon.post("/auth/login", json={"username": "player", "password": "test-password"})).status_code == 200
        assert users.get_user_by_id(player)["settings"]["avatar_released"] is False
        assert account.get_active_character_for_user(player) == "Resident"
        # A playing admin who logs out is NOT a spectator at the next login.
        users.update_user(admin, settings={"avatar_released": False, "spectator": False,
                                           "active_character": "Resident", "current_character": "Resident",
                                           "default_character": "Resident"})
        assert (await a.post("/auth/logout", headers={"sec-fetch-site": "same-origin"})).status_code == 200
        s = users.get_user_by_id(admin)["settings"]
        assert s.get("avatar_released") is True and not s.get("spectator"), s
        assert (await anon.post("/auth/login", json={"username": "watcher", "password": "test-password"})).status_code == 200
        assert account.get_active_character_for_user(admin) == "Resident", users.get_user_by_id(admin)["settings"]

    # E
    order = {"order_id": "o1", "revision": 1, "seq": 1, "kind": "prop_action", "status": "running",
             "awaits": ["x"], "target": {"execution_id": "e1", "slot": "s", "location_id": X},
             "actors": [{"name": "Resident", "role": "a", "clip_role": "sit"}]}
    view = motion_orders.for_observer("", order, (), overseer=True)
    assert view is not None, "overseer got no non-travel order"
    assert "awaits" not in view and "execution_id" not in view["target"] and "slot" not in view["target"]
    assert view["actors"] == [{"name": "Resident", "clip_role": "sit"}], view["actors"]
    assert motion_orders.visible("", order, (), overseer=True) is True

    # F
    watcher = sync_topics.register(admin, "t1", "", "", admin=True)
    playerc = sync_topics.register(player, "t2", "", "", admin=False)
    for c in (watcher, playerc):
        c.take()                     # drop the initial resync
    sync_topics.watch_user(admin, X)
    sync_topics.watch_user(player, X)
    assert watcher.watch == X and playerc.watch == ""
    playerc.watch = X                # forced: Watching must still refuse a player
    from app.core import perception
    perception.record_utterance(speaker="Cook", content="in Y", location_id=Y, room_id="")
    assert watcher.take() == ([], False), "Y line reached the X watcher"
    perception.record_utterance(speaker="Resident", content="in X", location_id=X, room_id=r1)
    topics, _ = watcher.take()
    assert "scene" in topics, topics
    assert "scene" not in playerc.take()[0]
    perception.record_private_line(recipients=["Resident"], content="psst", location_id=X, room_id=r1)
    assert "scene" in watcher.take()[0], "private line did not reach the watcher"
    sync_topics.notify("orders", to=sync_topics.AtLocation(X))
    assert watcher.take()[0] == ["orders"] and playerc.take()[0] == []
    now = sync_topics._clock()
    sync_topics._clock = lambda: now + sync_topics.WATCH_LEASE_S + 1
    try:
        sync_topics.notify("scene", to=sync_topics.Watching(X))
        assert watcher.take() == ([], False), "an expired lease still matched"
    finally:
        sync_topics._clock = __import__("time").monotonic
    sync_topics.watch_user(admin, X)
    sync_topics.rebind(watcher, "Resident", X)
    assert watcher.watch == ""
    sync_topics.unregister(watcher)
    sync_topics.unregister(playerc)
    print("PASS spectator mode: A fog, B transcript, C gate, D login/logout, E overseer, F watching")

asyncio.run(main())
