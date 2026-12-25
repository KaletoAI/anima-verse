"""World Dev free mode — the tool registry the agent works through.

The tools stand in the other modules of this package; app/core/world_dev_tools.py loads them and fixes their order.
``available()`` loads that index itself, so the tools it answers are always complete; whoever reads TOOLS directly imports the
index first. Plan docs/superpowers/plans/2026-11-22-world-dev-free-mode.md,
spec docs/superpowers/specs/2026-11-22-world-dev-free-mode-design.md ("Tools").

ONE ENTRY POINT. run_tool() runs one tool call and journals it as one step
(world_dev_runs): kind "read" for a read tool, "write" for a write that may
have stored something, "refused" for a call the tool turned down. The ONE
refusal mapping lives in run_tool(): ValueError (incl. CharacterNameError),
bulk_edit.GoneError, a 4xx HTTPException and ToolRefusal become ok=False with
a one-line "error: ..."; every other exception propagates — that is a hard
failure for the run manager.

WRITE PROTOCOL (every write tool). Under the writer's lock: read "before"
from storage -> _Step.begin (with the inverse when the target is known) ->
write inside _Step.writing -> attach the target id and the exact inverse as
soon as they exist -> re-read -> complete(written). before/written are
always STORAGE reads, in the shapes world_dev_undo documents (diff_keys maps
for a location update, position_of for a placement, the full re-read row for
an area). When the writer raises, _Step.writing reconciles against storage
INSIDE the same lock span: what was stored keeps its kind "write" and gets
its inverse attached (undo only sees writes); nothing stored means kind
"refused". A reconcile that itself fails leaves the row pending, which the
undo reports as "may have written".

Before the run's first write the safety backup is taken once
(world_dev_backup.take_backup + world_dev_runs.set_backup) — lazily, a run
that only reads makes none; a backup that fails is a hard failure (a run
never writes without one).

Every input is type-checked BEFORE the first write: a core writer such as
world_ops.create_location_with_extras calls .strip() on fields AFTER
add_location has stored the row, so a wrong type would otherwise leave a
half-written place behind.

Never call run_tool() inside an open db.transaction() — the journal helpers
open their own connections.
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core import world_dev_runs as wr
from app.core import write_gate
from app.core.log import get_logger

logger = get_logger("world_dev_tools")

#: Longest result a READ tool returns (the model's context is the budget).
MAX_RESULT_CHARS = 1500
#: Longest list a read tool returns before "… N more — narrow the query".
MAX_LIST_LINES = 30

#: Manual sections read_manual offers (templates
#: shared/templates/llm/world_dev_free/manual_<section>.md, Task 7).
MANUAL_SECTIONS = ("locations", "layout", "map", "borders", "atmosphere", "lights", "weather", "characters",
                   "homes", "naming", "systems", "signs", "buildings", "motion")
#: The section only a variant has (``manual_sections``).
VARIANT_SECTION = "variants"


class ToolRefusal(Exception):
    """A tool turned its input down — returned to the model, not a failure."""


@dataclass
class ToolCtx:
    run_id: str
    turn: int


@dataclass
class ToolSpec:
    name: str
    write: bool
    signature: str
    summary: str
    fn: Callable[["_Step", Dict[str, Any]], str]
    #: A reference read (manual section, template schema): the agent history
    #: keeps its result whole instead of shrinking it.
    pinned: bool = False
    #: Whether the tool exists in the world this process runs (None = in every one). Asked at each use, see ``available``.
    only_in: Optional[Callable[[], bool]] = None


@dataclass
class ToolResult:
    ok: bool
    line: str
    wrote: bool
    #: The journal row of this call (the UI merges live step events into the
    #: journal list by it).
    seq: Optional[int] = None


#: Every registered tool, also those that do not exist in this world: whoever offers, lists or runs tools asks ``available``.
TOOLS: Dict[str, ToolSpec] = {}


def _tool(name: str, write: bool, signature: str, summary: str, pinned: bool = False,
          only_in: Optional[Callable[[], bool]] = None):
    def deco(fn):
        TOOLS[name] = ToolSpec(name, write, signature, summary, fn, pinned, only_in)
        return fn
    return deco


def available() -> Dict[str, ToolSpec]:
    """The tools of this world, in registry order. One that is not among them is an unknown tool."""
    from app.core import world_dev_tools  # noqa: F401 — registers every tool; not at the top, it imports this module
    return {name: spec for name, spec in TOOLS.items() if spec.only_in is None or spec.only_in()}


def manual_sections() -> Tuple[str, ...]:
    """The manual sections of this world."""
    return (*MANUAL_SECTIONS, VARIANT_SECTION) if write_gate.applies() else MANUAL_SECTIONS


def _manual_summary() -> str:
    return "one manual section: " + ", ".join(manual_sections())


# ── Journal step ─────────────────────────────────────────────────────────

_BACKED_UP: set = set()


def _ensure_backup(run_id: str) -> None:
    """Take the run's safety backup once, before its first write."""
    if run_id in _BACKED_UP:
        return
    run = wr.get_run(run_id)
    if run is None:
        raise KeyError(f"unknown world-dev run: {run_id}")
    if not run.get("backup_path"):
        from app.core.world_dev_backup import take_backup
        wr.set_backup(run_id, take_backup(run_id))
    _BACKED_UP.add(run_id)


