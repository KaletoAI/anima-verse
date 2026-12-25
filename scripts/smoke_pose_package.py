#!/usr/bin/env python3
"""The pose catalog field ``requires_package``: a pose can belong to a package, and no menu names it while
that package is not active, or while the package says that a character cannot do it at all
(``participation.NOT_OFFERED``). Against a temporary world and a private copy of the shared catalog only.

Usage: ./.venv/bin/python scripts/smoke_pose_package.py

Fixture. Place type ``stand`` (needs no place). Solo: ``standing`` (default, no package), ``posing`` (package
"fixture_pack"). Pairs with a complete clip: ``hug`` (no package), ``duet`` (package "fixture_pack"). A, B and C
stand in the open 1 m apart. "active" = the package is in the registry.

[1] FIELD. Loader: duet "fixture_pack", hug "". package_active: hug yes, duet no, an unknown key yes (nothing to
    ask); with the package registered duet yes.
[2] INACTIVE. Of the pairs hug alone is left: partner_poses, the verb's tool text and menu, the player's options, the
    shared activities, the NPC's pair menu, the place offer ("Anywhere here"). Of the solo poses standing alone:
    the player's own poses, the NPC's menu. check_can_pair(A, B, duet) names the reason (an invitation that was
    open when the package went), the player's ask is a 400, no invitation.
[3] ACTIVE: every list has both.
[4] NOT OFFERED. The package answers no_capability for duet as soon as B takes part. Lists of A: both. Lists of B
    (tool text, menu, pair menu, place offer, shared activities): hug alone. The refusal of an unknown action names to
    B hug alone. The scene of A and C: both; of A and B: one of the two is not enough for a pair -> hug alone.
    The player A: both poses, and not_offered = {B: [duet]} beside C, who is not listed.
[5] ROUTE. PUT duet "" removes the field, "other-pack" stores it although no such package is there (it may be
    installed later), "../x" and a non-string -> 400; a save without the field leaves it; POST and the approval of a
    candidate store it; the rows of GET /poses carry it ("" when not stored).
[6] NOT REACHED BY OTHER WAYS. Place type "mat" (needs a place) whose only pose is ``stretching`` (package); the room
    has one mat place and one furniture piece. The fake embedding gives the text "strike it" the vector of the alias
    "posing" and of nothing else (every other alias is orthogonal: score 0, below any threshold).
    Package not active: the place offer has no "Mat" row (a row without a pose says nothing) and the player's places
    are the furniture alone (it has ``poses: []`` by design). The name resolves exactly, free text falls back to the
    default. The decision's question: one group is left with poses (stand), so it asks the entries at once -> hug,
    none, standing. A model that answers "posing" all the same is not followed. Nobody strikes it: the setter returns
    False and writes nothing, SetActivity refuses by name (solo and pair), every shape of the player's click is a 400.
    Active: the row "- Mat (free): stretching", the place with that pose, "strike it" -> posing, two groups to ask
    ("Mat: stretching" beside stand), stand has duet, hug, none, posing, standing, and the setter writes posing.
    Then the package goes: a pose already held keeps its key, its words may still change; after standing it is refused.
    The player's own field agrees: with posing held "Posing: at the crowd" is accepted. The words are stored as typed,
    the pose's name included, because the field shows them and sends them again: the second send of what
    get_effective_activity shows leaves (posing, "Posing: at the crowd"). The same two sends with the package
    active, where the embedding finds the pose by its name in the text (the fake one: any text with "posing" in it).
    "Stretching" (inactive too, not the held one) is a 400 whose detail names the reason "pose_inactive".
"""
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FAILS = []
PACK = "fixture_pack"


