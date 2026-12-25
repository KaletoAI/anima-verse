"""World Dev free mode — roles (step 1 of the team mode).

A ROLE says who executes ONE turn of a run: a specialist with a narrow tool
set, its manual sections built into its system prompt, its own model and a
fresh history. The run itself does not change — one run, one frozen world,
one journal, per-turn undo, one Accept/Discard. The admin picks role and
model per turn (start and every follow-up); there is no planner and no
automatic chain in this step.

`general` is the free mode as it was before roles: every tool, no pinned
manual, the shared history. Its system prompt is `system.md`, rendered by
`world_dev_agent._render_system` — BYTE-IDENTICAL to the prompt before roles
existed (prompt-cache contract, `scripts/smoke_world_dev_roles.py`).

A specialist renders `world_dev_free/system_role.md` around its own
`role_<id>.md` (both overridable per world like every template): ONLY its
tools, its manual sections inline (rendered once into the system prompt —
cache-stable, never read through read_manual), and read_manual only for the
sections it has not pinned (absent when none remain). The loop ENFORCES the
tool set (`refusal`): a call outside the role is refused with an `error:`
line, nothing is written.

The membership table below is checked against the tool registry at import
(`_check_registry`): every name must exist, every WRITE tool must belong to
at least one specialist — a new write tool without a role fails the import of
this module (and so of the agent), it cannot drift silently.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.core import world_dev_tools  # noqa: F401 — registers the tools
from app.core.world_dev import read as wt_read, registry as wt

DEFAULT_ROLE = "general"
#: Longest handoff block (the newest turns are kept, older ones are dropped
#: with a one-line note) and the longest summary of one turn inside it.
HANDOFF_MAX_CHARS = 6000
HANDOFF_SUMMARY_CHARS = 1500

#: Read tools every specialist gets to orient itself and to finish.
_COMMON = ("world_overview", "list_catalog", "read_manual", "check_run", "delete_created")

#: Tools that exist only in a variant (`world_dev_variant`): a character sees
#: who is here, the builders also what is not as the base has it, and they decide.
_VARIANT_PEOPLE = ("variant_status", "list_variant_characters")
_VARIANT = _VARIANT_PEOPLE + ("preview_variant_sync", "list_variant_overrides", "list_variant_conflicts",
                             "resolve_variant_conflict", "reset_to_base", "sync_variant", "hide_base_object")


@dataclass(frozen=True)
class Role:
    id: str
    label: str
    description: str
    #: Tool names the role may call (None = every tool: `general`).
    tools: Optional[Tuple[str, ...]]
    #: Manual sections pinned into the system prompt.
    manuals: Tuple[str, ...] = ()
    #: The example call of the prompt's "Calling a tool" section — one of
    #: the role's own tools, so the prompt never names a tool it lacks.
    example: str = ""

    @property
    def specialist(self) -> bool:
        return self.tools is not None

    @property
    def remaining_manuals(self) -> Tuple[str, ...]:
        """Manual sections read_manual still offers (the unpinned ones)."""
        return tuple(s for s in wt.manual_sections() if s not in self.manuals)

    def tool_names(self) -> List[str]:
        """The tools this role may call in this world, in registry order
        (read_manual only while a section remains unpinned)."""
        if self.tools is None:
            return list(wt.available())
        own = set(self.tools)
        return [n for n in wt.available() if n in own
                and (n != "read_manual" or self.remaining_manuals)]

    def allows(self, tool: str) -> bool:
        return tool in self.tool_names()


ROLES: Dict[str, Role] = {r.id: r for r in (
    Role("general", "General",
         "Every tool, no pinned manual, the shared history — the free mode as before roles.",
         None),
    Role("terrain", "Terrain",
         "The ground: terrain kinds and areas, heights, world props and scatter, "
         "borders and the world edge, the look (atmosphere, far backdrop).",
         _COMMON + (
             "set_build_bounds", "find_locations", "map_region", "get_area",
             "check_enclosure", "find_props",
             "set_walk_bounds", "set_atmosphere", "set_atmosphere_zone", "delete_atmosphere_zone", "set_backdrop",
             "add_terrain_area", "update_terrain_area", "add_height_area",
             "update_height_area", "add_terrain_type", "update_terrain_type",
             "create_prop", "create_sign", "update_sign", "create_screen", "update_screen", "create_hologram", "update_hologram",
             "create_effect", "update_effect", "set_prop_motion",
             "place_viaduct", "update_viaduct", "add_train_line", "update_train_line", "delete_scenery",
             "add_flight_path", "update_flight_path",
             "place_world_prop", "update_world_prop",
             "set_prop_blocking", "set_prop_shelter", "delete_area", "delete_world_prop") + _VARIANT,
         ("map", "borders", "atmosphere"),
         '<tool name="map_region">{"min_x": -60, "min_z": -60, "max_x": 60, "max_z": 60}</tool>'),
    Role("places", "Places",
         "Locations, floor plans, hulls, backdrop buildings, furnishing, room props and lights.",
         _COMMON + (
             "set_build_bounds", "find_locations", "get_location", "map_region", "get_area",
             "find_props", "list_room_props", "check_lights",
             "create_location", "update_location", "place_location",
             "set_room_layout", "build_hull", "attach_sign", "detach_sign", "set_building_style",
             "place_building", "place_stack", "update_building", "delete_building", "promote_building",
             "furnish_rooms", "place_room_prop",
             "remove_room_prop", "move_room_prop", "add_room_item", "create_prop",
             "create_sign", "update_sign", "create_screen", "update_screen", "create_hologram", "update_hologram",
             "create_effect", "update_effect", "set_prop_motion",
             "place_viaduct", "update_viaduct", "add_train_line", "update_train_line", "delete_scenery",
             "add_flight_path", "update_flight_path",
             "set_prop_light", "place_light", "update_light", "delete_light",
             "set_prop_shelter") + _VARIANT,
         ("locations", "layout", "lights"),
         '<tool name="create_location">{"data": {"name": "Fisherman\'s Hut", '
         '"rooms": [{"name": "Main room"}]}, "x": 120, "z": -340}</tool>'),
    Role("characters", "Characters",
         "Characters, their homes and places, outfits and items, secrets, skills, naming.",
         _COMMON + (
             "find_locations", "get_location", "find_characters", "get_character",
             "describe_template", "check_character", "find_items",
             "create_character", "update_character", "set_address", "add_secret",
             "place_character", "set_skill", "create_item", "give_items") + _VARIANT_PEOPLE,
         ("characters", "homes", "naming"),
         '<tool name="find_characters">{"query": "smith"}</tool>'),
    Role("systems", "Systems",
         "Access rules, world events and quest templates.",
         _COMMON + (
             "find_locations", "get_location", "find_characters", "get_character",
             "find_items",
             "add_block_rule", "add_event", "create_quest_template",
             "update_quest_template", "create_item") + _VARIANT,
         ("systems",),
         '<tool name="find_locations">{"query": "market"}</tool>'),
)}


def _check_registry() -> None:
    """The role table against the tool registry (see the module docstring) —
    all of it, also what only some worlds have: no world is known yet."""
    for role in ROLES.values():
        if role.tools is None:
            continue
        unknown = sorted(set(role.tools) - set(wt.TOOLS))
        if unknown:
            raise RuntimeError(f"World Dev role {role.id!r} names unknown tools: {unknown}")
        bad = sorted(set(role.manuals) - set(wt.MANUAL_SECTIONS))
        if bad:
            raise RuntimeError(f"World Dev role {role.id!r} pins unknown manuals: {bad}")
    covered = {n for r in ROLES.values() if r.tools is not None for n in r.tools}
    orphans = sorted(n for n, s in wt.TOOLS.items() if s.write and n not in covered)
    if orphans:
        raise RuntimeError(f"World Dev write tools without a specialist role: {orphans}")


_check_registry()


def get_role(role_id: Optional[str]) -> Role:
    """The role by id; '' / None = `general`. ValueError for an unknown id."""
    rid = (role_id or "").strip().lower() or DEFAULT_ROLE
    role = ROLES.get(rid)
    if role is None:
        raise ValueError(f"unknown role {role_id!r} (allowed: {', '.join(ROLES)})")
    return role


def catalog() -> List[Dict[str, Any]]:
    """The roles for the UI: id, label, description, tool count, pinned manuals."""
    return [{"id": r.id, "label": r.label, "description": r.description,
             "tools": len(r.tool_names()), "manuals": list(r.manuals)}
            for r in ROLES.values()]


def refusal(role: Role, tool: str, args: Any) -> Optional[str]:
    """The `error:` line for a call this role may not make, else None."""
    if not role.specialist:
        return None
    if not role.allows(tool):
        return (f"error: {tool} is not a tool of the {role.label} role ({role.id}) — "
                "nothing was written. Use only the tools of your instructions; name "
                "what needs another tool under *left open* in your summary")
    if tool == "read_manual" and isinstance(args, dict) \
            and str(args.get("section") or "") in role.manuals:
        return (f"error: the manual section {args.get('section')!r} is already in your "
                "instructions in full — read it there")
    return None


def _names_in(text: str) -> set:
    return {n for n in wt.available()
            if re.search(r"(?<![A-Za-z0-9_])" + re.escape(n) + r"(?![A-Za-z0-9_])", text)}


def prompt_parts(role: Role, building_models: str = "hull") -> Dict[str, Any]:
    """Everything a specialist's system prompt is built from (the smoke
    reads the parts to check them one by one)."""
    from app.core import prompt_templates
    names = role.tool_names()
    remaining = role.remaining_manuals
    lines = wt.tool_list(names=names, summaries={
        "read_manual": "one manual section: " + ", ".join(remaining)})
    manuals = [{"section": s, "text": wt_read.render_manual(s).rstrip("\n")}
               for s in role.manuals]
    role_text = prompt_templates.render(f"world_dev_free/role_{role.id}.md",
                                        building_models=building_models).rstrip("\n")
    # Tool summaries and the shared manual sections cross-reference tools of
    # other roles; the prompt names them once as another role's work.
    shared = "\n".join(lines) + "\n" + "\n".join(m["text"] for m in manuals)
    foreign = sorted(_names_in(shared) - set(names))
    return {"tool_names": names, "tool_lines": lines, "manuals": manuals,
            "role_text": role_text, "remaining": remaining, "foreign": foreign}


def render_specialist(role: Role, building_models: str = "hull") -> str:
    """The system prompt of a specialist role (never of `general`)."""
    from app.core import prompt_templates
    from app.core.layout_prompt import world_setup_block
    if not role.specialist:
        raise ValueError("general renders system.md (world_dev_agent._render_system)")
    p = prompt_parts(role, building_models)
    return prompt_templates.render(
        "world_dev_free/system_role.md",
        world_setup_block=world_setup_block(),
        role_label=role.label,
        role_text=p["role_text"],
        example_call=role.example,
        tool_list="\n".join(f"- {line}" for line in p["tool_lines"]),
        manuals=p["manuals"],
        manual_sections=", ".join(p["remaining"]) if "read_manual" in p["tool_names"] else "",
        foreign_tools=", ".join(p["foreign"]),
        building_models=building_models)


def handoff_block(task: str, turns: Iterable[Dict[str, Any]],
                  include_task: bool = True) -> str:
    """The server-built handoff: the run's original task and, per earlier
    turn, role + model + how it ended + its final summary. Capped at
    HANDOFF_MAX_CHARS — the NEWEST turns are kept, the dropped ones counted."""
    entries: List[str] = []
    for t in turns:
        role = ROLES.get(str(t.get("role") or DEFAULT_ROLE))
        label = role.label if role else str(t.get("role") or "")
        outcome = str(t.get("outcome") or "")
        head = (f"- Turn {int(t.get('turn') or 0)} — {label}, model "
                f"{t.get('model') or '?'}")
        if outcome == "rolled_back":
            head += " — ROLLED BACK: every write of that turn was undone"
        elif outcome == "cut_by_budget":
            head += " — cut off by its budget; its writes are kept"
        summary = " ".join(str(t.get("summary") or "").split())
        if len(summary) > HANDOFF_SUMMARY_CHARS:
            summary = summary[:HANDOFF_SUMMARY_CHARS] + " …"
        entries.append(head + (f":\n  {summary}" if summary else ""))
    top = (f"Original task of this run:\n{(task or '').strip()}\n\n" if include_task else "")
    title = "Earlier turns of this run (written by other team members; their writes stand unless marked rolled back):\n"
    kept: List[str] = []
    size = len(top) + len(title)
    for e in reversed(entries):
        if kept and size + len(e) + 1 > HANDOFF_MAX_CHARS:
            break
        kept.append(e)
        size += len(e) + 1
    kept.reverse()
    dropped = len(entries) - len(kept)
    body = ((f"- ({dropped} older turn(s) left out)\n" if dropped else "")
            + "\n".join(kept))
    if not entries:
        return f"[Handoff]\n{top}".rstrip() + "\n[/Handoff]"
    return f"[Handoff]\n{top}{title}{body}\n[/Handoff]"