class _Step:
    """The journal row of one tool call (created lazily by the tool)."""

    def __init__(self, ctx: ToolCtx, tool: str, args: Dict[str, Any], first: Optional["_Step"] = None):
        """``first``: the step of the call, for a further row it writes."""
        self.ctx = ctx
        self.tool = tool
        self.args = args
        self.seq: Optional[int] = None
        self.kind: Optional[str] = None
        self.done = False
        self.writing_started = False
        self.target_kind: Optional[str] = None
        self.target_id: Optional[str] = None
        self.inverse_op: Optional[str] = None
        #: In a variant: the target before the write (None = not known), and what the rows of the call say about it (world_dev_variant).
        self.before: Optional[Dict[Any, Any]] = {}
        self.marks: List[str] = first.marks if first is not None else []
        #: What a tool that hands over to another one adds to the line of the write (world_dev_variant).
        self.adds = ""

    def prepare(self) -> None:
        """The backup before the first write — called OUTSIDE the writer's
        lock, so a large copy never blocks other world writes."""
        _ensure_backup(self.ctx.run_id)

    def begin(self, target_kind: str, target_id: Optional[str] = None,
              inverse: Optional[dict] = None) -> int:
        _ensure_backup(self.ctx.run_id)
        # Deferred before wr.begin: should begin raise or the step refuse
        # without writing, the character simply stays deferred until the turn
        # ends — harmless, the release replays whatever was suppressed.
        self._defer_media(target_kind, target_id)
        # The element's media baseline at the run's first touch — before the
        # write (create-inverse = created by the run, plan Task 4).
        self._note_media_touch(target_kind, target_id, inverse)
        # Not at the top: world_dev_variant imports this package.
        from app.core import world_dev_variant
        self.before = world_dev_variant.look(target_kind, target_id)
        self.seq = wr.begin(self.ctx.run_id, self.ctx.turn, "write", self.tool,
                            self.args, target_kind, target_id, inverse)
        self.kind = "write"
        self.target_kind = target_kind
        self._note_target(target_id, inverse)
        return self.seq

    def _note_target(self, target_id: Optional[str], inverse: Optional[dict]) -> None:
        if target_id:
            self.target_id = str(target_id)
        if isinstance(inverse, dict) and inverse.get("op"):
            self.inverse_op = str(inverse["op"])

    def attach(self, target_id: Optional[str], inverse: Optional[dict],
               before: Any = None) -> None:
        wr.attach(self.ctx.run_id, self.seq, target_id, inverse, before)
        self._note_target(target_id, inverse)
        self._defer_media(self.target_kind, target_id)
        self._note_media_touch(self.target_kind, target_id, inverse)

    def _note_media_touch(self, target_kind: Optional[str], target_id: Optional[str],
                          inverse: Optional[dict]) -> None:
        """``world_dev_media.note_touch`` for a location / character target,
        and for an item target the touch of every character wearing it
        (``note_item_touch`` — an edited shared piece re-plans its wearers'
        media). Never raises: a fingerprint error must not refuse the tool."""
        if target_kind in ("location", "character") and target_id:
            from app.core import world_dev_media
            world_dev_media.note_touch(self.ctx.run_id, str(target_kind), str(target_id), inverse)
        elif target_kind == "item" and target_id:
            from app.core import world_dev_media
            world_dev_media.note_item_touch(self.ctx.run_id, str(target_id), inverse)

    def _defer_media(self, target_kind: Optional[str], target_id: Optional[str]) -> None:
        """A character the step writes gets no automatic render until the turn
        ends (``world_dev_media.defer``, plan 2026-11-25-world-dev-free-media
        Task 2) — set BEFORE the write, so no trigger it reaches arms one."""
        if target_kind == "character" and target_id:
            from app.core import world_dev_media
            world_dev_media.defer(str(target_id), self.ctx.run_id)

    def complete(self, written: Any, line: str, kind: Optional[str] = None) -> None:
        """The line is stored with its mark: the journal, the panel and the model read the same."""
        if kind is None and not line.startswith("failed: "):
            # Not at the top: world_dev_variant imports this package.
            from app.core import world_dev_variant
            mark = world_dev_variant.mark_of_write(self.target_kind, self.target_id, self.before)
            self.marks.append(mark)
            line = world_dev_variant.marked(line, self.adds + mark)
        wr.complete(self.ctx.run_id, self.seq, written, line, kind)
        if kind:
            self.kind = kind
        self.done = True

    @contextlib.contextmanager
    def writing(self, reconcile: Callable[[], Optional[Tuple[str, dict, Any]]]):
        """Run the writer; on ANY exception reconcile against storage. Used
        INSIDE the writer's lock span, so nothing foreign can land between
        the failed write and the reconcile. reconcile() returns
        (target_id, inverse, written) when something was stored, else None."""
        self.writing_started = True
        try:
            yield
        except BaseException as exc:
            try:
                found = reconcile()
            except Exception as rec_exc:  # noqa: BLE001 — the row stays pending
                logger.error("world-dev %s#%s: reconcile after a failed write "
                             "failed: %s", self.ctx.run_id, self.seq, rec_exc,
                             exc_info=True)
                raise exc
            text = _error_text(exc)
            if found is not None:
                target_id, inverse, written = found
                self.attach(target_id, inverse)
                self.complete(written, f"failed: {text}")
            else:
                self.complete(None, f"error: {text}", kind="refused")
            raise

    @property
    def wrote(self) -> bool:
        return self.seq is not None and self.kind == "write"

    def kept_note(self) -> str:
        """What a refused call left stored — told to the model so it neither
        retries into a duplicate nor forgets the half-written target."""
        kind = str(self.target_kind or "")
        what, fixer = _KEPT_HINTS.get(kind, (kind or "target", ""))
        ident = self.target_id or "?"
        if (self.inverse_op or "").startswith("delete_"):
            return (f"; partly written: {what} {ident} exists — "
                    + (f"fix it with {fixer} or " if fixer else "")
                    + f"remove it with delete_created{{kind: {kind}, id: {ident}}}")
        return (f"; partly written: {what} {ident} was changed in part — "
                f"read it again before the next change")