def check(label, got, want):
    ok = got == want
    print(f"  {'ok  ' if ok else 'FAIL'} {label}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok:
        FAILS.append(label)


def status_of(fn, *args):
    from fastapi import HTTPException
    try:
        fn(*args)
    except HTTPException as e:
        return e.status_code
    return 200


def refusal_of(fn, *args):
    from fastapi import HTTPException
    try:
        fn(*args)
    except HTTPException as e:
        return e.status_code, e.detail.get("reason") if isinstance(e.detail, dict) else e.detail
    return None


def main():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["STORAGE_DIR"] = os.environ["INSTANCE_DIR"] = tmp
        from app.core import paths
        paths.init(tmp)
        paths.init_instance(tmp)
        from app.core.db import init_schema
        init_schema()
        from app.core import pose_catalog as pc
        original = pc.catalog_path
        private = Path(tmp) / "pose_catalog.json"
        private.write_text(json.dumps({
            "groups": {"stand": {"label": "Stand", "default": "standing", "needs_place": False}},
            "entries": {"standing": {"prompt": "standing", "animation": "idle", "group": "stand", "_default": True}}}))
        pc.catalog_path = lambda axis: private if axis == "pose" else original(axis)
        pair = {"group": "stand", "participants": 2, "places": 2}
        pc.replace_world_entries("pose", {
            "posing": {"prompt": "posing", "animation": "idle", "group": "stand", "requires_package": PACK},
            "hug": {"prompt": "hug", "animation": "hug", **pair},
            "duet": {"prompt": "duet", "animation": "duet", "requires_package": PACK, **pair}})
        pc.reload_catalogs()
        from app.models.character import save_character_profile, set_character_pos
        for name, x in (("A", 10.0), ("B", 11.0), ("C", 12.0)):
            save_character_profile(name, {"template": "human-default"}, create_new=True)
            set_character_pos(name, x, 10.0)
        try:
            with patch("app.core.animation_clips.pair_kinds", return_value=["duet", "hug"]), \
                    patch("app.core.animation_clips.role_counts", return_value={"hug": 2, "duet": 2}), \
                    patch("app.core.animation_clips.clip_meta", return_value={"duration_s": 2.0}), \
                    patch("app.core.hooks.get_provider", return_value=lambda *a, **k: "InteractWith"), \
                    patch("app.models.account.get_active_character", return_value="A"), \
                    patch("app.routes.play._require_avatar", return_value="A"), \
                    patch("plugins.interact.undertakings._available", return_value=True):
                run(pc, tmp)
        finally:
            pc.catalog_path = original
            pc.reload_catalogs()

    print("\nFAILED: " + ", ".join(FAILS) if FAILS else "\nall checks passed")
    return 1 if FAILS else 0


def run(pc, tmp):
    from app.core import interaction_engine as IE, npc_actions, participation, places
    from app.core.hooks import register_provider, unregister_owned_providers
    from app.plugins import registry
    from app.plugins.context import PluginContext
    from app.routes import play, poses as R
    from plugins.interact.skill import InteractSkill
    from plugins.interact.undertakings import shared_activity_options
    verb = InteractSkill({}, PluginContext("interact"))

    def on():
        registry.register_package(registry.Package(id=PACK, dir=Path(tmp), manifest={}))

    def pairs(text_or_keys):
        return [k for k in ("duet", "hug") if k in text_or_keys]

    def lists_of(name):
        """The pairs that the prompts of one character name."""
        with patch("app.core.prop_actions.prompt_block", return_value=""):
            offer = places.room_offer(name, "", "")
        return {"tool text": pairs(verb.as_tool(character_name=name).description),
                "menu": pairs(verb.decision_menu(name)),
                "npc": pairs(npc_actions._pair_pose_keys([name])),
                "shared": pairs(shared_activity_options(name)),
                "place offer": pairs(offer)}

    def all_lists(keys):
        return {k: keys for k in ("tool text", "menu", "npc", "shared", "place offer")}

    def options():
        with patch("app.routes.play._interact_blocked", return_value=""), \
                patch("app.models.character.get_character_current_location", return_value="loc1"), \
                patch("app.models.character.get_character_current_room", return_value="r1"):
            return play.play_interact_options(user={})

    print("[1] field")
    cat = pc.get_catalog("pose")
    check("loader", (cat["duet"]["requires_package"], cat["hug"]["requires_package"]), (PACK, ""))
    check("inactive", [pc.package_active(k) for k in ("hug", "duet", "nope")], [True, False, True])
    on()
    check("active", pc.package_active("duet"), True)
    registry.unregister_package(PACK)

    print("[2] package not active")
    check("partner_poses", IE.partner_poses(), [("hug", "hug")])
    check("lists of A", lists_of("A"), all_lists(["hug"]))
    check("the player's pairs", [p["key"] for p in options()["poses"]], ["hug"])
    check("the player's own poses", [p["key"] for p in play.solo_poses_payload()["poses"]], ["standing"])
    check("the NPC's own poses", npc_actions._solo_pose_keys(), ["standing"])
    check("hug may start", IE.check_can_pair("A", "B", "hug"), "")
    check("duet may not", IE.check_can_pair("A", "B", "Duet"), "'duet' is not available in this world")
    with patch("app.routes.play._interact_blocked", return_value=""):
        check("the player's ask", status_of(play._play_interact_sync, {"partner": "B", "pose": "duet"}), 400)
    check("no invitation", IE.pending_invites_for("B"), [])

    print("[3] package active")
    on()
    check("partner_poses", sorted(IE.partner_poses()), [("duet", "duet"), ("hug", "hug")])
    check("lists of A", lists_of("A"), all_lists(["duet", "hug"]))
    check("the player's pairs", sorted(p["key"] for p in options()["poses"]), ["duet", "hug"])
    check("the player's own poses", [p["key"] for p in play.solo_poses_payload()["poses"]], ["posing", "standing"])
    check("the NPC's own poses", sorted(npc_actions._solo_pose_keys()), ["posing", "standing"])
    check("duet may start", IE.check_can_pair("A", "B", "duet"), "")

    print("[4] not offered to B")
    register_provider(participation.CAPABILITY, lambda kind, key, members, *a, **k:
                      {"reason": "no_capability", "message": "x"} if key == "duet" and "B" in members else "",
                      owner="t_not", multiple=True)
    check("lists of A", lists_of("A"), all_lists(["duet", "hug"]))
    check("lists of B", lists_of("B"), all_lists(["hug"]))
    with patch("app.core.pose_catalog.resolve_to_catalog", return_value=("standing", "")):
        refusal = str(verb.execute(json.dumps({"agent_name": "B", "partner": "A", "action": "juggling"})))
    check("the refusal to B", refusal, "Error: 'juggling' is not a two-person action. Known: hug.")
    check("scene A, C", sorted(npc_actions._pair_pose_keys(["A", "C"])), ["duet", "hug"])
    check("scene A, B", npc_actions._pair_pose_keys(["A", "B"]), ["hug"])
    got = options()
    check("the player's pairs", (sorted(p["key"] for p in got["poses"]), got["not_offered"]),
          (["duet", "hug"], {"B": ["duet"]}))
    unregister_owned_providers("t_not")

    print("[5] route")

    def put(value):
        return status_of(R._update_entry_sync, "duet", "pose", {}, {"requires_package": value})

    def stored(key="duet"):
        return pc.world_entries("pose")[key].get("requires_package")
    check("other-pack", (put("other-pack"), stored()), (200, "other-pack"))
    check("refused", (put("../x"), put(3), stored()), (400, 400, "other-pack"))
    R._update_entry_sync("duet", "pose", {}, {"prompt": "two together"})
    check("left alone", stored(), "other-pack")
    check("cleared", (put(""), "requires_package" in pc.world_entries("pose")["duet"]), (200, False))
    body = {"axis": "pose", "prompt": "x", "animation": "idle", "group": "stand", "store": "world", "requires_package": PACK}
    R._create_entry_sync({}, dict(body, key="waving"))
    check("created", stored("waving"), PACK)
    pc.record_candidate("pose", "juggling", "", None)
    R._approve_candidate_sync({}, dict(body, key="juggling", raw_text="juggling"))
    check("approved", stored("juggling"), PACK)
    rows = {r["key"]: r["requires_package"] for r in R.list_entries(axis="pose", _={}, set_id="")["entries"]}
    check("rows", (rows["waving"], rows["duet"]), (PACK, ""))
    registry.unregister_package(PACK)
    # The route checks above wrote entries of their own: back to the fixture, plus the mat.
    pc.replace_world_entries("pose", {
        "posing": {"prompt": "posing", "animation": "idle", "group": "stand", "requires_package": PACK},
        "stretching": {"prompt": "stretching", "animation": "idle", "group": "mat", "requires_package": PACK},
        "hug": {"prompt": "hug", "animation": "hug", "group": "stand", "participants": 2, "places": 2},
        "duet": {"prompt": "duet", "animation": "duet", "group": "stand", "participants": 2, "places": 2,
                 "requires_package": PACK}})
    shared = pc.catalog_path("pose")
    document = json.loads(shared.read_text())
    document["groups"]["mat"] = {"label": "Mat", "default": "stretching", "needs_place": True}
    shared.write_text(json.dumps(document))
    pc.reload_catalogs()
    room = [{"id": "m1", "label": "Mat", "group": "mat", "capacity": 1, "slots": [[0.0, 0.0, 0.0]], "source": "marker"},
            {"id": "p1", "label": "Sofa", "group": "stand", "capacity": 1, "slots": [[1.0, 0.0, 0.0]], "source": "prop"}]
    with patch("app.core.places.room_places", return_value=room), \
            patch("app.core.places.occupancy", return_value={}), \
            patch("app.core.places.where", return_value=("loc1", "r1")), \
            patch("app.core.prop_actions.prompt_block", return_value=""):
        other_ways(pc, on)


def other_ways(pc, on):
    from app.core import decision, decision_points, places
    from app.models.character import (get_character_profile, get_effective_activity, set_pose_intent,
                                      set_pose_key_detail)
    from app.plugins import registry
    from app.plugins.context import PluginContext
    from app.routes import play
    from plugins.set_pose.skill import SetPoseSkill
    set_pose = SetPoseSkill({"enabled": True}, PluginContext("set_pose"))

    def embed(text):
        return [1.0, 0.0] if text in ("posing", "strike it") else [0.0, 1.0]

    def mat_rows():
        return [line for line in places.room_offer("A", "loc1", "r1").splitlines() if "Mat" in line]

    def clickable():
        return [(p["id"], [pose["key"] for pose in p["poses"]]) for p in play._play_places_sync()["places"]]

    def resolved(text):
        return pc.resolve_to_catalog(text, "pose", _embed=embed)

    def held():
        return get_character_profile("A").get("pose_key") or ""

    def typed_twice(label):
        """The player types new words for the held pose, then sends what the field shows."""
        text = "Posing: at the crowd"
        with patch("app.core.embedding.embed", lambda t, **_: [1.0, 0.0] if "posing" in t.lower() else [0.0, 1.0]):
            for nth in ("typed", "sent again"):
                check(f"held pose, {label} package, {nth}",
                      (status_of(play._play_set_activity_sync, {"activity": text}), held(),
                       get_character_profile("A").get("pose_flavor")), (200, "posing", "Posing: at the crowd"))
                text = get_effective_activity("A")

    def struck(**call):
        return str(set_pose.execute(json.dumps({"agent_name": "A", **call})))

    print("[6] not reached by other ways: package not active")
    check("place offer", mat_rows(), [])
    check("the player's places", clickable(), [("p1", [])])
    check("exact name", resolved("posing"), ("posing", "exact"))
    check("free text", resolved("strike it"), ("standing", "fallback"))
    questions, then = decision_points.catalog_questions("pose")
    check("question", (list(questions), sorted(questions["entry"].options) if "entry" in questions else [], then),
          (["entry"], ["hug", "none", "standing"], None))
    answer = decision.Decision(answers={"entry": decision.Answer("posing", None, 0.9, {})})
    with patch("app.core.decision.is_active", return_value=True), patch("app.core.decision.decide", return_value=answer), \
            patch("app.core.decision.record_outcome"), patch("app.core.decision.mark_taken"):
        check("a model's answer", resolved("strike it"), ("standing", "fallback"))
    check("setter", (set_pose_intent("A", "posing"), held()), (False, ""))
    refusal = "Error: '{}' is not available in this world. Pick a pose key from the list."
    check("SetActivity", struck(pose="posing", detail="for a photo"), refusal.format("posing"))
    check("SetActivity, a pair", struck(pose="duet"), refusal.format("duet"))
    check("the player's clicks", [status_of(play._play_set_activity_sync, body) for body in (
        {"pose_key": "posing"}, {"activity": "Posing"}, {"place_id": "m1", "pose": "stretching"})], [400] * 3)
    check("nothing written", held(), "")

    print("[6] package active")
    on()
    check("place offer", mat_rows(), ["- Mat (free): stretching"])
    check("the player's places", clickable(), [("m1", ["stretching"]), ("p1", [])])
    check("free text", resolved("strike it"), ("posing", "embedding"))
    questions, then = decision_points.catalog_questions("pose")
    check("groups", (sorted(questions["group"].options), questions["group"].options["mat"]),
          (["mat", "stand"], "Mat: stretching"))
    check("entries of stand", sorted(then({"group": decision.Answer("stand", None, 0.9, {})})["entry"].options),
          ["duet", "hug", "none", "posing", "standing"])
    check("setter", (set_pose_intent("A", "posing"), held()), (True, "posing"))
    typed_twice("active")
    registry.unregister_package(PACK)
    check("held pose, new words", (set_pose_key_detail("A", "posing", "waving at the crowd"), held()), ("posing", "posing"))
    typed_twice("inactive")
    check("another one", refusal_of(play._play_set_activity_sync, {"activity": "Stretching"}), (400, "pose_inactive"))
    set_pose_intent("A", "standing")
    check("not again", (set_pose_intent("A", "posing"), held()), (False, "standing"))


if __name__ == "__main__":
    sys.exit(main())
