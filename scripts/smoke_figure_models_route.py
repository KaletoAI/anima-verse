#!/usr/bin/env python3
"""Usage: ./.venv/bin/python scripts/smoke_figure_models_route.py

GET /play/figure-models?names=A&names=B: the model3d answers of several characters in one request. Temporary storage and
instance, the real app with its auth gate through a TestClient, no server process, no network.

Three characters without a model: Ada, Bram, Cleo. A player who owns none of them, and an admin. By hand:

[1] No session: 401, like the single route.
[2] The player asks for Ada and Bram: {"models": {"Ada": X, "Bram": Y}}, X and Y being exactly the JSON the single route
    GET /characters/<name>/model3d gives the same player. The admin gets the same two.
[3] A name asked for twice is answered once; an unknown one (also "../Ada") is left out, and leaves no folder behind.
[4] One character's answer fails: it is left out, the other one is there, the status stays 200.
[5] No name: {"models": {}}. 64 names are allowed, 65 are a 400.
[6] Both routes run the same function: replaced in routes/characters.py, both answers change. The answer is built and
    encoded off the event loop: the route is a plain def and returns a finished Response.
[7] At most 3 characters are worked on at a time, one less than the 4 of the pool the single route shares, so the
    avatar's own request is never behind the crowd: with 8 names and a stub that waits, the highest count is 3.
"""
import asyncio
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FAILED = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f" — {detail}"))
    if not ok:
        FAILED.append(name)


def main():
    with tempfile.TemporaryDirectory(prefix="figure-models-") as tmp:
        os.environ["STORAGE_DIR"] = str(Path(tmp) / "world")
        os.environ["INSTANCE_DIR"] = str(Path(tmp) / "instance")
        from app.core import paths
        paths.init(Path(tmp) / "world")
        from fastapi.responses import Response
        from fastapi.testclient import TestClient
        from app.core import users
        from app.models.character import save_character_profile
        from app.routes import characters, play
        from app.imagegen import probes
        probes.probe = lambda backends: None   # no network; a probe that ends between two calls changes the backend lists
        from app.server import app
        for name in ("Ada", "Bram", "Cleo"):
            assert save_character_profile(name, {"character_name": name}, create_new=True)
        users.create_user("models-admin", "smoke-password", role="admin")
        users.create_user("models-player", "smoke-password", role="user", allowed_characters=[])
        admin, player = TestClient(app), TestClient(app)
        for client, name in ((admin, "models-admin"), (player, "models-player")):
            assert client.post("/auth/login", json={"username": name, "password": "smoke-password"}).status_code == 200

        def ask(client, *names):
            return client.get("/play/figure-models", params=[("names", n) for n in names])

        check("[1] no session is a 401", ask(TestClient(app), "Ada").status_code == 401)

        singles = {n: player.get(f"/characters/{n}/model3d").json() for n in ("Ada", "Bram")}
        answer = ask(player, "Ada", "Bram")
        check("[2] the player gets the single route's objects", answer.status_code == 200 and answer.json() == {"models": singles},
              f"{answer.status_code} {answer.text[:300]}")
        check("[2] so does the admin", ask(admin, "Ada", "Bram").json() == {"models": singles})

        folders = sorted(p.name for p in (Path(tmp) / "world").rglob("*") if p.is_dir())
        answer = ask(player, "Ada", "Ada", "Nobody", "../Ada").json()
        check("[3] once per known name", answer == {"models": {"Ada": singles["Ada"]}}, str(answer)[:300])
        check("[3] no new folder", sorted(p.name for p in (Path(tmp) / "world").rglob("*") if p.is_dir()) == folders)

        real = characters.get_character_model3d
        try:
            def broken(name, request, preview_states=None):
                if name == "Ada":
                    raise RuntimeError("smoke: broken on purpose")
                return {"name": name}
            characters.get_character_model3d = broken
            answer = ask(player, "Ada", "Bram")
            check("[4] a failing one is left out", answer.status_code == 200 and answer.json() == {"models": {"Bram": {"name": "Bram"}}},
                  f"{answer.status_code} {answer.text[:300]}")

            running, most, gate = [0], [0], threading.Lock()

            def slow(name, request, preview_states=None):
                with gate:
                    running[0] += 1
                    most[0] = max(most[0], running[0])
                time.sleep(0.05)
                with gate:
                    running[0] -= 1
                return {"name": name}
            for i in range(5):
                assert save_character_profile(f"Extra {i}", {"character_name": f"Extra {i}"}, create_new=True)
            characters.get_character_model3d = slow
            crowd = ["Ada", "Bram", "Cleo"] + [f"Extra {i}" for i in range(5)]
            answer = ask(player, *crowd).json()
            check("[6] the single route's function answers", answer == {"models": {n: {"name": n} for n in crowd}}, str(answer)[:300])
            check("[7] three at a time", most[0] == 3, str(most[0]))
        finally:
            characters.get_character_model3d = real

        check("[5] no name", ask(player).json() == {"models": {}})
        check("[5] 64 names", ask(player, *[f"n{i}" for i in range(64)]).status_code == 200)
        check("[5] 65 names", ask(player, *[f"n{i}" for i in range(65)]).status_code == 400)
        route = getattr(play, "play_figure_models", None)
        check("[6] a plain def with a finished response", route is not None and not asyncio.iscoroutinefunction(route)
              and isinstance(route(request=None, names=[], user={}), Response))
    print("PASS" if not FAILED else f"FAILED: {len(FAILED)}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