#: target kind -> (how the result line names it, the tool that fixes it)
_KEPT_HINTS = {"location": ("location", "update_location"),
               "terrain": ("terrain area", "update_terrain_area"),
               "height": ("height area", "update_height_area"),
               "character": ("character", "update_character"),
               "world_prop": ("world prop", "update_world_prop"),
               "world_light": ("world light", "update_light"),
               "scenery": ("viaduct, train line or flight path", "delete_scenery"),
               "walk_bounds": ("walk bounds", "set_walk_bounds"),
               "world_setting": ("world setting", "set_atmosphere / set_atmosphere_zone / set_backdrop"),
               "prop": ("library prop", "set_prop_blocking"),
               "terrain_type": ("terrain kind", ""),
               "building_style": ("building style", "set_building_style"),
               "variant_sync": ("the sync with the base", ""),
               "item": ("item", ""),
               "relationship": ("form of address", "set_address"),
               "secret": ("secret", ""),
               "rule": ("rule", ""),
               "event": ("event", ""),
               "quest_template": ("quest template", "update_quest_template")}


def _kind_label(kind: str) -> str:
    """How a result line names a target kind (``world_prop`` -> "world prop")."""
    return _KEPT_HINTS.get(kind, (kind, ""))[0]


def _is_refusal(exc: BaseException) -> bool:
    from app.core.bulk_edit import GoneError
    if isinstance(exc, (ToolRefusal, ValueError, GoneError)):
        return True
    try:
        from fastapi import HTTPException
    except Exception:  # noqa: BLE001
        return False
    return isinstance(exc, HTTPException) and 400 <= int(exc.status_code) < 500


def _error_text(exc: BaseException) -> str:
    detail = getattr(exc, "detail", None)
    text = str(detail if detail is not None else exc) or exc.__class__.__name__
    return " ".join(text.split())


# The deepest nesting a tool's arguments may have. The deepest legitimate
# argument (a quest condition tree, a room list with openings) stays far
# below it; the cap keeps the journal's json.dumps and the tools' deepcopy
# from hitting Python's recursion limit (about 1000 frames) on hostile input.
MAX_ARG_DEPTH = 64


def _arg_depth_exceeds(value: Any, limit: int = MAX_ARG_DEPTH) -> bool:
    """True when VALUE nests dicts/lists deeper than LIMIT levels (the
    top-level object is level 1). Iterative, so it never recurses."""
    stack = [(value, 1)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, dict):
            children = node.values()
        elif isinstance(node, (list, tuple)):
            children = node
        else:
            continue
        if depth > limit:
            return True
        stack.extend((child, depth + 1) for child in children)
    return False


def run_tool(ctx: ToolCtx, name: str, args: Any) -> ToolResult:
    """Run ONE tool call as one journal step; see the module docstring."""
    tools = available()
    spec = tools.get(name)
    too_deep = _arg_depth_exceeds(args)
    if too_deep:
        # The journal row must not carry the arguments: dumping them is what
        # would overflow the stack.
        step = _Step(ctx, name, {"_raw": f"<arguments nested deeper than "
                                         f"{MAX_ARG_DEPTH} levels>"})
    else:
        step = _Step(ctx, name, args if isinstance(args, dict) else {"_raw": args})
    try:
        if too_deep:
            raise ToolRefusal(f"the arguments are nested too deeply (more than "
                              f"{MAX_ARG_DEPTH} levels of objects/lists)")
        if spec is None:
            raise ToolRefusal(f"unknown tool {name!r} — tools: "
                              + ", ".join(sorted(tools)))
        if not isinstance(args, dict):
            raise ToolRefusal("arguments must be a JSON object")
        line = spec.fn(step, args)
    except BaseException as exc:
        refusal = isinstance(exc, Exception) and _is_refusal(exc)
        text = f"{'error' if refusal else 'failed'}: {_error_text(exc)}"
        if step.seq is None:
            seq = wr.begin(ctx.run_id, ctx.turn, "refused", name, step.args)
            wr.complete(ctx.run_id, seq, None, text)
        else:
            seq = step.seq
        if step.seq is not None and not step.done and not step.writing_started:
            step.complete(None, text, kind="refused")
        # A row whose writer started and was not reconciled stays pending:
        # the undo then reports it instead of assuming nothing happened.
        if refusal:
            if step.wrote:
                text += step.kept_note()
            return ToolResult(False, text, step.wrote, seq)
        raise
    if step.seq is None:
        seq = wr.begin(ctx.run_id, ctx.turn, "read", name, step.args)
        wr.complete(ctx.run_id, seq, None, line)
    else:
        seq = step.seq
        if not step.done:
            step.complete(None, line)
    # Not at the top: world_dev_variant imports this package.
    from app.core import world_dev_variant
    return ToolResult(True, world_dev_variant.marked(line, world_dev_variant.strongest(step.marks)), step.wrote, seq)


#: Refusal text for ``add_room_item`` (always unavailable in World Dev).
ROOM_ITEM_REFUSAL = ("room decoration is props, not items — furnish with "
                     "props (find_props, place_room_prop)")
#: Tools that stay registered to return a clear refusal but are marked
#: unavailable in the system prompt's tool list.
UNAVAILABLE_TOOLS: Dict[str, str] = {"add_room_item": ROOM_ITEM_REFUSAL}


def tool_list(names: Optional[Any] = None,
              summaries: Optional[Dict[str, str]] = None) -> List[str]:
    """One line per tool for the system prompt, in registry order.

    `names` narrows the list to those tools (a World Dev role,
    `world_dev_roles`); `summaries` replaces the summary of a tool by name
    (a specialist's read_manual offers only the sections it has not pinned).
    Without arguments: every tool with its own summary. Never a tool this
    world does not have (`available`)."""
    out: List[str] = []
    wanted = None if names is None else set(names)
    summaries = {"read_manual": _manual_summary(), **(summaries or {})}
    for s in available().values():
        if wanted is not None and s.name not in wanted:
            continue
        line = f"{s.signature} — {summaries.get(s.name, s.summary)}"
        if s.name in UNAVAILABLE_TOOLS:
            line += f" — NOT AVAILABLE: {UNAVAILABLE_TOOLS[s.name]}"
        out.append(line)
    return out
