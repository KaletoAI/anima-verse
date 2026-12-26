"""The Build — ONE action per character that brings the delivered figure to
the wanted one (plan ``docs/superpowers/plans/2026-11-12-unified-worn-
pieces.md`` Task 7; spec ``docs/superpowers/specs/2026-11-12-unified-worn-
pieces-design.md`` "The flow when Build runs", rulings 1–2).

``plan`` lists exactly the missing steps for what is worn, in the fixed
order ``STEP_ORDER`` (a step with nothing to do is not in it):

1. ``plain_body`` — the plain body is missing or was rendered with older
   prompts (``base_body.base_refresh_plan(missing=True)``): its views, then
   its mesh run (``generate_base_images`` / ``generate_base_model``). Not for a figure that never touches it
   (``figure.needs_plain_body``: a dressed temporary NPC) — undressing it asks for the plain body.
1b. ``base_repair`` — the stored base model's mesh repair is older than its settings or the repair version
   (``model3d.mesh_repair_state`` ``due``; Ruling A34): its local rebuild from the clean prerig source
   (``model3d.rebuild_extension_rig(repair=True)``) — CPU, no hub job, in automatic Builds too. A plain body
   rebuilt in the same Build is repaired by its own run; the step then finds nothing due.
1c. ``tip_smoothing`` — the stored base model's tip smoothing record is missing or of an older version
   (``extension_tip.model_tip_smoothing_due``; Ruling A43): its local extension rebuild
   (``model3d.rebuild_extension_rig``) — CPU, no hub job, in automatic Builds too. A base repaired or rebuilt
   before it in the same Build was smoothed by that run; the step then finds nothing due.
2. (Ruling A119: there is no interim step — a piece that is not ready is left off the figure shown meanwhile.)
   A plain body whose rig failed keeps its mesh: the step is the one rig job (reason ``rig``), in both modes.
3. ``shape`` — the wanted meshed shape is not stored
   (``base_body.prepare_shape``): first every view the shape needs
   (``dressed_views()``) is rendered from the dressed picture
   (``base_body.shape_view_jobs``: 2 for a missing front, 1 per missing back
   or side view) — then it is meshed; never from a partial or stale set. When only its rig failed, only the rig
   runs again. A shape that failed for its inputs (``base_body.shape_failure``) is listed "failed — Retry": an
   automatic Build spends nothing on it, a manual one retries it.
4. ``pieces`` — one step per own-mesh piece whose chain has something to
   run (``garments.run_estimate``), run through the character's garment
   FIFO (``garments.run_queued``).
4b. ``template`` — one CPU drape per template piece whose drape of the current key is missing, AFTER the pieces:
   an accepted fit of an own-mesh piece folds into a drape's key (a boot under trousers, A237), and after the
   last pieces step the run re-checks the drapes (``_replan_templates``) so a key the fit moved is draped in the
   same run.
4c. ``cut_texture`` — one step per worn template top whose ``texture`` is "cut" and whose texture from cut of the
   current key is not made (``garment_cut_texture.build_state``, user test 2026-11-21): the cut-only run, the back
   view when missing, the front and back image jobs, the gates and the atlas — its jobs are in the step and in
   the cost note. It runs in its own place AFTER the piece's drape (``garment_cut_texture.build_join``) and is
   skipped when that drape failed in this Build (user report 2026-12-16: Kira's skirt paid six image jobs beside
   two drapes that failed — it used to start before the drape, so its jobs ran while the CPU draped); it holds
   the piece's hub-job claim (``piece_jobs``) like the dialog's button, so a flow of the piece another click started
   is waited for, never submitted twice. A rejected or failed result of the current key is a cached failure
   ("failed — Retry": a manual Build re-renders only the jobs that did not pass). Its failure never holds the
   assembly: the figure is assembled with the projection and the step names the reason.
5. ``hair`` — the worn HairDeck hairstyle whose chain has something to run
   (``run_queued``). A humanoid that owns no hairstyle gets its first one
   (``garment_hair.ensure_hairstyle``) when the Build starts.
6. ``views`` — a view of the figure delivered NOW is not current for it
   (``dressed_image`` — the predicate of the Figure tab's Dressed views;
   ruling F16): the outfit's views are COPIES of its shape's views (A224:
   nothing is painted), CPU only, 0 hub jobs.
7. ``fits`` — the CPU refits (``garment_refit.refit_character``, tracked).
8. ``assemble`` — the outfit model of the figure delivered THEN, built from
   whatever is built (Ruling A119: pieces not ready are left off), then the garment assembly
   (``garment_assembly.schedule``). A model of that figure's shape and texture found cached gets the figure
   recorded (``base_body.record_delivered_figure``), so the next plan does not ask for it again. Skipped in a
   MANUAL Build when a piece or drape it tried for the first time failed and the failure is recorded
   (``ASSEMBLE_GATE_STEPS``): the figure is not published with it silently left off — the next Build retries it,
   and a repeated failure (listed "failed — Retry") no longer holds the assembly. An automatic Build assembles
   without the piece (nothing would retry it).
9. ``collision`` — a stored model's collision record carries channels that no longer match the declarations,
   the per-character overrides or the opening (``collision.channels_due``: the Channels panel's Save stores only,
   ruling R4 of the cross-person collision plan): ``collision.recompute_character(apply_channels=True)`` — CPU,
   no hub job, in automatic Builds too. Listed last, so the models this Build made are applied as well (a fresh
   fit resolves its channels itself; the step then finds nothing due).

A rebuilt plain body re-renders the views every other image is edited from:
when ``plain_body`` runs (a missing plain body in either mode, or an outdated
one in a manual plan) every view counts as missing and a stored shape as not
stored.

Ruling 8a (amended 2026-11-28, decision E1): an automatic Build builds a
MISSING plain body (``reason == "missing"``: no stored front or no base model
for the wanted base identity) like a manual one — a hairstyle or profile
change that needs another plain body is built by itself when Build
automatically is on, and every view and shape on it follows in the same run.
It never REFRESHES an outdated stored plain body: that ``plain_body`` step is
listed ``manual`` ("Base body outdated — Build to refresh",
``figure.BASE_OUTDATED``) with its cost, only a manual Build (or the
``base_refresh`` improvement) runs it, and an automatic plan builds the rest
on the stored plain body (no view counts as missing because of it).

Cost (``cost``) reuses the producers' own arithmetic, never a second table:
the plain body = ``base_rebuild_steps``; views = 0 (copies);
shape = views (when missing) + ``model3d.mesh_hub_stages``; pieces / hair =
``run_estimate``; fits / assemble / collision = 0. ``hub_jobs`` None as soon as one step
is unknown (the note says which). It is an ESTIMATE of first attempts: a
gate's retry (a view-guard re-render, a re-draft after a refused composite) is extra — the
note says so ("N hub jobs (estimate, retries extra)").

The run (``start``): one FIFO per character (a deque + one worker thread). A
``start`` while a run goes keeps ONE follow-up (repeated calls keep one);
every run re-plans at its start, so a follow-up with nothing left ends at
once. Each run, from its plan to its last step, holds the character's
``build_lock``: the Figure tab's Delete of a stored body or texture
(``figure.delete_stored``) takes it too and re-judges deletability under it,
so a Build never plans on a body that is deleted under it (Ruling 10a). Model work (plain body, shape,
texture, assemble) holds ``model3d.generation_slot``. A failed step is
recorded (``failed[step]``; for ``pieces`` the first failing piece, every
failing piece under ``items``) and skips only the steps whose ``DEPENDS``
name it; the others run — except a failed VIEW step (``STOP_STEPS``: plain
body, shape, texture — a refused view, Ruling C4): it STOPS the
Build there, every later step is skipped, and its reason is the Build's
status (``state()['failed']``) in the Figure tab. The run shows as one tracked task "Build · <name>
(<i>/<n> <label>)".

A run pins the figure it planned for (Ruling A18, Task 11g-fix6): the wanted figure of its plan (taken again
after the ``REPIN_STEPS``, which change it themselves). Before every step but ``UNPINNED_STEPS`` the wanted figure of NOW is compared with
it; the shape step pins its shape, a view render the figure it
renders for; and a shape is asked before each of its pictures and between its hub stages whether it is still wanted
(``model3d.shape_guard``: no further view, mesh, face or rig job for a shape the hair change made obsolete). A step whose figure
moved ends the run as "superseded" (``StepSuperseded``, ``state()['superseded']``) — not a failure, no error
state — and ONE follow-up builds the figure wanted now; before, such a step failed ("Views missing", "the body
shape is not built") and the follow-up started from scratch anyway.

Automatic (Task 8; rulings 7a, 7b): ``request(character, trigger)`` is how the
triggers of today reach the Build — the outfit change (``model_refs``'s
debounce timer), the body change (``garments.after_base_model``), a piece
ready (``base_body.after_mesh_item_ready``), a detail change
(``base_body.after_piece_detail_change``), the auto hook
(``model3d.maybe_auto_generate_for_outfit``). It starts an AUTOMATIC Build
only on the pipeline with "Build automatically" on (``auto_build_on``:
profile ``figure_auto_build``, absent = on, and the world switch
``model_refs._enabled()``); otherwise the change only stays marked
(``figure.pending_changes``). A trigger during a run coalesces into the ONE
follow-up (``start``), never interleaving steps. A mode change of an item
(``inventory.update_item``) calls nothing — its wearers are listed by
``wearers`` and built on request (the Items' "Build for them").

Paused (Ruling A42, ``generation_pause``): while the character's automatic
generation is paused ``request`` starts nothing — the trigger is held
(``generation_pause.hold_build``) and Resume asks again; an automatic run
going when the pause comes finishes the step in flight and stops before the
next one (``state()['paused']``, ``generation_pause.BUILD_PAUSED``), held the
same way; a chain it waits for that becomes held in the garment FIFO stops it
too (``BuildPaused``). A manual Build never consults the pause, and its start
drops a held automatic Build (it builds the same figure).

A garment chain that failed for its current fsig (``garments.cached_failure``)
is listed as "failed — Retry" with 0 counted jobs (``Step.failed``). An
automatic Build never runs it (the failure is reported, nothing spent); a
manual one (``start(…, automatic=False)``: the Build button / Retry, "Build
for them", "Build current outfit") clears that failure and runs the chain
from the failed step (``garments.run_queued(explicit=True)``; the chain
re-judges stored attempts under the current gate versions first).
"""
import logging
import re
import threading
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from app.core.single_flight import SerialFlight

from app.core.variant_gate import needs_active

logger = logging.getLogger(__name__)

STEP_ORDER = ("plain_body", "base_repair", "tip_smoothing", "shape", "pieces", "template", "cut_texture", "pendant",
              "accessory", "hair",
              "views", "fits",
              "assemble",
              "collision")
#: What a step needs: a failed (or skipped) step skips every step naming it here.
DEPENDS = {"base_repair": {"plain_body"}, "tip_smoothing": {"plain_body"}, "shape": {"plain_body"}, "pieces": {"plain_body"},
           "template": {"plain_body"}, "cut_texture": {"plain_body"}, "accessory": {"plain_body"},
           "hair": {"plain_body"},
           "views": {"plain_body", "shape"}, "fits": {"plain_body"},
           "assemble": {"plain_body", "fits"}}
#: Steps that hold the character's 3D generation slot (model work).
SLOT_STEPS = frozenset({"plain_body", "base_repair", "tip_smoothing", "shape", "views", "assemble",
                        "collision"})
#: Steps whose failure (a refused view, a shape not meshed) STOPS the Build: nothing after them runs (Ruling C4) — but
#: for a refreshed plain body whose rig failed while the one before it stays in use (``_base_kept``).
STOP_STEPS = frozenset({"plain_body", "shape", "views"})
#: Steps that do not check the run's pinned figure first (Ruling A18): the plain body (it builds what every
#: figure stands on; the pin is taken again after it), the CPU refits (they fit what is built) and the collision
#: channels (they apply to every stored model, whichever figure is wanted).
UNPINNED_STEPS = frozenset({"plain_body", "base_repair", "tip_smoothing", "fits", "collision"})
#: Steps after which the run pins the wanted figure again: they change it themselves — the plain body (the
#: figure stands on the new body) and the hair (its chain delivers the worn hairstyle's mesh; the hairstyle itself is
#: made before the first pin — ``garment_hair.ensure_hairstyle`` at the start of ``_run``).
REPIN_STEPS = frozenset({"plain_body", "hair"})

#: A step whose figure moved while it ran (Ruling A18): not a failure, no error state — ``state()['superseded']``.
SUPERSEDED = "Superseded: {why} — the follow-up builds {new}"
#: ``SUPERSEDED``'s ``why`` of the run's pinned wanted figure.
WANTED_MOVED = "the wanted figure changed meanwhile ({fields})"
#: ... of the shape step's body shape (the hair or an outfit change wants another shape).
SHAPE_MOVED = "the body shape {shape} is no longer wanted (now {now})"
#: ... of the views of a step (the figure delivered moved while they rendered).
VIEWS_MOVED = "the figure changed while its views rendered ({fields})"
#: The reason of the follow-up a superseded run keeps.
SUPERSEDED_REASON = "superseded"



class BuildPaused(Exception):
    """An automatic Build met the character's pause of automatic generation (Ruling A42): its chain waits held in
    the garment FIFO. The run ends there — neither a failure nor superseded — and is held for the Resume."""


class StepError(str):
    """A step's error text that carries its failure as data (``failure``: ``garment_template.failure_info``) and
    whether the error is transient (load, busy, media switch off — never cached as a plain-body failure) —
    ``_run_planned`` stores ``failure`` in ``failed[step]``. Compares and prints as the plain text."""
    failure: Optional[Dict[str, Any]] = None
    transient: bool = False

    def __new__(cls, text: str, failure: Optional[Dict[str, Any]] = None, *,
                transient: bool = False) -> "StepError":
        error = super().__new__(cls, text)
        error.failure = failure
        error.transient = transient
        return error


class StepSuperseded(Exception):
    """A step's pinned figure is no longer the one wanted / delivered (Ruling A18): the run ends there — neither
    a failure nor an error state — and ONE follow-up (``_keep_followup_locked``) re-plans and builds the figure
    wanted now."""

#: ``start`` / the route's 409 off the pipeline (a non-humanoid — Rulings A13 / A13b).
OFF_PIPELINE = "No figure — the figure is for humanoid characters"
#: Task-queue row type of a Build.
TRACK_TYPE = "figure_build"
#: ``hooks.emit`` event when a character's Build worker ends (keyword ``character``).
BUILD_FINISHED_EVENT = "figure.build_finished"


#: The plan label's tail of a chain that failed for its current fsig (ruling 7a).
FAILED_SUFFIX = " — failed — Retry"
#: What replaces it while a manual Build retries that chain (T8 concern 7).
RETRY_SUFFIX = " — retrying"


@dataclass(frozen=True)
class Step:
    name: str            # one of STEP_ORDER
    label: str           # "Plain body: views 4 + mesh + rig", "Own mesh · Tailored Black"
    jobs: Optional[int]  # first-attempt hub jobs, None = unknown
    item_id: str = ""
    #: A garment chain that failed for its current fsig (ruling 7a): the cached
    #: error; an automatic Build skips the step, a manual one retries it.
    failed: str = ""
    #: Work only a manual Build runs (an outdated plain body, ruling 8a; a part mesh): why it is listed.
    manual: str = ""
    #: ``failed`` as data for the Figure tab (a template drape's ``garment_template.failure_info``), else None.
    failure: Optional[Dict[str, Any]] = field(default=None, compare=False, hash=False)

    def as_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "label": self.label, "jobs": self.jobs, "item_id": self.item_id,
                "failed": self.failed, "manual": self.manual, "failure": self.failure}

    def running_label(self, explicit: bool) -> str:
        """The label while the step runs: a cached chain failure that a manual
        Build retries reads "… — retrying", not "… — failed — Retry"."""
        if explicit and self.failed and self.label.endswith(FAILED_SUFFIX):
            return self.label[:-len(FAILED_SUFFIX)] + RETRY_SUFFIX
        return self.label


# --- Plan ---------------------------------------------------------------------------

def _profile_of(character_name: str, profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if profile is not None:
        return profile
    from app.models.character import get_character_profile
    return get_character_profile(character_name) or {}


def _item_name(item_id: str) -> str:
    from app.models import inventory
    return str((inventory.get_item(item_id) or {}).get("name") or item_id)


#: ``state()['failed']`` key of a Build that could not read the character's profile (ruling F13 e).
PROFILE_FAILED = "profile"
#: Its error text.
PROFILE_UNREADABLE = "The character's profile could not be read — nothing was judged or built: {error}"


def _read_profile(character_name: str) -> Dict[str, Any]:
    """The profile a Build judges, read STRICTLY (``get_character_profile(strict=True)``): a DB or decoding
    error raises instead of becoming the empty profile — which reads as "off the pipeline" and ended a Build
    as "nothing to build" (T12 incident; ruling F13 e)."""
    from app.models.character import get_character_profile
    return get_character_profile(character_name, strict=True)


def _record_unread(character_name: str, reason: str, error: BaseException) -> Dict[str, Any]:
    """A Build (or its start) that could not read the profile: a warning and the failure state
    (``state()['failed'][PROFILE_FAILED]``) — never "nothing to build". Returns the ``start`` answer."""
    from app.core.timeutils import utc_now_iso
    message = PROFILE_UNREADABLE.format(error=str(error) or type(error).__name__)
    logger.warning("Build %s (%s) failed: %s", character_name, reason, message)
    with _lock:
        _last[character_name] = {"failed": {PROFILE_FAILED: {"error": message, "item_id": ""}}, "skipped": [],
                                 "reason": reason, "finished_at": utc_now_iso()}
    return {"status": "failed", "reason": message}


def on_pipeline(character_name: str, *, profile: Optional[Dict[str, Any]] = None) -> bool:
    """Whether the character builds a figure at all (``base_body.is_base_pipeline``)."""
    from app.core import base_body
    return base_body.is_base_pipeline(character_name, profile=_profile_of(character_name, profile))


def _model_figure(character_name: str, signature: str):
    """The figure the stored outfit model of ``signature`` was built as
    (``figure.built_figure``), None without a current model or a record."""
    from app.core import figure, model3d
    path = model3d.find_model3d(character_name, signature)
    return figure.built_figure(model3d._read_sidecar(path)) if path is not None else None


def _views_missing(character_name: str, fig, signature: str) -> bool:
    """Whether a ``dressed_views()`` view of ``fig`` is not stored for ``signature``."""
    from app.core import base_body
    return any(base_body.dressed_image(character_name, v, signature, fig.bsig, fig=fig) is None
               for v in base_body.dressed_views())


#: The ``fits`` step of a manual Build that re-fits the pieces whose fit on the body shape was refused (Ruling A23 b).
REFIT_LABEL = "Re-fit on the body shape (refused before): {names}"
#: ``_run_fits``' error when a re-fit is refused again (Ruling A23 b): the piece stays left off (Ruling A119).
REFIT_REFUSED = "Fit refused — {items}; left off the figure"
#: ``cost`` note: the total is an estimate of first attempts (ruling F13 c).
COST_NOTE = "{total} hub jobs (estimate, retries extra)"


def _chain_step(character_name: str, name: str, item_id: str, label: str,
                profile: Dict[str, Any]) -> Optional[Step]:
    """A garment chain step (``pieces`` / ``hair``) when its chain has something to run or
    its cost is unknown (``run_estimate``); a chain that failed for its current fsig
    (``garments.cached_failure``) as "failed — Retry" (ruling 7a) with what its retry
    spends — a manual Build runs it (Ruling A25; an automatic one skips it)."""
    from app.core import garments
    failure = garments.cached_failure(character_name, item_id, profile=profile)
    if failure is not None and (failure.get(garments.REFIT_OFFER) or {}).get("kept"):
        # Ruling A162: the user kept the old fit after a refused refit — nothing to run for the piece.
        return None
    estimate = garments.run_estimate(character_name, item_id, profile=profile)
    if failure is not None:
        error = str(failure.get("error") or "chain failed")
        if failure.get("step"):
            error = f"{failure['step']} — {error}"
        jobs = estimate.get("hub_jobs")
        return Step(name, f"{label}{FAILED_SUFFIX}", int(jobs) if jobs is not None else None, item_id,
                    failed=error)
    if estimate.get("hub_jobs") is None:
        return Step(name, f"{label} ({estimate.get('note') or 'cost unknown'})", None, item_id)
    if not estimate.get("steps"):
        return None
    return Step(name, label, int(estimate["hub_jobs"]), item_id)


def _hair_step(character_name: str, profile: Dict[str, Any]) -> Optional[Step]:
    """The hair chain (HairDeck or HAAR) of the worn hairstyle (``garment_hair.worn_hairstyle``); None without
    one."""
    from app.core import garment_hair
    item = garment_hair.worn_hairstyle(character_name, profile)
    if not item or not item.get("id"):
        return None
    method = garment_hair.MODE_NAMES.get(garment_hair.hairstyle_mode(item), "HairDeck")
    label = f"Hair · {item.get('name') or 'Hairstyle'} ({method})"
    return _chain_step(character_name, "hair", str(item["id"]), label, profile)


#: The label of a template drape step (Ruling A138) with its time: the piece's last judged drape on this character
#: (``garment_template.estimate_s``), else ``CPU_ESTIMATE_S`` (measured A142: 40–50 s wall on Kira with the pose shapes).
TEMPLATE_LABEL = "Template drape · {name} (CPU ~{s} s, 0 hub jobs)"
#: Garment transfer, stage 2: another character's real drape of the same cut is there to be carried over
#: (``garment_transfer_build.planned_source``); a refused transfer falls back to the drape of the labels around this one.
TEMPLATE_TRANSFER_LABEL = "Template transfer · {name} (CPU ~{s} s, 0 hub jobs)"
#: The same with the AI-Hub's neural drape routed (``garment_template.hub_drape_jobs``): one ``cloth_drape`` job, the
#: CPU run on its result (and Blender's own cloth when that result fails the gates).
TEMPLATE_HUB_LABEL = "Template drape · {name} (AI-Hub drape + CPU ~{s} s, 1 hub job)"


def _template_step(character_name: str, item_id: str, delivered, profile: Dict[str, Any]) -> Optional[Step]:
    """The drape of a worn template piece (``garment_template.drape_state``): None when it is ready or cannot be
    draped (no parameters, a kind not built — the Figure tab says why, nothing to build); "failed — Retry" for a
    failed drape of the current key (a manual Build retries it, ruling 7a)."""
    from app.core import base_body, garment_template, garment_transfer_build
    from app.core.figure import worn_sets
    base = base_body.current_base(character_name, profile=profile)
    sets = worn_sets(character_name, pieces=dict(delivered.pieces), profile=profile)
    lower = garment_template.lower_layers(sets.own, item_id)
    state = garment_template.drape_state(character_name, item_id, base_sha=base[1] if base else "", lower=lower)
    if state["state"] not in ("missing", "failed"):
        return None
    if state["state"] == "missing" and garment_transfer_build.planned_source(
            character_name, item_id, base_sha=base[1] if base else "", lower=lower):
        return Step("template", TEMPLATE_TRANSFER_LABEL.format(
            name=_item_name(item_id), s=garment_transfer_build.ESTIMATE_S), 0, item_id)
    hub = garment_template.hub_drape_jobs()
    label = (TEMPLATE_HUB_LABEL if hub else TEMPLATE_LABEL).format(
        name=_item_name(item_id), s=garment_template.estimate_s(character_name, item_id))
    if state["state"] == "missing":
        return Step("template", label, hub, item_id)
    if state["state"] == "failed":
        return Step("template", label + FAILED_SUFFIX, hub, item_id,
                    failed=str(state["record"].get("error") or state["reason"]), failure=state.get("failure"))
    return None


def _cut_texture_step(character_name: str, item_id: str, profile: Dict[str, Any],
                      base_due: bool) -> Optional[Step]:
    """The texture from cut of a worn template top whose ``texture`` is "cut" (user test 2026-11-21:
    ``garment_cut_texture.build_state``): None when it is made (or not wanted); "failed — Retry" for a cached failure
    of the current key (a rejected answer, a failed cut, no item picture — a manual Build retries it, an automatic one
    skips it; a rejected answer the same request would get again renders as the next round with a new seed, owner
    2026-12-12); else the step with the image jobs it spends (``jobs`` — an estimate
    while the pattern is not cut yet; "up to" the second attempts, ``max``). ``base_due``: when this Build makes or
    refreshes the plain body, a cut-texture piece with no base model yet (``NO_BASE``) or one made on the old base
    (``done`` / ``compose``) is due with the estimate on the new base."""
    from app.core import garment_cut_texture as gct
    from app.core import garment_template as gt
    st = gct.build_state(character_name, item_id, profile=profile)
    name = _item_name(item_id)
    if base_due and (st["state"] in (gct.BUILD_DONE, gct.BUILD_COMPOSE)
                     or (st["state"] == gct.BUILD_OFF and st["reason"] == gt.NO_BASE)):
        # Let build_state decide whether the piece wants a cut texture: it returns BUILD_OFF with reason "" /
        # NEEDS_PARAMS / NO_PATTERN before reaching NO_BASE, DONE or COMPOSE, so non-cut pieces stay off.
        jobs = gct._estimate_jobs(character_name, item_id)
        return Step("cut_texture", gct.BUILD_LABEL_ESTIMATE.format(name=name, n=jobs), int(jobs), item_id)

    def label() -> str:
        if st["estimate"]:
            return gct.BUILD_LABEL_ESTIMATE.format(name=name, n=st["jobs"])
        if int(st.get("max") or 0) > int(st["jobs"]):
            return gct.BUILD_LABEL_UP_TO.format(name=name, n=st["jobs"], m=st["max"])
        return gct.BUILD_LABEL.format(name=name, n=st["jobs"])

    if st["state"] == gct.BUILD_DUE:
        return Step("cut_texture", label(), int(st["jobs"]), item_id)
    if st["state"] == gct.BUILD_COMPOSE:
        return Step("cut_texture", gct.BUILD_COMPOSE_LABEL.format(name=name), 0, item_id)
    if st["state"] == gct.BUILD_FAILED:
        return Step("cut_texture", label() + FAILED_SUFFIX, int(st["jobs"]), item_id,
                    failed=str(st["reason"] or "failed"))
    return None


#: The label of an accessory build step (Ruling A118): CPU only.
ACCESSORY_LABEL = "Accessory · {name} (CPU, 0 hub jobs)"


#: A225: an item-image part's ONE hub job (item-wide, every wearer shares it): the earrings' own drop.
PENDANT_LABEL = "{part} · {name} (1 hub job)"
#: Design G: a linked part's ONE hub job, shared by every host that links it.
PART_LABEL = "{role} · {part} for {hosts} (1 hub job)"
#: Why a part mesh step runs only in a manual Build.
PART_MANUAL = "A part mesh is one hub job — a manual Build or Build mesh in Items or the Wardrobe makes it"


def _pendant_step(character_name: str, item_id: str, profile: Dict[str, Any]) -> Optional[Step]:
    """A225 / A234: the earrings' own drop mesh when it is not built yet — a manual step (only a manual Build spends
    its job). A refused or failed one is not listed (never re-meshed automatically), nor one running or ready."""
    from app.core import accessory_build, accessory_spec
    from app.models.inventory import get_item
    spec = accessory_spec.of_item(get_item(item_id) or {})
    pendant = accessory_build.pendant_info(item_id, spec)
    if not pendant or pendant["state"] != "missing":
        return None
    return Step("pendant", PENDANT_LABEL.format(part=accessory_spec.part_name(spec), name=_item_name(item_id)), 1,
                item_id, manual=PART_MANUAL)


def _part_steps(character_name: str, host_ids: List[str], profile: Dict[str, Any]) -> List[Step]:
    """Design G: ONE manual mesh step per linked part whose mesh is missing (image there, never built) among the
    worn hosts ``host_ids`` — ``item_id`` the PART's id, the label naming every host that links it. A refused or
    failed part is not listed (Build mesh in Items retries), nor one running, ready, without an image or gone."""
    from app.core import accessory_parts, accessory_spec
    from app.models.inventory import get_item
    wanted: Dict[str, Dict[str, Any]] = {}
    for host in host_ids:
        spec = accessory_spec.of_item(get_item(host) or {})
        for ps in accessory_parts.part_states(spec):
            if ps["state"] != "missing":
                continue
            entry = wanted.setdefault(ps["item"], {"role": ps["role"], "part": ps["part_name"], "hosts": []})
            if host not in entry["hosts"]:
                entry["hosts"].append(host)
    steps = []
    for part_id, e in wanted.items():
        label = PART_LABEL.format(role=accessory_spec.ROLE_NAMES.get(e["role"], "Part"), part=e["part"],
                                  hosts=", ".join(_item_name(h) for h in e["hosts"]))
        steps.append(Step("pendant", label, 1, part_id, manual=PART_MANUAL))
    return steps


def _accessory_steps(character_name: str, accessory_ids: List[str], profile: Dict[str, Any]) -> List[Step]:
    """The steps of the worn accessories ``accessory_ids``: design G — the linked parts' hub jobs first (manual only,
    ONE per part however many worn hosts link it; ``_part_steps``), then per accessory the earrings' own drop job
    (A225, manual only) and its CPU build (Ruling A118). A host that is current but links a part planned here (or
    earrings whose drop is planned) is built again with it — a manual step, like the job it waits for."""
    steps = _part_steps(character_name, accessory_ids, profile)
    planned_parts = {s.item_id for s in steps}
    for item_id in accessory_ids:
        pendant = _pendant_step(character_name, item_id, profile)
        if pendant is not None:
            steps.append(pendant)
        step = _accessory_step(character_name, item_id, profile)
        if step is None and (pendant is not None or _links_any(item_id, planned_parts)):
            step = Step("accessory", ACCESSORY_LABEL.format(name=_item_name(item_id)), 0, item_id,
                        manual=PART_MANUAL)
        if step is not None:
            steps.append(step)
    return steps


def _links_any(host_id: str, part_ids: set) -> bool:
    """Whether the host ``host_id`` links one of ``part_ids`` (design G)."""
    if not part_ids:
        return False
    from app.core import accessory_parts
    from app.models.inventory import get_item
    return any(pid in part_ids for pid in accessory_parts.part_ids_of(get_item(host_id) or {}))


def _accessory_step(character_name: str, item_id: str, profile: Dict[str, Any]) -> Optional[Step]:
    """The CPU build of a worn accessory (``accessory_build.accessory_state``): None when it is current or blocked
    (no kind, a kind of a later phase, no plain body — the Wardrobe says why); "failed — Retry" for a failed build
    of the current settings on this body (a manual Build retries it)."""
    from app.core import accessory_build
    state = accessory_build.accessory_state(character_name, item_id, profile=profile)
    label = ACCESSORY_LABEL.format(name=_item_name(item_id))
    if state["state"] == "due":
        return Step("accessory", label, 0, item_id)
    if state["state"] == "failed":
        return Step("accessory", label + FAILED_SUFFIX, 0, item_id, failed=state["reason"])
    return None


def _runnable(steps: List[Step], explicit: bool) -> List[Step]:
    """The steps that do work: a cached chain failure (ruling 7a) and a
    ``manual`` step (an outdated plain body, ruling 8a; a part mesh) only in a
    manual Build."""
    return [s for s in steps if explicit or not (s.failed or s.manual)]


def planned_work(character_name: str, *, explicit: bool,
                 profile: Optional[Dict[str, Any]] = None) -> Tuple[List[Step], List[Step]]:
    """``(planned, work)`` of a Build in the given mode: ``plan`` and the
    steps of it that would run (the predicate ``start`` applies). For callers
    that predict what a Build spends without starting it (the World Dev media
    gate). Read-only; raises what ``plan`` raises."""
    planned = plan(character_name, profile=profile, explicit=explicit)
    return planned, _runnable(planned, explicit)


#: The steps that render views (Ruling FR-I3: their remembered failure holds everything built on the views).
VIEW_STEPS = frozenset({"shape"})


def _retry_refused_views(character_name: str, step: Optional[Step], explicit: bool, *signatures: str) -> None:
    """A manual Build retries a view step that was a cached refusal once (Ruling FR-I3): its records go."""
    if not explicit or step is None or not step.failed:
        return
    from app.core import base_body
    for signature in signatures:
        if signature:
            base_body.clear_view_refusals(character_name, signature)
    logger.info("Build %s: retrying the refused views of %s", character_name, ", ".join(s for s in signatures if s))


def plan(character_name: str, *, profile: Optional[Dict[str, Any]] = None,
         explicit: bool = True, resolved: Optional[Tuple[Any, Any]] = None) -> List[Step]:
    """The steps a Build runs now, in ``STEP_ORDER`` (module docstring).
    ``[]`` off the pipeline or when the delivered figure is the wanted one and
    built. ``explicit`` (default — what the Build button runs, the plan the UI
    shows): a manual Build; False: an automatic one. A chain that failed for
    its fsig is listed with ``failed`` and 0 jobs; it makes the fits and the
    assembly follow only when ``explicit`` (a manual Build retries it). A
    missing plain body, or one without a working rig, is built in both modes (``manual=""``), and so is the rig a
    refreshed one waits for; an outdated
    stored plain body is listed with ``manual`` (``figure.BASE_OUTDATED``) in
    both and only an explicit plan builds on its refresh (ruling 8a, decision
    E1). ``resolved``: the ``figure._delivered``
    pair of ``profile`` when the caller holds it. Read-only."""
    from app.core import base_body, figure, garment_refit
    profile = _profile_of(character_name, profile)
    if not base_body.is_base_pipeline(character_name, profile=profile):
        return []
    wanted, delivered = resolved or figure._delivered(character_name, profile=profile)
    signature, bsig = wanted.signature, wanted.bsig
    steps: List[Step] = []

    # A figure that never touches the plain body (a dressed temporary NPC) plans nothing for it, missing or outdated.
    needs_plain = figure.needs_plain_body(wanted)
    refresh = base_body.base_refresh_plan(character_name, profile=profile, missing=True) if needs_plain else {}
    stale = bool(refresh.get("views") or refresh.get("model"))
    # No stored front, no base model, or one without a rig — outdated besides or not.
    no_base = bool(refresh.get("unrigged")) or refresh.get("reason") == "missing"
    # What an automatic Build does too: such a base, or the rig a refreshed one waits for (the one in use stays).
    finish = no_base or bool(refresh.get("rig"))
    plain_failed = _plain_body_held(character_name, profile) if stale else None
    if stale:
        rebuild = base_body.base_rebuild_steps(character_name, refresh)
        views = sum(jobs for step, jobs in rebuild if step.startswith("view "))
        parts = ([f"views {views}"] if views else []) + [step for step, _jobs in rebuild
                                                         if not step.startswith("view ")]
        label = "Plain body: " + " + ".join(parts)
        steps.append(Step("plain_body", label + (FAILED_SUFFIX if plain_failed else ""),
                          sum(jobs for _step, jobs in rebuild),
                          failed=plain_failed["error"] if plain_failed else "",
                          manual="" if finish else figure.BASE_OUTDATED))
        if no_base and plain_failed and not explicit:
            # The missing plain body failed for these inputs: _runnable drops it in automatic mode, and nothing else
            # is planned on a plain body that does not exist and will not come; a manual Build retries it.
            return steps
    # Ruling 8a (amended 2026-11-28, decision E1): a missing plain body is built in both modes (unless held by a
    # cached failure in automatic mode); only a manual Build refreshes an outdated stored one (an automatic one builds
    # on the stored one).
    rebased = stale and (explicit or (finish and not plain_failed))
    if needs_plain and not rebased and _mesh_repair_due(character_name, bsig):
        steps.append(Step("base_repair", MESH_REPAIR_LABEL, 0))
    if needs_plain and not rebased and _tip_smoothing_due(character_name, bsig):
        steps.append(Step("tip_smoothing", TIP_SMOOTHING_LABEL, 0))

    built = _model_figure(character_name, signature)
    take_out = ""
    meshed = not figure.is_plain(wanted.shape)
    # A rebuilt plain body keeps its signature, and a shape's views come from the dressed picture: the shape stays
    # (``base_body.prepare_shape`` answers ``cached``, its posture is matched on the CPU).
    shape_stored = meshed and figure._shape_stored(character_name, wanted.shape, bsig)
    if meshed and not shape_stored:
        # Ruling C4: every view the shape needs is refreshed before it is meshed (a stale one re-made).
        views = base_body.shape_view_jobs(character_name, wanted.shape, bsig)
        stages = base_body.shape_hub_stages(character_name, wanted.shape, bsig)
        shape_failed = base_body.shape_failure(character_name, wanted.shape, bsig)
        step = Step("shape", "Body shape: " + " + ".join(([f"views {views}"] if views else []) + stages)
                    + (FAILED_SUFFIX if shape_failed else ""),
                    views + len(stages), failed=shape_failed["error"] if shape_failed else "", manual=take_out)
        steps.append(step)

    # STEP_ORDER: the own-mesh pieces before the template drapes — a drape's key folds in the accepted fit of
    # an own-mesh piece it hangs over (a boot under trousers, A237), so the fit lands first and the drape is made
    # with it (``_replan_templates`` re-checks after the pieces).
    for item_id in wanted.own:
        if item_id in wanted.template:
            continue
        # The worn state's chain only (plan Task 11b: the other state is built by its own button, never both
        # automatically); a piece worn open says so — its open mesh is another chain.
        label = f"Own mesh · {_item_name(item_id)}" + (" (open)" if item_id in wanted.open else "")
        step = _chain_step(character_name, "pieces", item_id, label, profile)
        if step is not None:
            steps.append(step)
    for item_id in wanted.template:
        # Ruling A138: a template piece is draped when its drape of the current key is missing (CPU; one hub job while
        # the AI-Hub's neural drape is routed, ``garment_template.hub_drape_jobs``).
        step = _template_step(character_name, item_id, delivered, profile)
        if step is not None:
            steps.append(step)
    for item_id in wanted.template:
        # User test 2026-11-21: a top whose texture is "cut" is finished by the Build — its image jobs are counted here.
        step = _cut_texture_step(character_name, item_id, profile, rebased)
        if step is not None:
            steps.append(step)
    steps.extend(_accessory_steps(character_name, list(wanted.accessory), profile))

    if wanted.hair == figure.HAIR_HAIRDECK:
        step = _hair_step(character_name, profile)
        if step is not None:
            steps.append(step)

    # Ruling A61: the assembly of the figure delivered now was refused for exactly these inputs — an automatic Build
    # does not run it again (nor the CPU work that only feeds it); a manual one retries it once.
    held = None if rebased else _assemble_held(character_name, signature, delivered)
    # Ruling A23 b: a refused fit on the shape is a cached failure — the piece is left off (Ruling A119); a manual
    # Build re-fits it once.
    refused = dict(delivered.fit_refused)
    # Ruling FR-I3: a view refused for its inputs is a cached failure too — an automatic Build plans nothing
    # that needs it (no other views, fits or assembly); a manual one retries it once.
    view_hold = not explicit and any(s.failed and s.name in VIEW_STEPS for s in steps)
    hold = (view_hold or held is not None) and not explicit
    if not view_hold and _views_missing(character_name, delivered, signature):
        # Ruling F16: the views of the figure delivered NOW, judged like the Dressed views (``dressed_image``) — a
        # view made for another figure is never "nothing to build" while the sub-tab calls it stale. A224: they are
        # copies of the body's views (CPU, 0 hub jobs); a body this Build makes gets its copies from the assembly
        # (``base_body.ensure_figure_views``).
        steps.append(Step("views", VIEWS_LABEL, 0))

    grafted = bool(wanted.own) or wanted.hair == figure.HAIR_HAIRDECK
    work = _runnable(steps, explicit)
    if refused and explicit:
        steps.append(Step("fits", REFIT_LABEL.format(names=", ".join(_item_name(i) for i in sorted(refused))), 0))
    elif grafted and not hold and (any(s.name in ("plain_body", "base_repair", "tip_smoothing", "shape", "pieces", "hair")
                                       for s in work)
                                   or garment_refit.work_count(character_name, profile=profile) > 0):
        steps.append(Step("fits", "Fits on the CPU", 0))

    if held is not None and not view_hold:
        # Listed "failed — Retry" (Ruling A61): ``_runnable`` drops it from an automatic Build.
        steps.append(Step("assemble", ASSEMBLE_LABEL + FAILED_SUFFIX, 0, failed=held["error"]))
    elif not hold and (_runnable(steps, explicit) or built is None or built.as_dict() != delivered.as_dict()):
        steps.append(Step("assemble", ASSEMBLE_LABEL, 0))
    # Last, and after the assembly's own test: a channel step alone never makes the figure assemble.
    if _collision_due(character_name):
        steps.append(Step("collision", COLLISION_LABEL, 0))
    return steps


#: The assembly step's label: the outfit model of the figure delivered now, then the garment assembly.
ASSEMBLE_LABEL = "Assemble the figure"
#: The views step's label (A224: the outfit's views are copies of its body's views).
VIEWS_LABEL = "Views: copied from the body's views"


def _assemble_held(character_name: str, signature: str, delivered) -> Optional[Dict[str, str]]:
    """The recorded refusal of the assembly of ``signature`` as ``delivered`` while its inputs are the same
    (``base_body.assemble_refusal``, Ruling A61), else None. Never raises (a plan never fails on it)."""
    from app.core import base_body
    try:
        return base_body.assemble_refusal(character_name, signature, delivered)
    except Exception:  # noqa: BLE001
        logger.debug("Build %s: assembly refusal not read", character_name, exc_info=True)
        return None


def _plain_body_held(character_name: str, profile: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """The recorded failure of the plain body while its ``base_identity`` and ``plain_body_inputs`` are the same
    (``base_body.plain_body_failure``), else None. Never raises (a plan never fails on it)."""
    from app.core import base_body
    try:
        return base_body.plain_body_failure(character_name, profile=profile)
    except Exception:  # noqa: BLE001
        logger.debug("Build %s: plain body failure not read", character_name, exc_info=True)
        return None


def cost(character_name: str, steps: Optional[List[Step]] = None) -> Dict[str, Any]:
    """``{hub_jobs, steps: [Step.as_dict()], note}`` of ``steps`` (default:
    ``plan``) on their first attempts; ``hub_jobs`` None when a step's cost
    is unknown — the note names those steps. Never raises."""
    try:
        steps = plan(character_name) if steps is None else steps
    except Exception as e:  # noqa: BLE001 — an estimate, never a failure
        logger.warning("Build cost of %s not computable: %s", character_name, e)
        return {"hub_jobs": None, "steps": [], "note": f"cost unknown — {e}"}
    unknown = [s.label for s in steps if s.jobs is None]
    total = None if unknown else sum(int(s.jobs or 0) for s in steps)
    if unknown:
        note = "cost unknown — " + "; ".join(unknown)
    elif steps:
        note = COST_NOTE.format(total=total)
        cut_jobs = sum(int(s.jobs or 0) for s in steps if s.name == "cut_texture")
        if cut_jobs:
            from app.core import garment_cut_texture as gct
            note += " — " + gct.BUILD_COST_NOTE.format(n=cut_jobs)
    else:
        note = "nothing to build"
    return {"hub_jobs": total, "steps": [s.as_dict() for s in steps], "note": note}


# --- Run ----------------------------------------------------------------------------

_lock = threading.Lock()
_queues: Dict[str, Deque[Tuple[str, bool]]] = {}  # character -> follow-up (reason, automatic), at most one
_refit_items: Dict[str, str] = {}         # character -> the piece of its queued Re-fit run (Ruling FR-I2)
_active: set = set()                      # characters whose worker thread is alive
_current: Dict[str, Dict[str, Any]] = {}  # character -> the run in flight
_last: Dict[str, Dict[str, Any]] = {}     # character -> the last run that had steps
_build_locks: Dict[str, threading.Lock] = {}  # character -> held by a run from its plan to its last step
_pins: Dict[str, Any] = {}                # character -> the wanted figure the run in flight was planned for (A18)
_own_chains: Dict[str, set] = {}          # character -> items whose chain the Build runs now (Ruling A25)


def runs_chain(character_name: str, item_id: str) -> bool:
    """Whether the character's Build runs ``item_id``'s chain itself now (Ruling A25): its finished fit queues
    no "piece_ready" follow-up — the Build's own fits and assembly come next."""
    with _lock:
        return item_id in _own_chains.get(character_name, ())


#: The Build steps that run ONE piece's own chain (its fit included).
PIECE_CHAIN_STEPS = ("pieces", "hair", "template")


def fits_piece(character_name: str, item_id: str) -> bool:
    """A166: whether the character's running Build still fits ``item_id`` — its chain runs now (``runs_chain``) or
    a step of the piece's chain comes later in the run's plan. A Build planned before the piece became due does not
    (Glut's briefs, 2026-11-17: the dialog waited for a Build that never fitted them). False when no Build runs."""
    with _lock:
        if character_name not in _active:
            return False
        if item_id in _own_chains.get(character_name, ()):
            return True
        current = _current.get(character_name) or {}
        steps = list(current.get("steps") or [])
        index = int((current.get("step") or {}).get("index") or 1)
    return any(s.get("item_id") == item_id and s.get("name") in PIECE_CHAIN_STEPS for s in steps[index - 1:])


#: 409 of a manual render of the dressed views while a Build of the character runs (ruling F16, fix round
#: T12-F1 — like Delete's ``figure.BUILD_RUNNING``, ruling 10a): the Build renders the views its figure needs;
#: a manual run beside it would render the same views twice (since ruling A14 no dressed render waits for the
#: garment chains any more).
VIEWS_BUILD_RUNNING = ("Not rendered: a Build runs for this character now and renders the views its figure "
                       "needs — regenerate after the Build if needed.")


#: 409 of the base body's own actions (a view's render, "Run skin step", the base model) while a Build of the
#: character runs (Ruling A20): the Build plans and builds on the base body as it found it — a base edit beside
#: it made its views and meshes stale while they were built (live test, 2026-11-13: a new front 34 s after the Build
#: started).
BASE_BUILD_RUNNING = ("Not started: a Build runs for this character now and builds on the base body as it is — "
                      "change the base body after the Build")


def forget(character_name: str) -> None:
    """Drop what this process remembers of a DELETED character's Builds (the last run, its pin, the display row,
    the memos) so a later character of the same name — temporary NPCs are created and deleted all the time — does
    not inherit it. A run still in flight is left alone: its worker re-checks the row before every step."""
    with _lock:
        if character_name in _active:
            return
        _last.pop(character_name, None)
        _pins.pop(character_name, None)
        _deferred.pop(character_name, None)
        _queues.pop(character_name, None)
        _refit_items.pop(character_name, None)
    _tracks.pop(character_name, None)
    _run_all_last.pop(character_name, None)
    with _info_lock:
        _info_memo.pop(character_name, None)
    _open_memo.pop(character_name, None)
    try:
        from app.core import base_body
        base_body.forget_character(character_name)
    except Exception:  # noqa: BLE001 — what is left is only a stale display state
        logger.debug("Base-body state of %s not dropped", character_name, exc_info=True)


def running(character_name: str) -> bool:
    """Whether a Build of the character runs now (its worker is alive: a run or its kept follow-up)."""
    with _lock:
        return character_name in _active


#: Ruling A26 a (symmetrical to A20's ``BASE_BUILD_RUNNING``): a Build does not start while a base-body step of
#: the character is queued or running — it would build on a base that is being replaced (live test, 2026-11-13: the
#: skin step rewrote the base front 60 s into a Build, the dressed front was edited from the old one). ``step``
#: is ``base_step_in_flight``'s name of it.
BASE_STEP_RUNNING = "{step} is running — Build once it is done"
#: A Build whose plan raised (a malformed profile or item): recorded as its failure, nothing was built.
PLAN_FAILED = "The Build could not be planned — nothing was built: {error}"
#: Ruling A26 b: the base views changed under a running Build (a step that slipped in beside it) — it stops at
#: the next step instead of failing with "views missing". ``step`` is the step it stopped at.
BASE_CHANGED = "Base body changed during the Build ({step}) — Build again"
#: How often a deferred automatic Build looks whether the base step ended, and how long it waits at most
#: (Ruling A26 a / A22: a deferral, never a failure).
DEFERRED_POLL_S = 5.0
DEFERRED_WAIT_S = 3600.0
_deferred: Dict[str, str] = {}   # character -> the reason of the automatic Build waiting for a base step


def base_step_in_flight(character_name: str) -> str:
    """The base-body step of the character queued or running now, by name, "" when none (Ruling A26 a) — read
    from the registries the steps keep anyway, never a second one: the Base body tab's Run all
    (``_run_all_active``), the base views' reservations and the base model run
    (``base_body.base_steps_running``: a view's render, the skin step, Run all's views, the base model — each
    from its click on), the character's 3D generation guard when a base step holds it
    (``model3d.generation_holder``: re-rig, face retexture / cleanup, a fetched or resumed mesh job, the base
    refresh / face Improvements), an extension tip rebuild and a base mesh repair ("Repair again")."""
    with _lock:
        if character_name in _run_all_active:
            return "Base body Run all"
    from app.core import base_body, extension_tip, model3d
    steps = base_body.base_steps_running(character_name)
    if steps:
        return steps[0]
    holder = model3d.generation_holder(character_name)
    if holder:
        return holder
    if extension_tip.rebuild_running(character_name):
        return "Extension tip rebuild"
    from app.core import base_mesh_repair
    if base_mesh_repair.repair_running(character_name):
        return "Base mesh repair"
    return ""


#: The Build's steps that work on the plain (base) body itself (Ruling A55): only these count as base work in the
#: Base body tab. Every other step builds the outfit on top of the base body and leaves it as it is.
BASE_BUILD_STEPS = frozenset({"plain_body", "base_repair", "tip_smoothing"})
#: The Base body tab's neutral line while only work on top of the base body runs (Ruling A55).
OUTFIT_BUILDING = "An outfit model is building — the base body is not affected"


def base_activity(character_name: str) -> Dict[str, str]:
    """What of the character's 3D work runs now, split by whether it touches the base body (Ruling A55 — the Base
    body tab's status follows only its own steps): ``base`` names the base-body work in flight — a Build at one of
    ``BASE_BUILD_STEPS`` (that step's label) or ``base_step_in_flight`` (Run all, a view, the base model, a named
    holder of the generation guard, a tip rebuild) — "" when none; ``other`` is ``OUTFIT_BUILDING`` while, with no
    base work, an outfit model or garment is built (a Build at any other step, the outfit model's own run, an
    unnamed holder of the generation guard), else "". A Build that has not reached its first step yet is neither.
    Read-only, never raises."""
    out = {"base": "", "other": ""}
    try:
        with _lock:
            step = dict((_current.get(character_name) or {}).get("step") or {}) if character_name in _active else {}
        name = str(step.get("name") or "")
        if name in BASE_BUILD_STEPS:
            out["base"] = str(step.get("label") or name)
            return out
        out["base"] = base_step_in_flight(character_name)
        if out["base"]:
            return out
        from app.core import base_body, model3d
        if name or base_body.outfit_running(character_name) or model3d.generation_running(character_name):
            out["other"] = OUTFIT_BUILDING
    except Exception:  # noqa: BLE001 — a label, never a failure of the poll
        logger.debug("Base activity of %s not read", character_name, exc_info=True)
    return out


def _defer(character_name: str, reason: str, step: str) -> Dict[str, Any]:
    """An automatic start while a base step is in flight (Ruling A26 a): a deferral, not a failure (A22) — ONE
    waiter per character starts the automatic Build once no base step is in flight any more (it re-plans then;
    nothing to build ends at once). ``{"status": "deferred", "reason"}``."""
    message = BASE_STEP_RUNNING.format(step=step)
    with _lock:
        waiting = character_name in _deferred
        _deferred[character_name] = reason
    logger.info("Build %s (%s, automatic) deferred: %s", character_name, reason, message)
    if not waiting:
        try:
            threading.Thread(target=_deferred_waiter, args=(character_name,), daemon=True,
                             name=f"figure-build-deferred-{character_name}").start()
        except Exception:  # noqa: BLE001 — without a waiter the change stays pending (figure.pending_changes)
            with _lock:
                _deferred.pop(character_name, None)
            logger.warning("Build %s: deferral waiter not started", character_name, exc_info=True)
    return {"status": "deferred", "reason": message}


def _deferred_waiter(character_name: str, *, poll_s: Optional[float] = None,
                     timeout_s: Optional[float] = None) -> None:
    import time
    poll_s = DEFERRED_POLL_S if poll_s is None else poll_s
    deadline = time.monotonic() + (DEFERRED_WAIT_S if timeout_s is None else timeout_s)
    try:
        while base_step_in_flight(character_name):
            if time.monotonic() >= deadline:
                logger.info("Build %s: a base step still runs after %.0f s — the deferred automatic Build is "
                            "dropped (the change stays pending)", character_name, DEFERRED_WAIT_S)
                return
            time.sleep(poll_s)
    finally:
        with _lock:
            reason = _deferred.pop(character_name, None)
    if reason is not None and time.monotonic() < deadline:
        logger.info("Build %s: the base step is done — the deferred automatic Build (%s) starts", character_name,
                    reason)
        request(character_name, reason)


def build_lock(character_name: str) -> threading.Lock:
    """The character's Build lock: a run holds it from its plan to its last
    step (``_worker``); ``figure.delete_stored`` takes it without waiting and
    refuses while a Build holds it (Ruling 10a)."""
    with _lock:
        return _build_locks.setdefault(character_name, threading.Lock())


def _keep_followup_locked(character_name: str, reason: str, automatic: bool) -> None:
    """Keep ONE follow-up (caller holds ``_lock``): a manual request replaces an
    automatic one (it may retry cached failures), never the other way round."""
    queue = _queues.setdefault(character_name, deque())
    if not queue:
        queue.append((reason, automatic))
    elif queue[0][1] and not automatic:
        queue[0] = (reason, automatic)


def start(character_name: str, *, reason: str, automatic: bool = False) -> Dict[str, Any]:
    """Start a Build of the character: ``{"status": "started"}`` (the worker
    took it), ``"queued"`` (a run goes — ONE follow-up is kept, repeated calls
    keep one; it re-plans when it starts), ``"current"`` (nothing to build —
    for an ``automatic`` Build also when only cached chain failures are left,
    which only a manual Build retries), ``"off"`` (off the pipeline, with
    ``reason``), ``"failed"`` (the profile could not be read: ``reason``,
    recorded as the Build's failure — ruling F13 e), ``"base_busy"`` (a click
    while a base-body step of the character is queued or running — Ruling
    A26 a; ``reason`` names it, the routes answer 409) / ``"deferred"`` (the
    same for an automatic start: it starts once the step is done — a
    deferral, never a failure). ``automatic``: started
    by a trigger (``request``), not by a click (ruling 7a). A character retired in a world variant
    is ``"off"`` for a trigger; a click raises ``CharacterRetired`` (409)."""
    from app.core import variant_gate
    retired = variant_gate.inactive_reason(character_name)
    if retired and automatic:
        return {"status": "off", "reason": variant_gate.RETIRED_TEXT.format(name=character_name, reason=retired)}
    variant_gate.require_active(character_name)
    try:
        profile = _read_profile(character_name)
    except Exception as e:  # noqa: BLE001 — a DB / decoding error is the Build's failure, never "current"
        return _record_unread(character_name, reason, e)
    if not on_pipeline(character_name, profile=profile):
        return {"status": "off", "reason": OFF_PIPELINE}
    with _lock:
        if character_name in _active:
            _keep_followup_locked(character_name, reason, automatic)
            return {"status": "queued"}
    busy = base_step_in_flight(character_name)
    if busy:
        # Ruling A26 a: never beside a base step — a click is refused naming it, a trigger waits for it.
        if automatic:
            return _defer(character_name, reason, busy)
        return {"status": "base_busy", "reason": BASE_STEP_RUNNING.format(step=busy)}
    if not _runnable(plan(character_name, profile=profile, explicit=not automatic), not automatic):
        return {"status": "current"}
    with _lock:
        if character_name in _active:  # another start won the race
            _keep_followup_locked(character_name, reason, automatic)
            return {"status": "queued"}
        _queues[character_name] = deque([(reason, automatic)])
        _active.add(character_name)
        _current[character_name] = {"reason": reason, "step": None, "steps": []}
    threading.Thread(target=_worker, args=(character_name,), daemon=True,
                     name=f"figure-build-{character_name}").start()
    logger.info("Build %s started (%s%s)", character_name, reason, ", automatic" if automatic else "")
    if not automatic:
        _drop_held_build(character_name)
    return {"status": "started"}


def _drop_held_build(character_name: str) -> None:
    """A manual Build covers a held automatic one (Ruling A42): it plans the figure wanted now."""
    try:
        from app.core import generation_pause
        if generation_pause.is_paused(character_name):
            from app.core.task_queue import get_task_queue
            get_task_queue().drop_trigger(character_name, "build")
    except Exception:  # noqa: BLE001 — the held entry only stays listed
        logger.debug("Held Build of %s not dropped", character_name, exc_info=True)


# --- Automatic ------------------------------------------------------------------------

#: Profile key of the Figure tab's "Build automatically" (absent = on).
AUTO_BUILD_KEY = "figure_auto_build"


def auto_build_on(character_name: str, *, profile: Optional[Dict[str, Any]] = None) -> bool:
    """Whether triggers start the character's Build: the profile's
    ``figure_auto_build`` (absent = on) and the world switch of the automatic
    outfit renders (``model_refs._enabled()``, as for the T-pose pass before)."""
    from app.core import model_refs
    if not model_refs._enabled():
        return False
    return _profile_of(character_name, profile).get(AUTO_BUILD_KEY) is not False


def set_auto_build(character_name: str, enabled: bool) -> bool:
    """Store "Build automatically" (profile read-modify-write under the
    character's profile lock). Switching it off never stops a run going.
    The save's bool."""
    from app.core.keyed_lock import keyed_lock
    from app.models.character import get_character_profile, save_character_profile
    with keyed_lock("character_profile", character_name):
        profile = get_character_profile(character_name) or {}
        profile[AUTO_BUILD_KEY] = bool(enabled)
        return bool(save_character_profile(character_name, profile))


#: Triggers that only follow up on work done (a fit accepted, a new base model, a piece's detail changed): while an
#: outfit change nobody made by hand still waits for its Build, they wait with it (``request``).
FOLLOW_UP_TRIGGERS = ("piece_ready", "body_change", "detail_change")


def request(character_name: str, trigger: str) -> bool:
    """A trigger's way to the Build (module docstring): on the pipeline with
    ``auto_build_on`` → an automatic ``start(reason=trigger)``; True when it
    started or was kept as the follow-up. Else False — the change stays in
    ``figure.pending_changes``; a profile that cannot be read is recorded as
    the Build's failure (ruling F13 e). A request while a base-body step runs is
    deferred until it is done (Ruling A26 a) — True as well. While the
    character's automatic generation is paused the request is held instead
    (Ruling A42, ``generation_pause.hold_build``) — False. While a World Dev
    turn defers the character (``world_dev_media``) — False, recorded for the
    turn's end. While an automatic outfit change waits out its delay
    (``model_refs.automatic_build_waits``) a ``FOLLOW_UP_TRIGGERS`` request
    starts nothing — False: that change's own Build plans from the figure worn
    then and does this work too. Never raises."""
    try:
        from app.core import world_dev_media
        if world_dev_media.suppress_if_deferred(character_name, "figure_build.request", (trigger,)):
            logger.debug("Build %s not requested (%s): deferred by World Dev", character_name, trigger)
            return False
        try:
            profile = _read_profile(character_name)
        except Exception as e:  # noqa: BLE001 — recorded, never "not requested" in silence
            _record_unread(character_name, trigger, e)
            return False
        if not on_pipeline(character_name, profile=profile) or not auto_build_on(character_name, profile=profile):
            logger.debug("Build %s not requested (%s): off the pipeline or not automatic", character_name, trigger)
            return False
        from app.core import generation_pause, model_refs
        if trigger in FOLLOW_UP_TRIGGERS and model_refs.automatic_build_waits(character_name):
            logger.debug("Build %s not requested (%s): an automatic outfit change waits", character_name, trigger)
            return False
        if generation_pause.hold_build(character_name, trigger):
            # Ruling A42: paused — nothing starts; Resume asks again (the change stays marked meanwhile).
            return False
        return start(character_name, reason=trigger, automatic=True).get("status") in ("started", "queued",
                                                                                       "deferred")
    except Exception:  # noqa: BLE001 — a trigger never breaks its caller
        logger.exception("Build request of %s (%s) failed", character_name, trigger)
        return False


def wearers(item_id: str) -> List[str]:
    """The characters on the pipeline whose ``equipped_pieces`` hold
    ``item_id`` — every stored character, dormant and pooled ones included
    (they keep their figure). Sorted by name."""
    from app.models.character import get_character_profile, list_available_characters
    out: List[str] = []
    for name in list_available_characters(include_pooled=True):
        try:
            profile = get_character_profile(name) or {}
        except Exception:  # noqa: BLE001 — one unreadable profile never hides the rest
            logger.warning("Profile of %s unreadable for the wearers of %s", name, item_id, exc_info=True)
            continue
        if item_id not in (profile.get("equipped_pieces") or {}).values():
            continue
        if on_pipeline(name, profile=profile):
            out.append(name)
    return sorted(out, key=str.lower)


def state(character_name: str) -> Dict[str, Any]:
    """``{running, step, queued, deferred, failed, skipped, superseded, reason, finished_at}``:
    ``step`` the step in flight (``{name, label, jobs, item_id, index,
    count}``), ``queued`` the follow-ups kept (0 or 1); ``failed`` /
    ``skipped`` / ``finished_at`` of the last run that had steps;
    ``superseded`` its ``{step, label, note}`` when it ended superseded
    (Ruling A18), else None; ``paused`` its ``{step, label, note}`` when the
    character's pause stopped it (Ruling A42), else None; ``deferred`` the reason of an automatic Build that
    waits for a base step (Ruling A26 a), else None."""
    with _lock:
        deferred = _deferred.get(character_name)
        running = character_name in _active
        current = dict(_current.get(character_name) or {})
        queued = len(_queues.get(character_name) or ())
        last = dict(_last.get(character_name) or {})
    step = current.get("step") if running else None
    if step:
        step = {**step, "live": live_step(character_name)}  # A194
    return {"running": running, "step": step, "queued": queued,
            "deferred": deferred, "paused": dict(last["paused"]) if last.get("paused") else None,
            "failed": dict(last.get("failed") or {}), "skipped": list(last.get("skipped") or []),
            "superseded": dict(last["superseded"]) if last.get("superseded") else None,
            "reason": current.get("reason") if running else last.get("reason"),
            "finished_at": last.get("finished_at")}


def dismiss_failure(character_name: str, step: str) -> bool:
    """A166: forget the last run's failure of ``step`` (and, for ``assemble``, the recorded refusal of the figure
    delivered now, for ``plain_body`` / ``shape`` the remembered failure) — the status no longer says "a step failed"
    for it; the next Build tries it again. A chain that failed for its current input stays listed (its own row offers
    its fix). True when something was dropped."""
    from app.core import base_body
    dropped = False
    with _lock:
        last = _last.get(character_name)
        failed = (last or {}).get("failed") or {}
        if step in failed:
            failed.pop(step)
            dropped = True
    if step == "shape":
        try:
            _profile, wanted, _delivered, _items = _now(character_name)
            if base_body.shape_failure(character_name, wanted.shape, wanted.bsig) is not None:
                dropped = True
            base_body.clear_shape_failure(character_name, wanted.shape)
        except Exception:  # noqa: BLE001 — the last run's record is dropped either way
            logger.debug("Build %s: body shape failure not cleared", character_name, exc_info=True)
    elif step == "assemble":
        try:
            _profile, wanted, _delivered, _items = _now(character_name)
            if base_body.assemble_refusal(character_name, wanted.signature, _delivered) is not None:
                dropped = True
            base_body.clear_assemble_refusal(character_name, wanted.signature)
        except Exception:  # noqa: BLE001 — the last run's record is dropped either way
            logger.debug("Build %s: assembly refusal not cleared", character_name, exc_info=True)
    elif step == "plain_body":
        try:
            if base_body.plain_body_failure(character_name) is not None:
                dropped = True
            base_body.clear_plain_body_failure(character_name, base_body.base_identity(character_name))
        except Exception:  # noqa: BLE001 — the last run's record is dropped either way
            logger.debug("Build %s: plain body failure not cleared", character_name, exc_info=True)
    if dropped:
        base_body._invalidate_figure()
        _notify_build_changed()
    return dropped


#: The Build steps whose failure names ONE piece (``Step.item_id``): its garment chain (``_chain``: the error
#: "<garment step> — <reason>"), the Re-fit run's fit (``_run_refit``: ``fits``, the refused fit itself), the
#: template drape (``template``) and the texture from cut (``cut_texture``).
PIECE_FAILURE_STEPS = ("pieces", "hair", "fits", "template", "cut_texture")
_CHAIN_ERROR_STEP = re.compile(r"^([a-z_]+) — ")


def _answered_by(name: str, error: str, steps: frozenset) -> bool:
    """Whether a recorded failure of Build step ``name`` (``error``) is one of the garment ``steps`` a user's
    acceptance answers: a chain failure at one of them, the Re-fit run's refused fit for ``fit``, or a ``template`` /
    ``cut_texture`` step named directly in ``steps``."""
    if name == "fits":
        return "fit" in steps
    if name in ("template", "cut_texture"):
        return name in steps
    found = _CHAIN_ERROR_STEP.match(error)
    return bool(found and found.group(1) in steps)


def answer_piece_failure(character_name: str, item_id: str, steps) -> bool:
    """Ruling A69: the user took a result of the piece ``item_id`` that its checks refused — a refused fit accepted
    (``fit_attempts.accept``), a stored image or a kept mesh used (``garments.use_attempt`` / ``use_mesh``), or a
    cut-texture / template answer accepted. The last Build's failure of THAT piece at one of ``steps`` is answered by
    it and goes from the Build's state: the Figure tab's row, its head and the Build problem of the Figure and 3D tabs
    then follow the accepted result instead of saying "Failed" until the next Build (Kai's jeans, 2026-11-14: the Build
    of 22:03 failed at the fit, the user accepted that fit at 22:04, the figure was assembled with it — and the row
    said "Failed"). Every other failure of the run stays; a Build that runs later records its own (a newer refusal
    shows again). Returns whether anything went."""
    wanted = frozenset(steps)
    changed = False
    with _lock:
        last = _last.get(character_name)
        failed = (last or {}).get("failed") or {}
        for name in [n for n in PIECE_FAILURE_STEPS if n in failed]:
            entry = failed[name]
            items = dict(entry.get("items") or {entry.get("item_id"): entry.get("error")})
            error = str(items.get(item_id) or "")
            if item_id not in items or not _answered_by(name, error, wanted):
                continue
            items.pop(item_id)
            changed = True
            if not items:
                failed.pop(name)
                continue
            first, first_error = next(iter(items.items()))
            per_item = dict(entry.get("failures") or {})
            if entry.get("item_id") and entry.get("failure"):
                per_item.setdefault(entry["item_id"], entry["failure"])
            per_item.pop(item_id, None)
            first_failure = per_item.pop(first, None)
            base = {k: v for k, v in entry.items() if k not in ("items", "failure", "failures")}
            failed[name] = {
                **base, "item_id": first, "error": first_error,
                **({"failure": first_failure} if first_failure else {}),
                **({"items": items} if len(items) > 1 else {}),
                **({"failures": per_item} if per_item else {}),
            }
    if changed:
        _notify_build_changed()
        logger.info("Build %s: the failure of %s answered by the user's acceptance (%s)", character_name, item_id,
                    ", ".join(sorted(wanted)))
    return changed


def _worker(character_name: str) -> None:
    """The character's Build worker: every queued run, then ONE ``BUILD_FINISHED_EVENT``. An error outside a run's
    own try (the row check, the pause hold, the push) never leaves the name active for good — the worker clears
    its slot, logs and still emits; a character deleted meanwhile is forgotten (``forget``)."""
    try:
        _worker_loop(character_name)
    except Exception:  # noqa: BLE001 — a worker reports, never raises
        logger.exception("Build worker %s ended by an error", character_name)
        with _lock:
            _active.discard(character_name)
            _current.pop(character_name, None)
            _queues.pop(character_name, None)
    if _character_gone(character_name, quiet=True):
        forget(character_name)
    # The worker is gone (its last run and every kept follow-up are done): ONE event per worker, never per run —
    # the temporary-NPC finisher (``npc_assets``, Ruling A13b) reads ``state`` and continues from here.
    from app.core import hooks
    hooks.emit(BUILD_FINISHED_EVENT, character=character_name)


def _worker_loop(character_name: str) -> None:
    while True:
        with _lock:
            queue = _queues.get(character_name)
            if not queue:
                _active.discard(character_name)
                _current.pop(character_name, None)
                break
            reason, automatic = queue.popleft()
            refit_item = _refit_items.pop(character_name, "") if reason == REFIT_REASON else ""
            _current[character_name] = {"reason": reason, "step": None, "steps": []}
        if _character_gone(character_name):
            # Deleted since the request (a World Dev undo of the create included): neither a Build nor a
            # re-fit runs, and an automatic Build is not recorded as held for a name without a row.
            logger.info("Build %s (%s): character deleted — skipped", character_name, reason)
            with _lock:
                _current.pop(character_name, None)
            continue
        if automatic and not refit_item:
            from app.core import generation_pause
            if generation_pause.hold_build(character_name, reason):
                continue   # Ruling A42: a kept automatic follow-up waits for the Resume
        _notify_build_changed()
        try:
            with build_lock(character_name):
                if refit_item:
                    _run_refit(character_name, refit_item)
                else:
                    _run(character_name, reason, automatic=automatic)
        except Exception:  # noqa: BLE001 — a worker reports, never raises
            logger.exception("Build %s (%s) failed", character_name, reason)
        finally:
            _notify_build_changed()


def _notify_build_changed() -> None:
    """Ruling A136: a Build (or re-fit) of a character started or ended — push the admin-only topic
    ``generation`` to the admins' connections (a topic, never data; Build state is admin-only, so never to the
    character's avatar), so an open piece dialog and the Figure tab reload instead of keeping stale text."""
    from app.core import sync_topics
    sync_topics.notify("generation", to=sync_topics.Admins())


def _tracked(character_name: str, label: str):
    """A task-queue display row (``track_start``); (queue, id) or (None, "")."""
    try:
        from app.core.task_queue import get_task_queue
        queue = get_task_queue()
        return queue, queue.track_start(TRACK_TYPE, label, agent_name=character_name, start_running=True)
    except Exception:  # noqa: BLE001 — the display row is optional
        logger.debug("Build of %s not tracked", character_name, exc_info=True)
        return None, ""


def _character_gone(character_name: str, *, quiet: bool = False) -> bool:
    """Whether the character's row is CONFIRMED missing — deleted since the Build was queued (a World Dev undo
    of the create included), or retired in a world variant meanwhile (``variant_gate``), which gets no Build either. A read error is no verdict (False, logged): treating it as gone would drop the
    Build of a character that exists (same rule as ``model_refs._character_still_exists``). The worker's
    check logs a read error as a warning; the re-checks inside ``_run`` pass ``quiet`` (debug), so one
    Build logs it once."""
    try:
        from app.models.character import character_row_exists
        from app.core.variant_gate import inactive_reason
        return not character_row_exists(character_name) or bool(inactive_reason(character_name))
    except Exception as e:  # noqa: BLE001
        (logger.debug if quiet else logger.warning)(
            "Build %s: row check failed, building anyway: %s", character_name, e)
        return False


def _run(character_name: str, reason: str, *, automatic: bool = False) -> None:
    """One Build: re-plan, then every step in order (module docstring). An
    ``automatic`` run reports a cached chain failure without running it; a
    manual one retries it. A character deleted since the request gets nothing — checked by ``_worker``, again
    before the first hairstyle is minted (which would create an item for a name without a row) and again
    before the plan."""
    from app.core import garment_hair
    if _character_gone(character_name, quiet=True):
        logger.info("Build %s: character deleted — skipped", character_name)
        return
    try:
        # Hairstyles (plan Task 13): a humanoid without one gets its first, worn, before anything is planned.
        garment_hair.ensure_hairstyle(character_name)
    except ValueError as e:
        logger.info("Build %s: no hairstyle (%s)", character_name, e)
    except Exception as e:  # noqa: BLE001 — a hairstyle that cannot be made never blocks the Build
        logger.warning("Build %s: the first hairstyle was not made: %s", character_name, e)
    if _character_gone(character_name, quiet=True):
        logger.info("Build %s: character deleted — skipped", character_name)
        return
    try:
        profile = _read_profile(character_name)
    except Exception as e:  # noqa: BLE001 — ruling F13 e: failed, never "nothing to build"
        _record_unread(character_name, reason, e)
        return
    _run_planned(character_name, reason, profile, automatic=automatic)


def _figure_text(fig) -> str:
    """How a superseded step names the figure the follow-up builds."""
    return f"figure {fig.signature} (shape {fig.shape})"


def _moved_fields(old: Dict[str, Any], new: Dict[str, Any]) -> str:
    """The ``Figure.as_dict`` keys that differ, in their order — what moved."""
    return ", ".join(k for k in dict.fromkeys([*old, *new]) if old.get(k) != new.get(k)) or "figure"


def _pin(character_name: str, wanted) -> None:
    with _lock:
        _pins[character_name] = wanted


def _check_pin(character_name: str) -> None:
    """``StepSuperseded`` when the wanted figure of now is not the one the run pinned (Ruling A18). A profile
    that cannot be read is no verdict here (the step reports it)."""
    with _lock:
        pinned = _pins.get(character_name)
    if pinned is None:
        return
    try:
        _profile, wanted, _delivered, _items = _now(character_name)
    except Exception:  # noqa: BLE001 — the step itself fails on it
        return
    if wanted.as_dict() != pinned.as_dict():
        raise StepSuperseded(SUPERSEDED.format(why=WANTED_MOVED.format(
            fields=_moved_fields(pinned.as_dict(), wanted.as_dict())), new=_figure_text(wanted)))


#: Steps that write the base views themselves: the run takes its base snapshot again after them (Ruling A26 b).
BASE_WRITING_STEPS = frozenset({"plain_body"})


def _base_snapshot(character_name: str) -> Optional[Tuple[str, Dict[str, str]]]:
    """``(base signature, {view: sha256})`` of the character's base views now ("" for a missing one) — what a
    running Build compares before each step (Ruling A26 b). None when it cannot be read (no verdict then)."""
    try:
        from app.core import base_body
        from app.core.model_refs import find_ref_image
        bsig = base_body.base_signature(character_name)
        return bsig, {v: base_body.file_sha256(find_ref_image(character_name, base_body._kind(v), bsig))
                      for v in base_body.BASE_VIEWS}
    except Exception:  # noqa: BLE001 — no snapshot, no verdict; the steps report their own errors
        logger.debug("Build %s: base snapshot not read", character_name, exc_info=True)
        return None


def _base_changed(character_name: str, snapshot: Optional[Tuple[str, Dict[str, str]]]) -> List[str]:
    """The base views whose content is not the run's snapshot any more ([] without a snapshot). Another base
    SIGNATURE is no verdict here: the wanted figure moved with it, the pin says so (Ruling A18 — superseded,
    with its follow-up)."""
    if snapshot is None:
        return []
    now = _base_snapshot(character_name)
    if now is None or now[0] != snapshot[0]:
        return []
    return [v for v in snapshot[1] if now[1].get(v, "") != snapshot[1][v]]


def _step_text(step: Step) -> str:
    return step.name.replace("_", " ")


def _run_planned(character_name: str, reason: str, profile: Dict[str, Any], *, automatic: bool) -> None:
    """``_run`` after the profile was read: plan, then every step in order. The run pins the wanted figure of
    its plan (Ruling A18, module docstring); a step that raises ``StepSuperseded`` ends the run without a
    failure and keeps ONE follow-up."""
    from app.core import figure
    from app.core.timeutils import utc_now_iso
    explicit = not automatic
    try:
        resolved = figure._delivered(character_name, profile=profile)
        steps = plan(character_name, profile=profile, explicit=explicit, resolved=resolved)
    except Exception as e:  # noqa: BLE001 — a plan that raises is the Build's failure, never a silent run
        message = PLAN_FAILED.format(error=str(e) or type(e).__name__)
        logger.exception("Build %s (%s): %s", character_name, reason, message)
        with _lock:
            _last[character_name] = {"failed": {"build": {"error": message, "item_id": ""}}, "skipped": [],
                                     "reason": reason, "finished_at": utc_now_iso(), "superseded": None}
        return
    if automatic:
        # Rulings 8a / A11: an outdated plain body, a part mesh and the take-out stay listed (the UI's pending
        # change), an automatic run never builds them; a missing plain body carries no ``manual`` and runs.
        steps = [s for s in steps if not s.manual]
    if not _runnable(steps, explicit):
        logger.info("Build %s (%s): nothing to build", character_name, reason)
        return
    busy = base_step_in_flight(character_name)
    if busy:
        # Ruling A26 a, for a run that slipped past ``start`` (a kept follow-up, a race with a click): nothing
        # is built beside a base step — an automatic run waits for it, a manual one says why it did not start.
        if automatic:
            _defer(character_name, reason, busy)
        else:
            with _lock:
                _last[character_name] = {"failed": {"build": {"error": BASE_STEP_RUNNING.format(step=busy),
                                                              "item_id": ""}},
                                         "skipped": [s.name for s in steps], "reason": reason,
                                         "finished_at": utc_now_iso(), "superseded": None}
            logger.info("Build %s (%s) not run: %s", character_name, reason, BASE_STEP_RUNNING.format(step=busy))
        return
    with _lock:
        _current[character_name] = {"reason": reason, "step": None, "steps": [s.as_dict() for s in steps]}
    _pin(character_name, resolved[0])
    # Ruling A26 b: the base views as the run found them — a change under it stops it at the next step.
    snapshot = _base_snapshot(character_name)
    queue, task_id = _tracked(character_name, f"Build · {character_name} (0/{len(steps)})")
    failed: Dict[str, Dict[str, Any]] = {}
    skipped: List[str] = []
    fresh_failures: List[str] = []   # pieces this run tried and failed (``ASSEMBLE_GATE_STEPS``)
    superseded: Optional[Dict[str, str]] = None
    paused: Optional[Dict[str, str]] = None
    kept_base: set = set()           # {"plain_body"} once its refresh failed and the rigged body before it stays in use
    drape_failed: set = set()        # pieces whose drape failed in this run: their cut texture is not paid for
    from app.core import generation_pause
    try:
        for index, step in enumerate(steps, 1):
            if _character_gone(character_name, quiet=True):
                # Deleted mid-run (a temporary NPC's pool cap, a World Dev undo): nothing more is spent on it.
                logger.info("Build %s: character deleted — stopped before %s", character_name, step.label)
                break
            if automatic and generation_pause.is_paused(character_name):
                # Ruling A42: the step before has finished; nothing after it starts — held for the Resume.
                paused = _paused_here(character_name, reason, step, queue, task_id)
                break
            shown = step.running_label(explicit)
            label = f"Build · {character_name} ({index}/{len(steps)} {shown})"
            with _lock:
                _current[character_name]["step"] = {**step.as_dict(), "label": shown, "index": index,
                                                    "count": len(steps)}
            if queue is not None and task_id:
                try:
                    queue.track_update_label(task_id, label)
                except Exception:  # noqa: BLE001
                    logger.debug("Build track %s not relabelled", task_id, exc_info=True)
                _tracks[character_name] = (queue, task_id, label)
            if DEPENDS.get(step.name, set()) & ((set(failed) | set(skipped)) - kept_base):
                if step.name not in skipped:
                    skipped.append(step.name)
                logger.info("Build %s: %s skipped — it needs %s", character_name, step.label,
                            sorted(DEPENDS[step.name] & ((set(failed) | set(skipped)) - kept_base)))
                continue
            if step.name == "cut_texture" and step.item_id in drape_failed:
                # 2026-12-16: the texture of a piece whose drape failed would be paid for and shown nowhere — and a
                # changed parameter that fixes the drape cuts a new pattern, so it would be painted again.
                if step.name not in skipped:
                    skipped.append(step.name)
                logger.info("Build %s: %s skipped — the drape of %s failed in this Build", character_name,
                            step.label, _item_name(step.item_id))
                continue
            if step.name == "assemble" and fresh_failures:
                # A piece this run tried and could not make: assembling now would publish a figure that leaves it
                # out without a word — the failure is reported, the next Build retries it and then assembles.
                if step.name not in skipped:
                    skipped.append(step.name)
                logger.info("Build %s: %s skipped — failed in this Build: %s", character_name, step.label,
                            ", ".join(_item_name(i) for i in fresh_failures))
                continue
            changed = _base_changed(character_name, snapshot)
            plain_ran = False
            plain_identity = ""
            if changed:
                error = BASE_CHANGED.format(step=_step_text(step))
                logger.warning("Build %s: base views %s changed during the Build — stopped before %s",
                               character_name, ", ".join(changed), step.label)
            elif step.failed and automatic:
                # Ruling 7a: an automatic Build never spends a chain that failed for this input.
                error = StepError(step.failed, step.failure)
            else:
                try:
                    if step.name not in UNPINNED_STEPS:
                        _check_pin(character_name)
                    if step.name == "plain_body":
                        _wait_base_views(character_name)
                        from app.core import base_body as _bb_id
                        try:
                            plain_identity = _bb_id.base_identity(character_name)
                        except Exception:  # noqa: BLE001
                            plain_identity = ""
                        plain_ran = True
                    error = _run_step(character_name, step, explicit)
                except BuildPaused:
                    # Ruling A42: the chain of this step waits held in the garment FIFO.
                    paused = _paused_here(character_name, reason, step, queue, task_id)
                    break
                except StepSuperseded as e:
                    # Ruling A18: the figure moved — not a failure; ONE follow-up builds the figure wanted now.
                    superseded = {"step": step.name, "label": step.label, "note": str(e)}
                    logger.info("Build %s: %s superseded — %s", character_name, step.label, e)
                    from app.core import model_refs
                    if not (automatic and model_refs.automatic_build_waits(character_name)):
                        # Else the change that moved the figure asks for its Build itself once it has lasted.
                        with _lock:
                            _keep_followup_locked(character_name, SUPERSEDED_REASON, automatic)
                    if queue is not None and task_id:
                        try:
                            queue.track_update_label(task_id, f"Build · {character_name} — superseded, the "
                                                              "follow-up builds the figure wanted now")
                        except Exception:  # noqa: BLE001
                            logger.debug("Build track %s not relabelled", task_id, exc_info=True)
                    break
                if not error and step.name in REPIN_STEPS:
                    try:
                        _pin(character_name, _now(character_name)[1])   # the Build's own change of the figure
                    except Exception:  # noqa: BLE001 — the next step reports an unreadable profile
                        logger.debug("Build %s: pin not renewed", character_name, exc_info=True)
                if step.name in BASE_WRITING_STEPS:
                    snapshot = _base_snapshot(character_name)   # the Build's own change of the base views
                elif _base_changed(character_name, snapshot):
                    # Ruling A26 b: the base changed while the step ran — what it made stands on the replaced
                    # base, and a failure is BECAUSE of that (a live test: "views missing" for a dressed front edited
                    # from the replaced base front). Stop here, never with the step's own error.
                    logger.warning("Build %s: the base views changed while %s ran (%s)", character_name,
                                   step.label, error or "done")
                    error = BASE_CHANGED.format(step=_step_text(step))
                    changed = ["changed"]
            if plain_ran and plain_identity and not changed:
                _note_plain_body_outcome(character_name, plain_identity, error)
            if error:
                logger.warning("Build %s: %s failed: %s", character_name, step.label, error)
                if step.name == "template":
                    drape_failed.add(step.item_id)
                if (explicit and step.name in ASSEMBLE_GATE_STEPS and not step.failed and not changed
                        and _failure_recorded(character_name, step)):
                    fresh_failures.append(step.item_id)
                failure, error = getattr(error, "failure", None), str(error)
                entry = failed.get(step.name)
                if entry is None:
                    failed[step.name] = {"error": error, "item_id": step.item_id,
                                         **({"failure": failure} if failure else {})}
                else:
                    entry.setdefault("items", {entry["item_id"]: entry["error"]})[step.item_id] = error
                    if failure:
                        entry.setdefault("failures", {})[step.item_id] = failure
                if step.name == "plain_body" and not changed and _base_kept(character_name):
                    kept_base.add(step.name)
                    logger.info("Build %s: goes on with the base body in use", character_name)
                elif step.name in STOP_STEPS or changed:
                    # Ruling C4: a refused view stops the Build here — nothing is meshed or assembled
                    # from what it left; the figure delivered before stays served. Ruling A26 b: so does a base
                    # that changed under the Build.
                    rest = [s.name for s in steps[index:] if s.name not in skipped]
                    skipped.extend(dict.fromkeys(rest))
                    logger.info("Build %s stopped at %s — skipped: %s", character_name, step.label,
                                ", ".join(dict.fromkeys(rest)) or "nothing")
                    break
            else:
                logger.info("Build %s: %s done", character_name, step.label)
            if step.name == "pieces" and not (index < len(steps) and steps[index].name == "pieces"):
                # The last own-mesh piece is done: a fit that landed may have moved a template drape's key.
                added = _replan_templates(character_name, steps[index:], explicit)
                if added:
                    steps[index:index] = added
                    with _lock:
                        _current[character_name]["steps"] = [s.as_dict() for s in steps]
    finally:
        with _lock:
            _pins.pop(character_name, None)
            _last[character_name] = {"failed": failed, "skipped": skipped, "reason": reason,
                                     "finished_at": utc_now_iso(), "superseded": superseded, "paused": paused}
        if queue is not None and task_id:
            try:
                queue.track_finish(task_id, error="; ".join(f"{k}: {v['error']}" for k, v in failed.items()))
            except Exception:  # noqa: BLE001
                logger.debug("Build track %s not finished", task_id, exc_info=True)


#: The piece steps whose FIRST failure in a MANUAL run (not a cached one the plan listed "failed — Retry") holds that
#: run's assembly: the figure is not published with the piece silently left out; a repeated failure is listed and
#: the figure is assembled without the piece. Only a failure that is now RECORDED (``_failure_recorded``) holds it —
#: a drape left due (timeout, interrupted, no Blender), a drape held by the retry budget or a chain deferred by load
#: or the media switch records nothing and would hold every Build. An automatic run never holds it: nothing re-runs
#: a recorded failure automatically (ruling 7a), so it assembles without the piece (Ruling A119).
ASSEMBLE_GATE_STEPS = frozenset({"pieces", "template"})


def _failure_recorded(character_name: str, step: Step) -> bool:
    """Whether the failure of ``step`` (a ``pieces`` / ``template`` step that just failed) is now recorded — the
    next plan lists it "failed — Retry" (``_chain_step`` / ``_template_step`` judged again). False on any error:
    the assembly then runs without the piece (Ruling A119)."""
    try:
        profile, _wanted, delivered, _items = _now(character_name)
        if step.name == "template":
            again = _template_step(character_name, step.item_id, delivered, profile)
        else:
            again = _chain_step(character_name, step.name, step.item_id, step.label, profile)
        return bool(again is not None and again.failed)
    except Exception:  # noqa: BLE001 — a re-check, never the run's failure
        logger.debug("Build %s: failure of %s not re-checked", character_name, step.label, exc_info=True)
        return False


def _replan_templates(character_name: str, rest: List[Step], explicit: bool) -> List[Step]:
    """The template drapes due NOW that ``rest`` (the run's steps still to come) does not hold — after the own-mesh
    pieces, whose accepted fits fold into a drape's key (a boot under trousers, A237). An automatic run takes only
    the runnable ones (``_runnable``). [] on any failure: the next plan lists what is left."""
    try:
        profile, wanted, delivered, _items = _now(character_name)
        planned = {s.item_id for s in rest if s.name == "template"}
        due = [step for item_id in wanted.template if item_id not in planned
               for step in [_template_step(character_name, item_id, delivered, profile)] if step is not None]
    except Exception:  # noqa: BLE001 — a re-check, never the run's failure
        logger.debug("Build %s: template drapes not re-checked", character_name, exc_info=True)
        return []
    due = _runnable(due, explicit)
    if due:
        logger.info("Build %s: after the own-mesh pieces — %s", character_name, "; ".join(s.label for s in due))
    return due


def _paused_here(character_name: str, reason: str, step: Step, queue, task_id: str) -> Dict[str, str]:
    """An automatic run stopped by the pause before ``step`` (Ruling A42): held for the Resume; the run's
    ``paused`` record."""
    from app.core import generation_pause
    generation_pause.hold_build(character_name, reason)
    note = generation_pause.BUILD_PAUSED.format(step=step.label)
    logger.info("Build %s: automatic generation paused — stopped before %s", character_name, step.label)
    if queue is not None and task_id:
        try:
            queue.track_update_label(task_id, f"Build · {character_name} — paused before {step.label}")
        except Exception:  # noqa: BLE001
            logger.debug("Build track %s not relabelled", task_id, exc_info=True)
    return {"step": step.name, "label": step.label, "note": note}


# --- Steps (each returns "" or the error) --------------------------------------------

#: A194: the task-queue row of the Build in flight per character — ``(queue, task_id, label)`` — so the live CPU
#: progress of the running step reaches the row ("Build · Kai (3/7 Fit …) — Garment fit · Cloth substeps 96/400 · 42 s").
_tracks: Dict[str, Tuple[Any, str, str]] = {}


def live_step(character_name: str) -> Optional[Dict[str, Any]]:
    """A194: the live CPU progress of the step in flight (``cpu_progress.snapshot``), None when none reports."""
    from app.core import cpu_progress
    return cpu_progress.snapshot(f"figure:{character_name}")


def _run_step(character_name: str, step: Step, explicit: bool) -> str:
    """Run one step: "" or its error (an exception is the error). A194: the step runs in the character's
    ``cpu_progress`` scope, so every Blender run / refit compute in it reports into the Build's live line."""
    from app.core import cpu_progress
    track = _tracks.pop(character_name, None)
    relabel = cpu_progress.track_relabel(*track) if track else None
    with cpu_progress.scope(f"figure:{character_name}", relabel=relabel):
        return _run_step_inner(character_name, step, explicit)


def _base_kept(character_name: str) -> bool:
    """Whether a refresh of the plain body that just failed left the rigged one in use (``base_body.pending_base``)."""
    from app.core import base_body
    try:
        return bool(base_body.pending_base_error(character_name, base_body.base_signature(character_name)))
    except Exception:  # noqa: BLE001 — unknown: the Build stops as for any failed plain body
        logger.warning("Build %s: base body not readable after its failure", character_name, exc_info=True)
        return False


def _note_plain_body_outcome(character_name: str, identity: str, error: Any) -> None:
    """Record or clear the plain-body failure memo after ``_run_plain_body`` ran. Transient outcomes (load/busy,
    ``MediaGenerationDisabled``, cancellation) and the A96 side-view hold (``view_facing.HOLD_PREFIX``) record no
    memo; success clears any memo of ``identity`` (and of the current identity if it moved). A failure that leaves
    only the rig to do clears it too: the next Build, an automatic one included, orders that one rig job; when that
    fails as well (``base_body.rig_again``), the failure is remembered."""
    from app.core import base_body, view_facing
    from app.imagegen.base import media_generation_enabled
    if not error:
        base_body.clear_plain_body_failure(character_name, identity)
        try:
            now_id = base_body.base_identity(character_name)
            if now_id and now_id != identity:
                base_body.clear_plain_body_failure(character_name, now_id)
        except Exception:  # noqa: BLE001
            pass
        return
    text = str(error)
    if (getattr(error, "transient", False)
            or not media_generation_enabled()
            or text.startswith(view_facing.HOLD_PREFIX)):
        return
    try:
        rig_only = bool(base_body.base_refresh_plan(character_name, missing=True).get("rig"))
    except Exception:  # noqa: BLE001 — the step's own error is what counts, never this look
        logger.warning("Build %s: plain body plan not readable after its failure", character_name, exc_info=True)
        rig_only = False
    if rig_only:
        base_body.clear_plain_body_failure(character_name, identity)
        return
    base_body.record_plain_body_failure(character_name, identity, text)


def _run_step_inner(character_name: str, step: Step, explicit: bool) -> str:
    from app.core import base_body, model3d
    from app.imagegen.base import require_media_character
    try:
        require_media_character(character_name)
        if step.name in SLOT_STEPS:
            with model3d.generation_slot(character_name):
                return _RUNNERS[step.name](character_name, step, explicit)
        return _RUNNERS[step.name](character_name, step, explicit)
    except (StepSuperseded, BuildPaused):
        raise  # Ruling A18: not the step's failure — ``_run_planned`` ends the run and keeps the follow-up
    except Exception as e:  # noqa: BLE001 — the step failed, the run goes on
        logger.exception("Build %s: %s failed", character_name, step.label)
        text = str(e) or type(e).__name__
        if step.name == "plain_body" and base_body.is_transient(e):
            return StepError(text, transient=True)
        return text


def _now(character_name: str):
    """``(profile, wanted, delivered, items)`` judged now — the profile read strictly (a read error fails the
    step, ruling F13 e)."""
    from app.core import figure
    profile = _read_profile(character_name)
    wanted, delivered = figure._delivered(character_name, profile=profile)
    return profile, wanted, delivered, figure._items_of(profile, None)


#: How long the Build's plain body step waits for base views rendered beside it (Ruling A20), and how often it
#: looks.
BASE_VIEWS_WAIT_S = 1800.0
BASE_VIEWS_POLL_S = 2.0


def _wait_base_views(character_name: str, *, timeout_s: Optional[float] = None,
                     poll_s: Optional[float] = None) -> List[str]:
    """Ruling A20: before the Build's plain body step judges what is missing, the base views reserved by a
    render beside it (a view's Regenerate or the skin step started before the Build — the routes refuse new
    ones while it runs) are waited for, so the plain body is judged and meshed from the views that run
    leaves, never from the front it replaces. Returns the views still reserved after ``timeout_s`` (then the
    step goes on: ``generate_base_images`` serialises on the character's render lock)."""
    import time
    from app.core import base_body
    timeout_s = BASE_VIEWS_WAIT_S if timeout_s is None else timeout_s
    poll_s = BASE_VIEWS_POLL_S if poll_s is None else poll_s
    deadline = time.monotonic() + timeout_s
    logged = False
    while True:
        busy = [v for v, st in base_body.base_status(character_name).items() if st.get("running")]
        if not busy or time.monotonic() >= deadline:
            if busy:
                logger.warning("Build %s: base views %s still render after %.0f s — the plain body step goes on",
                               character_name, ", ".join(busy), timeout_s)
            elif logged:
                logger.info("Build %s: the base views rendered beside it are done", character_name)
            return busy
        if not logged:
            logger.info("Build %s: waiting for the base views being rendered (%s) before the plain body step",
                        character_name, ", ".join(busy))
            logged = True
        time.sleep(poll_s)


def _run_plain_body(character_name: str, step: Step, explicit: bool = False) -> str:
    """The plain body's views (all four in one run when the front is among them — the
    others edit the new front — else each view alone), then its model; forced. A skin step left due by load
    (plan ``skin``, review 08b#2) runs first and alone on the stored neutral front — the current front is not
    rendered again; load raises (the step's error, the step stays due, nothing is meshed from the neutral front).
    Plan ``rig``: the stored mesh of the current views gets its rig again, nothing else is made."""
    from app.core import base_body, base_skin, view_facing
    refresh = base_body.base_refresh_plan(character_name, missing=True)
    if refresh.get("rig"):
        result = base_body.generate_base_model(character_name, rig_only=True)
        return "" if result.get("ok") else str(result.get("error") or "Rig generation failed")
    if refresh.get("skin"):
        base_skin.apply_skin_step(character_name, raise_load=True)
    views = list(refresh.get("views") or ())
    if views:
        if "front" in views:
            results = base_body.generate_base_images(character_name, force=True)
        else:
            results = {}
            for view in views:
                results.update(base_body.generate_base_images(character_name, view=view, force=True))
        missing = [v for v in views if not results.get(v)]
        if missing:
            status = base_body.base_status(character_name)
            entries = [status.get(v) or {} for v in missing]
            error = next((st.get("error") for st in entries if st.get("error")), None)
            recorded = [st for st in entries if st.get("failed") or st.get("error") or st.get("busy")]
            text = f"views {', '.join(missing)} — {error or 'render failed'}"
            if recorded and all(st.get("busy") for st in recorded):
                return StepError(text, transient=True)
            return text
    if refresh.get("model") or views:
        holds = _side_view_holds(character_name)
        if holds and _free_text_wardrobe(character_name):
            # Ruling A13b / plan E5: nobody looks at a temporary NPC's side views — its Build is started by the
            # NPC finisher, so a hold would strand it in the pool. Built as they are, the hold logged.
            logger.warning("Build %s: side views held (%s) — built anyway (free-text wardrobe)", character_name,
                           "; ".join(holds))
            holds = []
        if holds:
            # Ruling A96: no hub jobs on side views the user must look at first — the tab names what to do; the
            # base model's own button builds it anyway (the user's decision).
            return view_facing.HOLD_PREFIX + "; ".join(holds)
        result = base_body.generate_base_model(character_name, force=True)
        if not result.get("ok"):
            return str(result.get("error") or "Base model generation failed")
    return ""


def _free_text_wardrobe(character_name: str) -> bool:
    """Whether the character dresses by free text (a temporary NPC, Ruling A13b); False when unreadable."""
    try:
        from app.core.outfit_renderer import is_free_text_npc
        return is_free_text_npc(_read_profile(character_name))
    except Exception:  # noqa: BLE001 — the ordinary rules apply
        return False


def _side_view_holds(character_name: str) -> List[str]:
    """``view_facing.side_view_holds`` of the stored base side views (Ruling A96); [] when they cannot be found."""
    from app.core import base_body, view_facing
    from app.core.model_refs import find_ref_image
    bsig = base_body.base_signature(character_name)
    if not bsig:
        return []
    sides = {v: find_ref_image(character_name, base_body._kind(v), bsig) for v in view_facing.SIDE_VIEWS}
    return view_facing.side_view_holds(sides["left"], sides["right"])


#: The Build's label of the base mesh repair step.
MESH_REPAIR_LABEL = "Base mesh repair (local)"


def _mesh_repair_due(character_name: str, bsig: str) -> bool:
    """Whether the stored base model ``bsig`` needs its mesh repair (``model3d.mesh_repair_state`` ``due``);
    False without a stored base model or when the state cannot be read."""
    from app.core import model3d
    try:
        state = model3d.mesh_repair_state(character_name, bsig) if bsig else None
    except Exception:  # noqa: BLE001 — a plan never fails on it
        logger.debug("Build %s: mesh repair state not read", character_name, exc_info=True)
        return False
    return bool(state and state.get("due"))


def _run_base_repair(character_name: str, step: Step, explicit: bool = False) -> str:
    """The base mesh repair of the stored base model when it is (still) due — a plain body rebuilt before it
    in this Build was repaired by its own run. Local; the base's changed bytes refit what is fitted on it."""
    from app.core import base_body, model3d
    bsig = base_body.base_signature(character_name)
    if not _mesh_repair_due(character_name, bsig):
        return ""
    result = model3d.rebuild_extension_rig(character_name, bsig, force=True, repair=True)
    if not result.get("ok"):
        return str(result.get("error") or (result.get("extension_rig") or {}).get("reason")
                   or "Base mesh repair failed")
    return ""


#: The Build's label of the tip smoothing step (Ruling A43).
TIP_SMOOTHING_LABEL = "Tip smoothing (local)"


def _tip_smoothing_due(character_name: str, bsig: str) -> bool:
    """Whether the stored base model ``bsig`` needs its tip smoothing (``extension_tip.model_tip_smoothing_due``);
    False without a stored base model, without a switched-on ``pair_tip`` group or when it cannot be read."""
    from app.core import extension_tip, model3d
    try:
        path = model3d.find_model3d(character_name, bsig) if bsig else None
        if path is None:
            return False
        meta = model3d._read_sidecar(path)
        meta.setdefault("rig", model3d.required_rig(character_name))
        return extension_tip.model_tip_smoothing_due(character_name, path, meta)
    except Exception:  # noqa: BLE001 — a plan never fails on it
        logger.debug("Build %s: tip smoothing state not read", character_name, exc_info=True)
        return False


def _has_tip_smoothing(character_name: str, bsig: str) -> bool:
    """Whether the stored base model ``bsig`` shows a tip smoothing row (``extension_tip.tip_smoothing_state``)."""
    from app.core import extension_tip
    return bool(bsig) and extension_tip.tip_smoothing_state(character_name, bsig) is not None


def _run_tip_smoothing(character_name: str, step: Step, explicit: bool = False) -> str:
    """The extension rebuild of the stored base model when its tip smoothing is (still) due — a base repaired or
    rebuilt before it in this Build was smoothed by that run. Local; changed base bytes refit what is fitted on it."""
    from app.core import base_body, model3d
    bsig = base_body.base_signature(character_name)
    if not _tip_smoothing_due(character_name, bsig):
        return ""
    result = model3d.rebuild_extension_rig(character_name, bsig, force=True)
    if not result.get("ok"):
        return str(result.get("error") or (result.get("extension_rig") or {}).get("reason")
                   or "Tip smoothing failed")
    return ""


#: The Build's label of the collision channel step (``collision.channels_due``; module docstring step 9).
COLLISION_LABEL = "Collision capsules: apply the saved channel settings (local)"


def _collision_due(character_name: str) -> bool:
    """Whether a stored model of the character carries channels the saved settings no longer match
    (``collision.channels_due``); False when it cannot be read (a plan never fails on it)."""
    from app.core import collision
    try:
        return collision.channels_due(character_name)
    except Exception:  # noqa: BLE001 — a plan never fails on it
        logger.debug("Build %s: collision channels state not read", character_name, exc_info=True)
        return False


def _run_collision(character_name: str, step: Step, explicit: bool = False) -> str:
    """Apply the saved channel settings to every stored model of the character
    (``collision.recompute_character(apply_channels=True)``) — CPU, no hub job. "" or the models that failed."""
    from app.core import collision
    if not _collision_due(character_name):
        return ""
    result = collision.recompute_character(character_name, apply_channels=True)
    failed = [f"{signature}: {entry.get('error') or 'failed'}" for signature, entry in (result.get("models") or {}).items()
              if not entry.get("ok")]
    return "Collision capsules not recomputed — " + "; ".join(failed) if failed else ""


def _outfit_model(character_name: str, signature: str) -> str:
    """The outfit model of the figure delivered now, without the shape
    preparation (the Build's own steps make shapes). Not forced: a model of
    exactly this figure is kept, and the stored texture body is reused
    (``base_body.stored_texture_body``) — an automatic Build runs on every
    trigger, it must not copy again what is stored (Task 8)."""
    from app.core import model3d
    result = model3d.generate_for_current_outfit(character_name, signature=signature, prepare=False)
    return "" if result.get("ok") else str(result.get("error") or "Outfit model build failed")


#: ``_dressed``'s error: a dressed view stayed missing (Ruling C4).
DRESSED_VIEWS_MISSING = "Views missing: {views} — nothing is assembled without them"


def _view_identity(fig) -> Dict[str, Any]:
    """What the dressed views of a figure are made for (Ruling A18): its shape, texture, hair and which pieces
    are in the body / grafted."""
    out = {"shape": fig.shape, "texture": fig.texture, "hair": fig.hair, "in_body": list(fig.in_body),
           "own": list(fig.own)}
    if fig.free_text:   # Ruling A13b: only when set, so an item figure's identity is unchanged
        out["free_text"] = True
    return out


def _dressed(character_name: str, wanted) -> str:
    """The views of the figure delivered NOW for the worn outfit (missing ones only); "" when every
    ``dressed_views()`` view is current afterwards, else the error — the recorded refusal (a composite that
    failed, Ruling C4) or which views are missing. Nothing is built on top of a view that stayed missing.
    Ruling A18: the views are judged for the figure they were rendered for — when the delivered figure moved
    while they rendered (a garment fit accepted, the hair changed), ``StepSuperseded``, never "Views
    missing"."""
    from app.core import base_body
    _profile, _w, before, items = _now(character_name)
    try:
        base_body.generate_dressed_images(character_name, pieces=dict(wanted.pieces), items=items,
                                          signature=wanted.signature)
    except Exception as e:  # noqa: BLE001 — reported as the step's error below
        logger.warning("Build %s: dressed views of %s failed: %s", character_name, wanted.signature, e)
    _profile, wanted_now, delivered, _items = _now(character_name)
    if _view_identity(delivered) != _view_identity(before):
        raise StepSuperseded(SUPERSEDED.format(why=VIEWS_MOVED.format(
            fields=_moved_fields(_view_identity(before), _view_identity(delivered))), new=_figure_text(wanted_now)))
    missing = [v for v in base_body.dressed_views()
               if base_body.dressed_image(character_name, v, wanted.signature, delivered.bsig, fig=delivered) is None]
    if not missing:
        return ""
    reason = base_body.outfit_failure(character_name, wanted.signature)
    stale = base_body.stale_views(character_name, wanted.signature, missing)
    if stale:
        # Ruling A26 c: a stored view edited from a base view replaced since is stale, not missing.
        if reason == base_body.DRESSED_FRONT_STALE and "front" in stale:
            reason = ""
        gone = [v for v in missing if v not in stale]
        text = base_body.VIEWS_STALE.format(views=base_body._join_views(stale),
                                            verb="is" if len(stale) == 1 else "are")
        if gone:
            text += "; " + DRESSED_VIEWS_MISSING.format(views=", ".join(gone))
        return text + (f" ({reason})" if reason else "")
    return DRESSED_VIEWS_MISSING.format(views=", ".join(missing)) + (f" ({reason})" if reason else "")


def _run_shape(character_name: str, step: Step, explicit: bool = False) -> str:
    """The wanted meshed shape (``base_body.prepare_shape``). Ruling A18: the step pins that shape — a hair or
    outfit change that wants another one stops it before its next picture or hub stage (``model3d.shape_guard``)
    and ends the step superseded (``StepSuperseded``)."""
    from app.core import base_body, figure, model3d
    _profile, wanted, _delivered, items = _now(character_name)
    shape = wanted.shape
    if figure.is_plain(shape):
        return ""
    _retry_refused_views(character_name, step, explicit, shape)
    with model3d.shape_guard(character_name, shape, lambda: _now(character_name)[1].shape == shape):
        result = base_body.prepare_shape(character_name, wanted, items=items, signature=wanted.signature)
    if result is not None and not result.get("ok") and not result.get("superseded"):
        return str(result.get("error") or "Body shape build failed")
    _profile, wanted_now, _d, _items = _now(character_name)
    if wanted_now.shape != shape:
        raise StepSuperseded(SUPERSEDED.format(why=SHAPE_MOVED.format(shape=shape, now=wanted_now.shape),
                                               new=_figure_text(wanted_now)))
    if result is not None and result.get("superseded"):
        # The guard said no, but the shape is wanted again now: the follow-up builds it.
        raise StepSuperseded(SUPERSEDED.format(why=str(result.get("error") or "the body shape moved"),
                                               new=_figure_text(wanted_now)))
    return ""


def _chain(character_name: str, item_id: str, explicit: bool) -> str:
    """The item's chain through the character's garment FIFO; ``explicit`` (a
    manual Build) clears a cached failure first and retries it (ruling 7a)."""
    from app.core import garments
    with _lock:
        _own_chains.setdefault(character_name, set()).add(item_id)
    try:
        runs = garments.run_queued(character_name, [item_id], explicit=True) if explicit else \
            garments.run_queued(character_name, [item_id])
    finally:
        with _lock:
            _own_chains.get(character_name, set()).discard(item_id)
    result = runs.get(item_id) or {}
    if result.get("ok"):
        return ""
    if result.get("paused"):
        raise BuildPaused(str(result.get("error") or ""))
    error = str(result.get("error") or "chain failed")
    return f"{result['step']} — {error}" if result.get("step") else error


def _run_pieces(character_name: str, step: Step, explicit: bool = False) -> str:
    return _chain(character_name, step.item_id, explicit)


def _run_template(character_name: str, step: Step, explicit: bool = False) -> str:
    """Drape one template piece (``garment_template.build``; a manual Build first forgets its failed drape)."""
    from app.blender import outcome as oc, retry_budget
    from app.core import garment_template
    if explicit and step.failed:
        garment_template.clear_failure(character_name, step.item_id)
    # An automatic Build asks the retry budget first: a drape left due by a timeout / interruption comes back only
    # on its growing delays and is held until restart after the third in a row; a Build click always runs.
    key = f"drape:{character_name}:{step.item_id}"
    if not explicit and not retry_budget.may_try(key):
        from app.core import garment_transfer_build
        if garment_transfer_build.keep_transfer(character_name, step.item_id, DRAPE_HELD):
            return ""               # worn as carried over, nothing left to drape
        return DRAPE_HELD
    profile = _read_profile(character_name)
    state = garment_template.build(character_name, step.item_id, profile=profile)
    retry_budget.note(key, state.get("outcome") or {"ready": oc.OK, "failed": oc.REJECTED}.get(state["state"]))
    return "" if state["state"] == "ready" else StepError(str(state["reason"]), state.get("failure"))


def _run_cut_texture(character_name: str, step: Step, explicit: bool = False) -> str:
    """The piece's texture from cut (``garment_cut_texture.build_join``), run after the piece's drape — "" when the
    atlas is made, else the plain reason (a rejected answer names its
    gate)."""
    from app.core import garment_cut_texture as gct
    res = gct.build_join(character_name, step.item_id, explicit=explicit)
    return "" if res.get("ok") else str(res.get("reason") or "failed")


def _run_pendant(character_name: str, step: Step, explicit: bool = False) -> str:
    """A225: the pendant's ONE hub job (``accessory_pendant.run``); only ever planned as a manual step."""
    from app.core import accessory_pendant
    state = accessory_pendant.run(step.item_id)
    return "" if state["state"] == "ready" else str(state["reason"])


def _run_accessory(character_name: str, step: Step, explicit: bool = False) -> str:
    """Build one accessory on the CPU (``accessory_build.build``; 0 hub jobs)."""
    from app.core import accessory_build
    state = accessory_build.build(character_name, step.item_id, profile=_read_profile(character_name))
    return "" if state["state"] == "current" else str(state["reason"])


#: The template step's error when the retry budget held an automatic Build's drape back (``_run_template``).
DRAPE_HELD = ("The drape kept running out of time or being interrupted, so automatic builds skip it for now. "
              "Click Build to drape it now.")


def _run_hair(character_name: str, step: Step, explicit: bool = False) -> str:
    """The worn HairDeck hairstyle's chain (``step.item_id``, else the worn one now)."""
    from app.core import garment_hair
    item_id = step.item_id or garment_hair.worn_hair_id(character_name)
    if not item_id:
        return "No hairstyle is worn"
    return _chain(character_name, item_id, explicit)


def _run_views(character_name: str, step: Step, explicit: bool = False) -> str:
    """The outfit's views of the figure delivered now — copies of its body's views (A224)."""
    _profile, wanted, _delivered, _items = _now(character_name)
    return _dressed(character_name, wanted)


def _run_fits(character_name: str, step: Step, explicit: bool = False) -> str:
    """The CPU refits; a manual Build first re-fits the pieces whose fit on the wanted body shape was refused
    (Ruling A23 b, ``refit_refused``) — refused again: the step's error, the piece stays left off."""
    from app.core import garment_refit
    if explicit:
        still = refit_refused(character_name)
        if still:
            return REFIT_REFUSED.format(items="; ".join(f"{_item_name(i)}: {r}" for i, r in sorted(still.items())))
    done = garment_refit.tracked(character_name, lambda: garment_refit.refit_character(character_name))
    if done is None:
        logger.info("Build %s: refits skipped — a garment chain of the character runs", character_name)
    return ""


def _refused_fit_of(character_name: str, item_id: str, wanted, profile: Dict[str, Any]):
    """``(base fit, fsig)`` of a wanted own-mesh piece — the fit its fit on the wanted shape is derived from —
    or None without one."""
    from app.core import base_body, garment_store
    from app.core.outfit_options import CLOSED, OPEN
    base_sha = base_body.base_model_sha256(character_name, wanted.bsig)
    state = OPEN if item_id in wanted.open else CLOSED
    base_fit = garment_store.accepted_fit(character_name, item_id, base_model_sha=base_sha, profile=profile,
                                          state=state) if base_sha else None
    if base_fit is None:
        return None
    parsed = garment_store.parse_name(Path(base_fit[0]))
    return (base_fit, parsed[1]) if parsed else None


def refit_refused(character_name: str, item_ids: Optional[List[str]] = None) -> Dict[str, str]:
    """Ruling A23 b: fit the pieces whose fit on the wanted body shape is refused (``figure.Figure.fit_refused``
    of the figure delivered now; ``item_ids`` narrows them) once more — the cached refusal is dropped first, the
    fit runs on the CPU (``garments.body_fit``, which records a refusal again). Item -> reason of those refused
    again ({} when every one fits now)."""
    from app.core import garment_store, garments
    profile, wanted, delivered, _items = _now(character_name)
    still: Dict[str, str] = {}
    for item_id in sorted(delivered.fit_refused):
        if item_ids is not None and item_id not in item_ids:
            continue
        found = _refused_fit_of(character_name, item_id, wanted, profile)
        if found is None:
            continue
        base_fit, fsig = found
        garment_store.clear_failure_on_body(character_name, item_id, fsig, wanted.shape)
        result = garments.body_fit(character_name, item_id, body_id=wanted.shape,
                                   body_sha=garments.body_sha256(character_name, wanted.shape), base_fit=base_fit,
                                   profile=profile, build=True)
        if result.get("fit") is None:
            still[item_id] = str(result.get("error") or "not fitted on this body")
            logger.info("Build %s: the re-fit of %s on %s was refused again: %s", character_name, item_id,
                        wanted.shape, still[item_id])
        else:
            logger.info("Build %s: the re-fit of %s on %s was accepted", character_name, item_id, wanted.shape)
    from app.core import figure
    figure.invalidate()
    return still


#: The run reason of a "Re-fit" (``refit``): the worker runs ``_run_refit`` for it, never a Build.
REFIT_REASON = "refit"
#: The steps a "Re-fit" runs (Ruling FR-I2): the CPU refit of the piece and the CPU assembly — never a hub step.
REFIT_STEPS = frozenset({"fits", "assemble"})
#: ``refit``'s refusal while a Build of the character runs (it would re-fit and assemble itself).
REFIT_BUILD_RUNNING = "A Build runs for this character now — Re-fit after it"
#: A Re-fit whose fit was accepted while hub steps are due (Ruling FR-I2): they stay due for Build, nothing is
#: assembled (the figure built before stays served).
REFIT_DUE = "Fit accepted — not assembled: {steps} still due — Build to finish"
#: A Re-fit whose fit was accepted while views of the figure are missing: their render is hub work (FR-I2).
REFIT_VIEWS_DUE = "views of the figure"


@needs_active
def refit(character_name: str, item_id: str) -> Dict[str, Any]:
    """The Figure tab's "Re-fit" of a piece whose fit on the body shape was refused (Rulings A23 b, FR-I2):
    a run of its own in the character's Build worker (``_run_refit``) that, under the ``build_lock`` (FR-minors),
    drops the cached refusal, fits the piece on the CPU and — accepted, and no hub step due — assembles the
    figure on the CPU. It never starts a hub step: what is due stays due for Build. ``{"status": "started"}``;
    ``"building"`` while a Build of the character runs (``REFIT_BUILD_RUNNING``), ``"base_busy"`` while a base
    step is in flight (Ruling A26 a), ``"off"`` / ``"failed"`` as ``start``; ValueError when the piece's fit is
    not refused."""
    busy = base_step_in_flight(character_name)
    if busy:
        # Ruling A26 a: a click — refused naming the base step (nothing cleared).
        return {"status": "base_busy", "reason": BASE_STEP_RUNNING.format(step=busy)}
    try:
        profile = _read_profile(character_name)
    except Exception as e:  # noqa: BLE001 — recorded like a Build's start
        return _record_unread(character_name, REFIT_REASON, e)
    if not on_pipeline(character_name, profile=profile):
        return {"status": "off", "reason": OFF_PIPELINE}
    from app.core import figure
    _wanted, delivered = figure._delivered(character_name, profile=profile)
    if item_id not in delivered.fit_refused:
        raise ValueError(f"{_item_name(item_id)}: its fit on the body shape is not refused")
    with _lock:
        if character_name in _active:
            return {"status": "building", "reason": REFIT_BUILD_RUNNING}
        _queues[character_name] = deque([(REFIT_REASON, True)])
        _refit_items[character_name] = item_id
        _active.add(character_name)
        _current[character_name] = {"reason": REFIT_REASON, "step": None, "steps": []}
    threading.Thread(target=_worker, args=(character_name,), daemon=True,
                     name=f"figure-refit-{character_name}").start()
    logger.info("Re-fit %s of %s started", item_id, character_name)
    return {"status": "started"}


def _refit_due(character_name: str, steps: List[Step], delivered, signature: str) -> List[str]:
    """What keeps a Re-fit from assembling (Ruling FR-I2): the labels of the runnable automatic steps that are
    not ``REFIT_STEPS`` (hub work, they stay due for Build) and the figure's views when one is missing (the
    assembly would render it — ``base_body.ensure_figure_views``)."""
    from app.core import base_body
    due = [s.label for s in steps if s.name not in REFIT_STEPS]
    if any(s.name == "assemble" for s in steps) and not due and (
            _views_missing(character_name, delivered, signature)
            or not all(base_body.dressed_image(character_name, v, signature, delivered.bsig)
                       for v in base_body.dressed_views())):
        due.append(REFIT_VIEWS_DUE)
    return due


def _run_refit(character_name: str, item_id: str) -> None:
    """The Re-fit run (``refit``; the worker holds the ``build_lock``): the piece's re-fit
    (``refit_refused`` — the cached refusal is dropped HERE, under the lock), then the automatic plan's ``fits``
    and ``assemble`` steps only, both CPU, and only when no other step is due; else nothing is assembled and
    ``state()['failed']['assemble']`` says what Build still has to do (``REFIT_DUE``)."""
    from app.core import figure
    from app.core.timeutils import utc_now_iso
    if _character_gone(character_name, quiet=True):
        logger.info("Re-fit %s of %s: character deleted — skipped", item_id, character_name)
        return
    label = f"Re-fit · {character_name} ({_item_name(item_id)})"
    queue, task_id = _tracked(character_name, label)
    failed: Dict[str, Dict[str, Any]] = {}
    skipped: List[str] = []
    try:
        try:
            still = refit_refused(character_name, [item_id])
        except Exception as e:  # noqa: BLE001 — the run reports, never raises
            logger.exception("Re-fit %s of %s failed", item_id, character_name)
            still = {item_id: str(e) or type(e).__name__}
        if still:
            failed["fits"] = {"error": REFIT_REFUSED.format(
                items="; ".join(f"{_item_name(i)}: {r}" for i, r in sorted(still.items()))), "item_id": item_id}
            skipped.append("assemble")
            return
        profile = _read_profile(character_name)
        wanted, delivered = figure._delivered(character_name, profile=profile)
        steps = _runnable([s for s in plan(character_name, profile=profile, explicit=False,
                                           resolved=(wanted, delivered)) if not s.manual], False)
        due = _refit_due(character_name, steps, delivered, wanted.signature)
        if due:
            failed["assemble"] = {"error": REFIT_DUE.format(steps="; ".join(due)), "item_id": item_id}
            skipped.extend(s.name for s in steps if s.name in REFIT_STEPS and s.name != "assemble")
            logger.info("Re-fit %s of %s: fit accepted, not assembled — due for Build: %s", item_id,
                        character_name, "; ".join(due))
            return
        for step in steps:
            with _lock:
                if character_name in _current:
                    _current[character_name]["step"] = {**step.as_dict(), "index": 1, "count": len(steps)}
            error = _run_step(character_name, step, False)
            if error:
                failed[step.name] = {"error": error, "item_id": step.item_id}
                break
    except Exception as e:  # noqa: BLE001 — a worker reports, never raises
        logger.exception("Re-fit %s of %s failed", item_id, character_name)
        failed.setdefault("fits", {"error": str(e) or type(e).__name__, "item_id": item_id})
    finally:
        with _lock:
            _last[character_name] = {"failed": failed, "skipped": skipped, "reason": REFIT_REASON,
                                     "finished_at": utc_now_iso(), "superseded": None}
        if queue is not None and task_id:
            try:
                queue.track_finish(task_id, error="; ".join(f"{k}: {v['error']}" for k, v in failed.items()))
            except Exception:  # noqa: BLE001
                logger.debug("Re-fit track %s not finished", task_id, exc_info=True)


def _run_assemble(character_name: str, step: Step, explicit: bool = False) -> str:
    """The outfit model of the figure delivered now (Ruling A119: the newest body, the ready pieces on it, the
    rest left off), then the garment assembly — CPU only."""
    from app.core import base_body, garment_assembly
    from app.core import model3d
    _profile, wanted, _delivered, _items = _now(character_name)
    # A166: an outfit that hides the exposed-only extension groups stands on the covered variant; a variant that
    # failed or went missing is built again here, before the outfit model is made.
    model3d.ensure_covered_variant(character_name)
    views = base_body.ensure_figure_views(character_name, wanted.signature)
    if views is not None and not views.get("ok"):
        return str(views.get("error") or "views failed")
    error = _outfit_model(character_name, wanted.signature)
    if not error:
        base_body.clear_assemble_refusal(character_name, wanted.signature)
        # A181: the garment assembly is what puts the pieces on — a manual Build retries a failed one, and the
        # step waits for it so a failure is the step's error, never a silently bare figure.
        garment_assembly.schedule(character_name, wanted.signature, retry=explicit)
        if not garment_assembly.wait_for(character_name, wanted.signature, timeout=ASSEMBLY_WAIT_S):
            return ASSEMBLY_SLOW
        failed = garment_assembly.failure(character_name, wanted.signature)
        if failed:
            return ASSEMBLY_FAILED.format(error=failed)
        # A model found cached (same shape and texture) records the figure it was built as: the pieces the assembly
        # put on since are written into its record, or every next plan would ask to assemble again.
        recorded = base_body.record_delivered_figure(character_name, wanted.signature, _now(character_name)[2])
        if recorded["intended_changed"]:
            garment_assembly.schedule(character_name, wanted.signature, retry=explicit)
            if not garment_assembly.wait_for(character_name, wanted.signature, timeout=ASSEMBLY_WAIT_S):
                return ASSEMBLY_SLOW
            failed = garment_assembly.failure(character_name, wanted.signature)
            if failed:
                return ASSEMBLY_FAILED.format(error=failed)
        # The outfit model this step made inherits its base's capsules: channels that only now differ from the saved
        # settings are applied in the same Build (the plan, made before, did not list the step — 2026-12-13, Kira and
        # Lirien stood on "Collision capsules: apply the saved channel settings" after every finished Build).
        if _collision_due(character_name):
            note = _run_collision(character_name, Step("collision", COLLISION_LABEL, 0))
            if note:
                logger.warning("Build %s: %s", character_name, note)
    elif base_body.outfit_refusal(character_name, wanted.signature) == error:
        # Ruling A61: the same inputs would be refused again — recorded for the figure delivered NOW, the one the
        # next plan judges; an automatic Build waits for a person or a change of the inputs.
        base_body.record_assemble_refusal(character_name, wanted.signature, _now(character_name)[2], error)
    return error


#: How long the assembly step waits for the garment assembly it scheduled (A181; CPU, measured ~2 s on Kai).
ASSEMBLY_WAIT_S = 600.0
#: The assembly step's error when the garment assembly failed (A181): the figure stays bare until it is fixed.
ASSEMBLY_FAILED = "Pieces not put on — the garment assembly failed: {error}"
#: ... and when it did not finish in time.
ASSEMBLY_SLOW = "Pieces not put on yet — the garment assembly is still running"


_RUNNERS: Dict[str, Callable[[str, Step, bool], str]] = {
    "plain_body": _run_plain_body, "base_repair": _run_base_repair, "tip_smoothing": _run_tip_smoothing,
    "shape": _run_shape, "pieces": _run_pieces, "template": _run_template, "cut_texture": _run_cut_texture,
    "pendant": _run_pendant, "accessory": _run_accessory,
    "hair": _run_hair, "views": _run_views, "fits": _run_fits, "assemble": _run_assemble,
    "collision": _run_collision}


# --- The Figure tab's payload ----------------------------------------------------------

#: The note of a worn piece the served figure does not carry (Ruling A75).
NOT_ON_FIGURE = "Not on the figure shown now"


def _not_on_figure(served_state: Optional[Dict[str, Any]], changes: List[Dict[str, Any]],
                   worn: List[Dict[str, Any]]) -> None:
    """The rows of a piece the served figure lacks (``_served_state`` ``missing``, not only pending) without a
    reason of their own say so (``NOT_ON_FIGURE``, Ruling A75)."""
    gone = {m["item_id"] for m in (served_state or {}).get("missing") or [] if not m.get("pending")}
    if not gone:
        return
    for change in changes:
        if change.get("key") in gone and not change.get("note"):
            change["note"] = NOT_ON_FIGURE
    for row in worn:
        if row.get("item_id") in gone and not row.get("note"):
            row["note"] = NOT_ON_FIGURE


#: The hair row's note while the plain body of this head is not built yet.
HAIR_WAITS_BASE = "Shown once the plain body with this hair is built"


def _hair_row(character_name: str, profile: Dict[str, Any], wanted, delivered,
              failed: Dict[str, Dict[str, Any]], running: bool) -> Dict[str, Any]:
    """The Figure tab's hair row: ``{name, item_id, mode, state, note,
    rebuild}`` of the worn hairstyle (plan Task 13: ``name`` / ``item_id``
    the hairstyle, ``""`` when none is worn; ``mode`` its mode) —
    ``rebuild`` True when the plain body of this head is not built yet (the
    row's ``jobs`` are then the ``plain_body`` step's)."""
    from app.core import figure, garment_hair, model_refs
    item = garment_hair.worn_hairstyle(character_name, profile) or {}
    head = {"name": str(item.get("name") or ""), "item_id": str(item.get("id") or ""),
            "mode": garment_hair.hair_mode(character_name, profile=profile)}
    rebuild = (model_refs.find_ref_image(character_name, "tpose", wanted.bsig) is None
               and (wanted.hair == figure.HAIR_BODY
                    or wanted.hair != delivered.hair or wanted.hair_style != delivered.hair_style))
    if (failed.get("hair") or {}).get("error"):
        return {**head, "state": "failed", "note": str(failed["hair"]["error"]), "rebuild": rebuild}
    if wanted.hair == delivered.hair and wanted.hair_style == delivered.hair_style and not rebuild:
        return {**head, "state": "ready", "note": "", "rebuild": False}
    state = "building" if running else "pending"
    if rebuild:
        return {**head, "state": state, "note": HAIR_WAITS_BASE, "rebuild": True}
    shown = "in the body" if delivered.hair == figure.HAIR_BODY else "bald"
    method = garment_hair.MODE_NAMES.get(head["mode"], "HairDeck")
    return {**head, "state": state, "note": f"Shown {shown} until its {method} mesh is built",
            "rebuild": False}


def _other_state_jobs(character_name: str, item_id: str, worn_state: str,
                      profile: Dict[str, Any]) -> Optional[int]:
    """The hub jobs of building the OTHER open / closed state's own mesh of a worn piece (the piece details'
    single action, ``garments.run_estimate(state=…)``); None when unknown."""
    from app.core import garments
    from app.core.outfit_options import CLOSED, OPEN
    try:
        estimate = garments.run_estimate(character_name, item_id, profile=profile,
                                         state=CLOSED if worn_state == OPEN else OPEN)
    except Exception:  # noqa: BLE001 — an estimate, never a failure of the payload
        logger.debug("Other-state estimate of %s/%s failed", character_name, item_id, exc_info=True)
        return None
    jobs = estimate.get("hub_jobs")
    return int(jobs) if jobs is not None else None


#: The step the Figure tab's "Regenerate mesh" of a refused piece forces (with its chain, Ruling A23 b).
REGENERATE_STEP = "mesh"


def _regenerate_jobs(character_name: str, item_id: str, profile: Dict[str, Any]) -> Optional[int]:
    """The hub jobs of "Regenerate mesh" (``garments.run_estimate(from_step=REGENERATE_STEP)``: the mesh made
    anew and everything after it — Ruling FR-minors, the button states it); None when unknown."""
    from app.core import garments
    try:
        jobs = garments.run_estimate(character_name, item_id, profile=profile,
                                     from_step=REGENERATE_STEP).get("hub_jobs")
    except Exception:  # noqa: BLE001 — an estimate, never a failure of the payload
        logger.debug("Regenerate estimate of %s/%s failed", character_name, item_id, exc_info=True)
        return None
    return int(jobs) if jobs is not None else None


def _worn_rows(character_name: str, wanted, delivered, failed: Dict[str, Dict[str, Any]],
               running: bool, profile: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """The Figure tab's worn rows. Open / closed (plan Task 11b): ``piece_state`` — ``"open"`` / ``"closed"`` for
    a closable piece, None otherwise (not the row's ``state``, which is its readiness) — and, for an own-mesh
    closable piece, ``other_state_jobs``: what building the other state's mesh costs (None: unknown or not
    applicable). ``left_out`` (Ruling A119): why a piece that is not ready is left off the figure shown. A piece whose fit on the body shape was
    refused (Ruling A31 wording): ``fit_refused`` the reason in plain words, ``fit_refused_detail`` the measured
    reasons (the tooltip), ``refused_on`` what is in that body shape ("" unknown), ``piece_broken`` whether the
    reason points at the piece itself — only then ``regenerate_jobs`` is what its "Regenerate mesh" spends
    (``_regenerate_jobs``), else None. ``accepted_by_user`` (Ruling A31, A69 — ``_accepted_by_user``): ``{step,
    on, reason, …}`` when the fit the figure uses (``on``: "Plain body" / "Body shape (…)"), its mesh or one of its
    images was refused by its checks and accepted by the user, else None."""
    from app.core import figure, fit_attempts, garment_set
    from app.core.outfit_options import CLOSED, OPEN
    from app.models import inventory
    profile = _profile_of(character_name, profile)
    piece_failures: Dict[str, str] = {}
    entry = failed.get("pieces") or {}
    if entry:
        piece_failures = dict(entry.get("items") or {entry.get("item_id"): entry.get("error")})
    rows: List[Dict[str, Any]] = []
    seen = set()
    names = (fit_attempts.shape_names(character_name, profile=profile)
             if delivered.fit_refused or not figure.is_plain(delivered.shape) else {})
    for slot, item_id in sorted(wanted.pieces.items()):
        if item_id in seen:
            continue
        seen.add(item_id)
        item = inventory.get_item(item_id) or {}
        want, have = wanted.state_of(item_id), delivered.state_of(item_id)
        failure = str(piece_failures.get(item_id) or "")
        refused = str(delivered.fit_refused.get(item_id) or "")
        words = (fit_attempts.refusal_words(character_name, item_id, delivered.fit_refused_on, refused)
                 if refused else {"text": "", "detail": "", "piece": False})
        if failure:
            state = "failed"
        elif refused:
            state = "fit_refused"   # Ruling A23 b: "Fit refused — <reason>" with Re-fit / Regenerate mesh
        elif item_id in delivered.shown_closed:
            state = "building" if running else "pending"   # ruling F13 b: the closed mesh stands in
        elif item_id in wanted.left_out:
            # A224 review: a piece with no 3D form (``WornSets.unformed``) is left off BOTH figures — "Left out"
            # with its reason, never "Ready" although wanted and delivered agree
            state = "left_out"
        elif want == have and item_id not in delivered.due_drapes():
            state = "ready"
        elif running:
            state = "building"
        elif item_id in delivered.left_out:
            state = "left_out"
        else:
            state = "pending"
        mode = garment_set.mesh_mode_of(item) or ""
        closable = garment_set.closable_of(item)
        piece_state = (OPEN if item_id in wanted.open else CLOSED) if closable else None
        rows.append({"slot": slot, "item_id": item_id, "name": str(item.get("name") or item_id),
                     "mode": mode, "state": state,
                     "note": delivered.left_out.get(item_id) or delivered.notes.get(item_id) or "",
                     "left_out": delivered.left_out.get(item_id) or "",
                     "failure": failure, "fit_refused": words["text"], "fit_refused_detail": words["detail"],
                     "refused_on": names.get(delivered.fit_refused_on, "") if refused else "",
                     "piece_broken": bool(words["piece"]), "piece_state": piece_state,
                     "accepted_by_user": (_accepted_by_user(character_name, item_id, delivered.shape, profile, names)
                                          if mode in garment_set.OWN_MESH_MODES and not refused else None),
                     "other_state_jobs": (_other_state_jobs(character_name, item_id, piece_state, profile)
                                          if closable and mode in garment_set.OWN_MESH_MODES else None),
                     "regenerate_jobs": (_regenerate_jobs(character_name, item_id, profile)
                                         if state == "fit_refused" and words["piece"] else None),
                     "template": (_template_row(character_name, item_id, item, wanted, profile)
                                  if mode == garment_set.TEMPLATE else None),
                     "accessory": (_accessory_row(character_name, item_id, item, profile)
                                   if mode == garment_set.ACCESSORY else None),
                     # A216 review M2: the accessory kind this version can build for the piece (the "Switch to
                     # Accessory" offer of a too-thin piece stores it), None when there is none
                     "accessory_kind": _buildable_suggestion(item)})
    return rows


def _buildable_suggestion(item: Dict[str, Any]) -> Optional[str]:
    """``accessory_spec.suggest_kind`` when that kind is built in this version, else None."""
    from app.core import accessory_spec
    kind = accessory_spec.suggest_kind(item)
    return kind if kind in accessory_spec.BUILT_KINDS else None


def _accessory_row(character_name: str, item_id: str, item: Dict[str, Any],
                   profile: Dict[str, Any]) -> Dict[str, Any]:
    """An accessory row's ``accessory`` (Ruling A118): ``{state, reason, kind, suggested, built_at, metrics,
    cost}`` — the build's state in words, the kind stored (None: none chosen) and the one ``suggest_kind``
    proposes."""
    from app.core import accessory_build, accessory_spec
    state = accessory_build.accessory_state(character_name, item_id, profile=profile, item=item)
    spec = accessory_spec.of_item(item)
    record = state.get("record") or {}
    return {"state": state["state"], "reason": state["reason"], "kind": spec["kind"] if spec else None,
            "suggested": accessory_spec.suggest_kind(item), "built_at": record.get("built_at") or "",
            "metrics": record.get("metrics") or None, "cost": {"hub_jobs": 0},
            "pendant": accessory_build.pendant_row(state, spec, record),
            "parts": accessory_build.part_rows(state, spec, record)}


def _real_drape_jobs(character_name: str, item_id: str, item: Dict[str, Any], record: Dict[str, Any]) -> int:
    """The image jobs "Drape on this body" leads to: a transferred piece textured from the cut gets a pattern of its
    own, so its atlas is made anew (``garment_cut_texture._estimate_jobs``); 0 for every other piece."""
    from app.core import garment_cut_texture, garment_template
    if not record.get("transfer") or (garment_template.params_of(item) or {}).get("texture") != "cut":
        return 0
    return int(garment_cut_texture._estimate_jobs(character_name, item_id))


def _template_row(character_name: str, item_id: str, item: Dict[str, Any], wanted,
                  profile: Dict[str, Any]) -> Dict[str, Any]:
    """A template row's ``template`` (Ruling A138): ``{params (None: none stored), source ("llm" / "user"),
    updated_at, built (the kinds draped today), state ("ready" / "missing" / "failed" / "blocked"), reason,
    built_at, transferred_from (the character whose drape was carried over, "" for an own drape), real_drape_failed
    (why the real drape asked for in its place failed, "" otherwise), real_drape_jobs (the image jobs a real drape
    brings with it: the cut texture of its own pattern), metrics {wall_s,
    cpu_s, stretch_max, coverage, texture, pose_shapes (Rulings A141 / A142: the poses with a corrective shape, side suffixes folded), layered_over (Ruling A142: how many lower drapes it was draped over),
    texture_warning (``garment_template.texture_warning``), cut (plan 2026-11-20-template-cut-uv-texture: the "texture
    from cut" state ``{state, reason, iou, de_after, px_per_cm, csig}`` of a ready drape, ``garment_template.cut_info``;
    ``texture`` is then the EFFECTIVE source: "cut" while the cut atlas is in use, else the projection's source)},
    cost {llm_calls, hub_jobs, cpu_s}, cut_build}`` — ``cut_build`` (user test 2026-11-21) the Build's texture-from-cut
    step of the piece: ``{state ("done" / "due" / "compose" / "failed" / "running"), reason, jobs, estimate, step}``
    (``garment_cut_texture.build_state``; ``step`` where a running flow is), None when the piece does not want it;
    its ``jobs`` while due or failed are ``cost.cut_jobs`` (the drape itself stays 0 hub jobs)."""
    from app.core import base_body, garment_template
    stored = garment_template.template_of(item)
    base = base_body.current_base(character_name, profile=profile)
    drape = garment_template.drape_state(character_name, item_id, base_sha=base[1] if base else "",
                                         lower=garment_template.lower_layers(wanted.own, item_id), item=item)
    record = drape["record"] or {}
    metrics = record.get("metrics") or {}
    cut = garment_template.cut_info(character_name, item_id, record, item=item) if drape["state"] == "ready" else None
    cut_metrics = (cut or {}).get("metrics") or {}
    out = {"params": garment_template.params_of(item), "source": stored.get("source") or "",
           "updated_at": stored.get("updated_at") or "", "built": list(garment_template.BUILT_KINDS),
           "state": drape["state"], "reason": drape["reason"], "built_at": record.get("created_at") or "",
           # garment transfer, stage 2: whose drape was carried over ("" = this body's own drape)
           "transferred_from": str((record.get("transfer") or {}).get("from_character") or ""),
           "real_drape_failed": str(((record.get("transfer") or {}).get("real_drape_failed") or {}).get("error") or ""),
           "real_drape_jobs": _real_drape_jobs(character_name, item_id, item, record),
           "metrics": {"wall_s": garment_template.work_wall_s(metrics),
                       # over the time budget: reported as "slow", never a refusal (2026-11-18)
                       "slow": any(r.get("check") == "build_wall_s" and not r.get("ok")
                                   for r in record.get("rows") or []),
                       "cpu_s": (metrics.get("drape") or {}).get("cpu_s"),
                       "stretch_max": (metrics.get("drape") or {}).get("stretch_max"),
                       "coverage": (metrics.get("bake") or {}).get("coverage"),
                       "texture": "cut" if (cut or {}).get("texture") == "cut"
                       else (record.get("texture") or {}).get("source") or "",
                       "cut": {"state": cut["cut_state"], "reason": cut["reason"], "iou": cut_metrics.get("iou"),
                               "de_after": cut_metrics.get("de_after"), "px_per_cm": cut.get("px_per_cm"),
                               "csig": cut.get("csig")} if cut else None,
                       "pose_shapes": garment_template.shape_targets(record.get("pose_shapes")),
                       "layered_over": len(record.get("colliders") or []),
                       # bug round 2026-11-20: a poor texture is said in the row (never a refusal)
                       "texture_warning": garment_template.texture_warning(metrics.get("bake"), cut,
                                                                           record.get("texture")),
                       # owner 2026-12-12: accepted over the stretch limit in one spot (``stretch_soft``)
                       "stretch_warning": garment_template.stretch_warning(record)}
           if metrics else None,
           "cost": {"llm_calls": 1, "hub_jobs": 0, "cpu_s": garment_template.CPU_ESTIMATE_S}}
    out["cut_build"] = _cut_build_row(character_name, item_id, item)
    if out["cut_build"] and out["cut_build"]["state"] in ("due", "failed"):
        out["cost"]["cut_jobs"] = int(out["cut_build"]["jobs"] or 0)
    return out


def _cut_build_row(character_name: str, item_id: str, item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """``_template_row``'s ``cut_build`` (its docstring). Never raises."""
    from app.core import garment_cut_texture as gct
    st = gct.build_state(character_name, item_id, item=item)
    if st["state"] == gct.BUILD_OFF:
        return None
    running = gct.build_running(character_name, item_id) or gct.status(character_name, item_id)["running"]
    return {**st, "state": "running" if running else st["state"],
            "step": gct.progress_step(character_name, item_id) if running else ""}


def _accepted_by_user(character_name: str, item_id: str, shape: str, profile: Dict[str, Any],
                      names: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """A worn row's ``accepted_by_user``: ``{step, on, reason, detail, at, view}`` when a result the figure uses for
    the piece was refused by its checks and accepted by the user — its fit (Ruling A31, ``step`` "fit", ``on`` the
    body), else its mesh or an image of its chain (Ruling A69, ``garments.user_taken``: ``step`` "mesh" / the image
    step, ``view`` the image's view, ``on`` ""); None otherwise."""
    from app.core import fit_attempts, garments
    fit = fit_attempts.accepted_by_user(character_name, item_id, shape, profile=profile, names=names)
    if fit is not None:
        return {**fit, "step": "fit", "view": ""}
    taken = garments.user_taken(character_name, item_id, profile=profile)
    if taken is None:
        return None
    return {"step": taken["step"], "view": taken["view"], "on": "", "reason": "; ".join(taken["reasons"]),
            "detail": "\n".join(taken["reasons"]), "at": taken["at"]}


def _is_dismissable(name: str, build_failed: Dict[str, Any], steps: List[Step]) -> bool:
    """Whether ``dismiss_failure`` clears ``name``: ``assemble``, ``plain_body`` and ``shape`` clear their stored failure
    memo too; every other step is dismissable only when it lives in ``_last["failed"]`` with at least one piece that
    is not re-derived from a stored record (``Step.failed``)."""
    if name in ("assemble", "plain_body", "shape"):
        return True
    entry = build_failed.get(name)
    if entry is None:
        return False
    # Per piece: the row stays dismissable while at least one of the last run's failed pieces is NOT re-derived
    # from a stored record — dismissing drops the last run's entry, the recorded pieces stay listed on their own.
    cached = {s.item_id for s in steps if s.name == name and s.failed}
    if not cached:
        return True
    last_items = set((entry.get("items") or {}).keys()) or {entry.get("item_id")}
    return bool(last_items - cached)


def _build_with_dismissable(build: Dict[str, Any], steps: List[Step]) -> Dict[str, Any]:
    """A copy of ``build`` whose ``failed`` entries carry ``dismissable`` for the status payload (``state()`` /
    ``_last`` keep their unannotated shape)."""
    raw = build.get("failed") or {}
    return {
        **build,
        "failed": {name: {**entry, "dismissable": _is_dismissable(name, raw, steps)} for name, entry in raw.items()},
    }


def _merge_fresh_build(info: Dict[str, Any], fresh: Dict[str, Any]) -> Dict[str, Any]:
    """Attach ``fresh`` (live ``step`` progress) to a memoised ``info`` while keeping the ``dismissable`` flags
    computed against ``info``'s ``steps`` on ``failed``."""
    annotated = (info.get("build") or {}).get("failed") or {}
    raw = fresh.get("failed") or {}
    return {
        **fresh,
        "failed": {
            name: {**entry, "dismissable": bool((annotated.get(name) or {}).get("dismissable", True))}
            for name, entry in raw.items()
        },
    }


def _with_cached_failures(failed: Dict[str, Dict[str, Any]], steps: List[Step]) -> Dict[str, Dict[str, Any]]:
    """The last run's ``failed`` plus the planned chains that failed for their
    current fsig (``Step.failed``), in the same shape — a cached failure shows
    as "failed — Retry" before any Build ran. Each entry carries ``dismissable``:
    False when it is re-derived from ``Step.failed`` (other than ``assemble`` /
    ``plain_body`` / ``shape``, whose stored memo ``dismiss_failure`` clears)."""
    out = {name: {**entry, **({"items": dict(entry["items"])} if entry.get("items") else {})}
           for name, entry in failed.items()}
    for step in steps:
        if not step.failed:
            continue
        entry = out.get(step.name)
        if entry is None:
            out[step.name] = {"error": step.failed, "item_id": step.item_id,
                              **({"failure": step.failure} if step.failure else {})}
        elif step.item_id != entry.get("item_id"):
            entry.setdefault("items", {entry.get("item_id"): entry.get("error")}).setdefault(step.item_id,
                                                                                           step.failed)
            if step.failure:
                entry["failures"] = {step.item_id: step.failure, **(entry.get("failures") or {})}
    for name, entry in out.items():
        entry["dismissable"] = _is_dismissable(name, failed, steps)
    return out


def _served_url(character_name: str) -> Optional[str]:
    from urllib.parse import quote
    from app.core import model3d
    try:
        return model3d.versioned_model_urls(
            character_name, f"/characters/{quote(character_name, safe='')}/model3d/file").get("url")
    except Exception:  # noqa: BLE001 — the preview is optional
        logger.debug("Served model URL of %s unreadable", character_name, exc_info=True)
        return None


def _served_built_at(character_name: str) -> Optional[str]:
    """When the model ``_served_url`` serves was built (Ruling UI3 a: the 3D preview's caption) — the
    delivered bytes (the garment assembly when it is current), ``model_overview.built_at``; None without one."""
    from app.core import garment_assembly, model3d, model_overview
    try:
        full, _, _ = model3d.find_model3d_serving_tier(character_name, "")
        if full is None:
            return None
        return model_overview.built_at(garment_assembly.served(character_name, full, model3d.FULL_TIER))
    except Exception:  # noqa: BLE001 — the caption is optional
        logger.debug("Served model stamp of %s unreadable", character_name, exc_info=True)
        return None


# What the Figure tab's viewer says about the figure it shows (Ruling A75; the character-tab checklist point 8: a
# light and the reason in plain words). English, translated by the client (de.json keys).
SERVED_COMPLETE = "Shows the outfit worn now"
SERVED_WITHOUT = "Not the whole outfit"
SERVED_WITHOUT_REASON = "Shown without {pieces}: this is not the outfit worn now until the missing pieces are on it."
SERVED_ASSEMBLING = "Putting the pieces on"
SERVED_ASSEMBLING_REASON = "Shown without {pieces} for a moment: the CPU puts them on now (no hub job)."
#: Ruling A119: the outfit model of the figure delivered now is not built yet — the newest plain body is shown with
#: the ready own-mesh pieces put on.
SERVED_PLAIN = "Plain body"
SERVED_PLAIN_REASON = "The model of the outfit worn now is not built yet: the plain body is shown with the pieces that are ready."
#: Ruling A13b (plan E2): a temporary NPC's earlier dressed figure is shown until the outfit text worn now is built.
SERVED_PREVIOUS_DRESSED = "Earlier outfit"
SERVED_PREVIOUS_DRESSED_REASON = "The figure worn now is not built yet: the model of an earlier outfit is shown."
#: A missing piece's reason (``missing[].reason``); a refusal's measured text goes into ``missing[].detail``.
PIECE_REFUSED = "Its fit on this body was refused"
PIECE_NO_FIT = "It has no accepted fit on this body"
PIECE_REFUSED_PLAIN = "Its fit on the base body was refused"
#: A refused SHOE step (its mesh, cut-out or insole — A187 ``source_failure``): no fit was made, the piece itself was
#: refused; the remedy is the piece's own step in the Wardrobe, never a Re-fit.
PIECE_SOURCE_REFUSED = "The piece itself was refused before any fit — regenerate the refused step in the Wardrobe"
PIECE_PENDING = "Its fit on this body is made now"


def _plain_fit_refusal(character_name: str, item_id: str, profile: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """``(reason, detail)`` of the piece's recorded refusal on the plain body (``fit_attempts.fit_status``) — a piece
    without that fit has none on a body shape either —: a refused fit → ``PIECE_REFUSED_PLAIN``, a refused SHOE step
    (A187 ``source_failure``: no fit was made) → ``PIECE_SOURCE_REFUSED`` with the step named in the detail;
    ``("", "")`` without one."""
    from app.core import fit_attempts
    try:
        st = fit_attempts.fit_status(character_name, item_id, "", profile=profile)
    except Exception:  # noqa: BLE001 — the reason falls back to the general one
        logger.debug("Plain fit status of %s/%s unreadable", character_name, item_id, exc_info=True)
        return "", ""
    failure, source = st.get("failure"), st.get("source_failure")
    if isinstance(failure, dict) and failure.get("error"):
        return PIECE_REFUSED_PLAIN, str(failure["error"])
    if isinstance(source, dict) and source.get("error"):
        step = str(source.get("step") or "")
        return PIECE_SOURCE_REFUSED, (f"{step} — {source['error']}" if step else str(source["error"]))
    return "", ""


def _served_state(character_name: str, *, profile: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """What the figure the viewer shows (``_served_url``: ``model3d.find_model3d_serving`` and the file
    ``garment_assembly.served`` delivers for it) is, compared with the outfit worn now — so a figure that lacks a
    piece is never shown as if it were the outfit (Ruling A75):
    ``{light, state, reason, pieces, notes, missing: [{item_id, name, reason, detail, pending}]}`` — ``reason`` may hold
    ``{pieces}`` (the missing pieces' names, joined), filled in by the client after translating; ``notes`` further
    sentences —, None without a served model.

    - ``match`` "base" (Ruling A119: the outfit model of the figure delivered now is not built yet, the plain body
      is served with the ready own-mesh pieces put on, ``garment_assembly.bare_meta_of``) → yellow
      ``SERVED_PLAIN``; ``missing`` lists the own-mesh pieces the served bytes do not carry, as below;
    - an own-mesh piece the served model's texture leaves to its garment (``effective_mesh_items`` of its bare
      sidecar) that the served bytes do not carry (the assembled sidecar's ``garments``; none when the bare file is
      served) → ``missing``, each with its reason (``detail``: a refusal's measured text): a fit refused on the model's body (``garment_assembly._wanted``
      ``left_off``, read only — ``PIECE_REFUSED``), a fit refused on the plain body already (``PIECE_REFUSED_PLAIN``,
      ``_plain_fit_refusal``) or the piece itself refused before any fit (``PIECE_SOURCE_REFUSED``), a fit still to be made (``pending``, ``PIECE_PENDING``) or no accepted fit there
      (``PIECE_NO_FIT``). Any not
      pending → red ``SERVED_WITHOUT`` (the stored model stays served: the serving path re-assembles it without the
      piece); only pending → blue ``SERVED_ASSEMBLING``;
    - else green ``SERVED_COMPLETE``.
    Never raises (None on failure)."""
    from app.core import garment_assembly, model3d
    from app.models.inventory import get_item
    try:
        path, match = model3d.find_model3d_serving(character_name)
        if path is None:
            return None
        notes: List[str] = []
        bare_meta = garment_assembly.bare_meta_of(character_name, path.parent, path.stem)
        worn = (profile or {}).get("equipped_mesh_pieces")
        hair = {str(v) for v in worn.values() if v} if isinstance(worn, dict) else set()
        clothing = sorted(set(garment_assembly.effective_mesh_items(bare_meta)) - hair)
        missing: List[Dict[str, Any]] = []
        if clothing:
            served = garment_assembly.served(character_name, path, model3d.FULL_TIER)
            carried = (set(garment_assembly.read_sidecar(Path(served)).get("garments") or {})
                       if served is not None and Path(served) != Path(path) else set())
            left_off: Dict[str, str] = {}
            wanted = {g["item_id"]: g for g in garment_assembly._wanted(character_name, profile,
                                                                        bare_meta=bare_meta, left_off=left_off)}
            for item_id in clothing:
                if item_id in carried:
                    continue
                pending, detail = item_id in wanted, ""
                if item_id in left_off:
                    reason, detail = PIECE_REFUSED, left_off[item_id]
                elif pending:
                    reason = PIECE_PENDING
                else:
                    reason, detail = _plain_fit_refusal(character_name, item_id, profile)
                    reason = reason or PIECE_NO_FIT
                missing.append({"item_id": item_id, "name": str((get_item(item_id) or {}).get("name") or item_id),
                                "reason": reason, "detail": detail, "pending": pending})
        if match == "previous_dressed":
            # Ruling A13b (plan E2): a temporary NPC's earlier outfit stands in until its new one is built.
            return {"light": "yellow", "state": SERVED_PREVIOUS_DRESSED, "reason": SERVED_PREVIOUS_DRESSED_REASON,
                    "pieces": "", "notes": [], "missing": []}
        if match == "base":
            return {"light": "yellow", "state": SERVED_PLAIN, "reason": SERVED_PLAIN_REASON,
                    "pieces": ", ".join(m["name"] for m in missing), "notes": [], "missing": missing}
        pieces = ", ".join(m["name"] for m in missing)
        if missing and not all(m["pending"] for m in missing):
            return {"light": "red", "state": SERVED_WITHOUT, "reason": SERVED_WITHOUT_REASON, "pieces": pieces,
                    "notes": notes, "missing": missing}
        if missing:
            return {"light": "blue", "state": SERVED_ASSEMBLING, "reason": SERVED_ASSEMBLING_REASON,
                    "pieces": pieces, "notes": notes, "missing": missing}
        return {"light": "green", "state": SERVED_COMPLETE, "reason": "", "pieces": "", "notes": [], "missing": []}
    except Exception:  # noqa: BLE001 — a caption of the viewer, never a failure of the poll
        logger.exception("Served figure state of %s unreadable", character_name)
        return None


def _served_foot_pose(character_name: str) -> Optional[Dict[str, Any]]:
    """The ``foot_pose`` of the model ``_served_url`` serves (Ruling A52): the assembly sidecar's record when the
    assembly with a fitted shoe is served (``garment_assembly.served_foot_pose``), else None. The Figure tab hands
    it to its viewer, as ``GET …/model3d`` hands ``model.foot_pose`` to the 3D model tab: a served shoe is
    bound with its foot turned BACK by the fit's extension (``footwear_fit`` step 7), so a viewer that shows it
    without the record shows the shoe bent up at the front and its heel through the floor. The viewer applies it
    only to a model carrying exactly that shoe (``footPoseMatches``), so a stale pose beside a newer file is a
    no-op, never a wrong turn."""
    from app.core import garment_assembly, model3d
    try:
        full, _, _ = model3d.find_model3d_serving_tier(character_name, "")
        if full is None:
            return None
        return garment_assembly.served_foot_pose(character_name, full, model3d.FULL_TIER)
    except Exception:  # noqa: BLE001 — the pose is optional, the viewer then shows the bind pose
        logger.debug("Served foot pose of %s unreadable", character_name, exc_info=True)
        return None


def _item_jobs(steps: List[Step], name: str, item_id: str) -> Optional[int]:
    """The planned hub jobs of a piece's (``pieces``, by item) or the hair's
    chain step: 0 when nothing of it is planned, None when unknown."""
    for step in steps:
        if step.name == name and (not item_id or step.item_id == item_id):
            return step.jobs
    return 0


def _with_jobs(changes: List[Dict[str, Any]], steps: List[Step]) -> List[Dict[str, Any]]:
    """``changes`` (``figure.pending_changes``) each with the ``jobs`` of the
    plan step that builds it (fix round T12-F1, F13 b — the change row names
    its cost): a piece or its open / closed state = its ``pieces`` chain, the
    hair = its ``hair`` chain, the plain body = its step. None: unknown; 0:
    nothing of it planned."""
    from app.core import figure
    out = []
    for change in changes:
        key = str(change.get("key") or "")
        if key == figure.BODY_KEY:
            jobs = _item_jobs(steps, "plain_body", "")
        elif key == figure.HAIR_KEY:
            jobs = _item_jobs(steps, "hair", "")
        elif key == figure.FREE_TEXT_KEY:
            jobs = _item_jobs(steps, "shape", "")   # Ruling A13b: the outfit text is built as the body shape
        else:
            item_id = key[:-len(figure.STATE_KEY_SUFFIX)] if key.endswith(figure.STATE_KEY_SUFFIX) else key
            jobs = _item_jobs(steps, "pieces", item_id)
        out.append({**change, "jobs": jobs})
    return out


def _plain_jobs(character_name: str, bsig: str) -> Dict[str, Any]:
    """What the single actions on the plain body cost (the Figure tab's Body
    details write it under each button): ``view`` (a side or back view),
    ``front`` (the front's Regenerate: with the skin detail step while it
    applies to the front made now — ``base_skin.applies``, never for one made
    from the full-body reference, Ruling A92), ``front_full_body`` (the same
    for a front made from the full-body reference — what a new full-body
    reference makes due), ``model`` (its mesh
    run, ``model3d.mesh_hub_stages``), ``after_front`` (what the next
    Build then rebuilds after a new front: the three other views, which edit
    the front, and the model) and ``model_followup`` (Ruling UI3c: what a
    step that changes a base view IN PLACE — the skin step keeps the front's
    ``created_at``, so the other views stay current — or a single side view
    makes stale: the stored base model, rebuilt by the next Build — ``{jobs,
    stages}`` from the same ``base_rebuild_steps``; None while no base model
    is stored, nothing goes stale then). None when not computable."""
    from app.core import base_body, base_skin, model3d
    try:
        others = [v for v in base_body.BASE_VIEWS if v != "front"]
        model_steps = base_body.base_rebuild_steps(character_name, {"signature": bsig, "views": [], "model": True})
        stored = model3d.find_model3d(character_name, bsig) is not None
        return {"view": base_body.BASE_VIEW_JOBS,
                "front": base_body.BASE_VIEW_JOBS + (base_body.SKIN_STEP_JOBS
                                                     if base_skin.applies(character_name) else 0),
                "front_full_body": base_body.BASE_VIEW_JOBS + (
                    base_body.SKIN_STEP_JOBS if base_skin.applies(character_name, source=base_body.SOURCE_FULL_BODY)
                    else 0),
                "model": len(model3d.mesh_hub_stages(character_name, bsig)),
                "after_front": sum(jobs for _step, jobs in base_body.base_rebuild_steps(
                    character_name, {"signature": bsig, "views": others, "model": True})),
                "model_followup": ({"jobs": sum(jobs for _step, jobs in model_steps),
                                    "stages": [step for step, _jobs in model_steps]} if stored else None)}
    except Exception:  # noqa: BLE001 — an estimate, never a failure
        logger.debug("Plain body job counts of %s not computable", character_name, exc_info=True)
        return {"view": None, "front": None, "front_full_body": None, "model": None, "after_front": None,
                "model_followup": None}


# --- The Base body tab's "Run all" (Task UI1, rule R1) ----------------------------------------------------------
#
# ONE button that brings the plain (base) body up to date and skips every step that is current — the same
# judgement the Build and the ``base_refresh`` improvement use, never a second one:
#
# 1. ``plain_body`` — ``base_body.base_refresh_plan(missing=True)`` has views or the model: exactly the Build's
#    ``plain_body`` step (``_run_plain_body`` through ``_run_step``: the stale / missing views, the skin step with
#    the front, then the model — whose run applies the face cleanup and the face retexture as switched on);
#    cost ``base_body.base_rebuild_cost``.
# 2. else ``face_cleanup`` — the stored base mesh is not cleaned at the current version while the switch is on
#    (``model3d.face_cleanup_state`` ``can_reapply``): ``model3d.trigger_face_cleanup``, which rebuilds what follows.
# 3. else ``face_retexture`` — "Improve face before rigging" is on and the stored base model has no face retexture
#    (none recorded, or the last one failed), or the face values saved since differ from the ones it ran with
#    (Task UI2: the record's ``settings`` fingerprint): ``model3d.trigger_face_retexture`` with the remembered
#    settings.
# 3b. else ``rig`` — the character's own rigger was changed since and the stored base model stands on another one
#    (``model3d.rigger_state`` ``due``): ``model3d.trigger_rerig``, routed, so the pick runs first.
# 4. else ``mesh_repair`` — the stored base model's mesh repair is older than its saved settings or the repair
#    version (``model3d.mesh_repair_state`` ``due``, Ruling A34): ``base_mesh_repair.start_repair`` — local, no hub
#    job; it rebuilds the extension rig on the repaired mesh, so it includes kinds 5 and 6.
# 5. else ``tip_smoothing`` — the stored base model carries a switched-on ``pair_tip`` group but no tip smoothing
#    record of the current version (``extension_tip.model_tip_smoothing_due``, Ruling A43): the extension rebuild
#    (``extension_tip.start_tip_rebuild``) — local, no hub job; it includes kind 6.
# 6. else ``extension_rig`` — a tip setting saved since (Task UI2) makes the stored base model's extension rig older
#    than its settings (``model3d.extension_settings_changed``): ``extension_tip.start_tip_rebuild`` — local, no hub
#    job.
# 7. else ``collision`` — a channel setting saved since (the Channels panel stores only) leaves a stored model's
#    collision channels not current (``collision.channels_due``): ``collision.recompute_character(apply_channels=
#    True)`` in a worker thread — local, no hub job. The kinds above refit the base model's set, which resolves its
#    channels; the outfit models it leaves due stay listed here on the next poll.
# 8. else nothing: "Everything is current".
#
# Each earlier kind includes the later ones (a new model, a cleanup and a face retexture all re-rig, and the rig
# builds the extension bones with the saved settings), so one kind per click is enough.
# The single steps (a view's / the model's Regenerate, "Run skin step", the face dialogs, a tip panel's Rebuild)
# stay the forced re-runs (rule R2); the settings (the face switches and values, the tip settings) are saved on
# their own (rule R3).

#: ``base_run_all`` kinds.
RUN_ALL_PLAIN, RUN_ALL_CLEANUP, RUN_ALL_FACE = "plain_body", "face_cleanup", "face_retexture"
#: Run all's first step while the plain body has no full-body reference (user 2026-12-08, replaces Ruling A87's "Run all
#: never generates it"): the reference from the profile image (one image job), then every view and the model — a new
#: reference makes the front outdated (``base_body.front_reference_state``). The Build still never generates it.
FULL_BODY_REF_STEP = "full-body reference"


def _full_body_reference_due(character_name: str, profile: Dict[str, Any]) -> bool:
    """Run all generates the full-body reference first: none is set (or its gallery picture is gone) and one can be
    made — a humanoid with a profile image (``full_body_reference.check_base``)."""
    from app.core import base_body, body_shape, full_body_reference
    if body_shape.uses_sliders(profile):
        return False   # made from no picture
    if full_body_reference.base_image(character_name, profile=profile) is not None:
        return False
    try:
        full_body_reference.check_base(character_name, profile=profile)
    except (ValueError, base_body.MissingInput):
        return False
    return True


def _run_full_body_reference(character_name: str) -> str:
    """Run all's reference step (blocking, in its worker): "" or the error — a failed reference stops Run all, the
    views are never made from the profile image instead."""
    from app.core import full_body_reference
    try:
        full_body_reference.generate_base(character_name)
        return ""
    except Exception as e:  # noqa: BLE001 — the run's outcome, shown in the tab
        logger.warning("Run all: full-body reference of %s failed: %s", character_name, e)
        return f"Full-body reference failed: {str(e) or type(e).__name__}"
RUN_ALL_RIG = "rig"
RUN_ALL_EXTENSION = "extension_rig"
RUN_ALL_REPAIR = "mesh_repair"
RUN_ALL_TIP = "tip_smoothing"
RUN_ALL_COLLISION = "collision"
#: The collision channels are applied locally (CPU); its label in the step list.
COLLISION_STEP = "collision"
#: The tip smoothing runs inside the extension rebuild (local); its label in the step list (Ruling A43).
TIP_STEP = "tip_smoothing"
#: The base mesh repair is local (CPU); its label in the step list.
REPAIR_STEP = "repair"
#: The extension rebuild is local (CPU); its label in the step list.
EXTENSION_STEP = "extension"
#: ``start_base_run_all``'s refusals.
RUN_ALL_BUILD_RUNNING = ("A Build runs for this character now — it refreshes the base body itself when that is "
                         "outdated; Run all again after it")
RUN_ALL_BUSY = "A base view render or a 3D run of this character is going — Run all again after it"
#: The face cleanup itself is local (CPU); its label in the step list.
CLEANUP_STEP = "cleanup"

_run_all_active: set = set()
_run_all_last: Dict[str, Dict[str, Any]] = {}


#: ``_face_retexture_pending``'s answers: nothing due, no (or a failed) face retexture, the saved face values
#: differ from the ones the stored face retexture ran with (Task UI2: rule R3 → R1).
FACE_CURRENT, FACE_MISSING, FACE_CHANGED = "", "missing", "changed"


def _face_retexture_pending(character_name: str, bsig: str) -> str:
    """Why the stored base model's face retexture is due: "Improve face before rigging" is on, the model is a
    humanoid one with its retained unrigged source, and its sidecar records no face retexture or a failed one
    (``FACE_MISSING``; ``reverted`` and ``skipped`` are decisions, not missing work), or an applied one whose
    ``settings`` fingerprint differs from the face values saved now (``FACE_CHANGED``,
    ``model3d.face_settings_fingerprint``). A record WITHOUT a fingerprint (made before Task UI2) counts as current —
    never every existing model due at once. ``FACE_CURRENT`` ("") otherwise."""
    from app.core import model3d
    if not model3d.get_model3d_options(character_name).get("face_before_rig"):
        return FACE_CURRENT
    if model3d.required_rig(character_name) != "mixamo":
        return FACE_CURRENT
    path = model3d.find_model3d(character_name, bsig)
    if path is None or not (path.parent / "unrigged" / f"{bsig}.glb").is_file() or model3d.is_slider_body(path):
        return FACE_CURRENT
    record = model3d._read_sidecar(path).get("face_retexture")
    if not isinstance(record, dict) or record.get("status") == "failed":
        return FACE_MISSING
    stored = str(record.get("settings") or "")
    if record.get("status") == "applied" and stored:
        now = model3d.face_settings_fingerprint(character_name)
        if now and now != stored:
            return FACE_CHANGED
    return FACE_CURRENT


def _face_stages(character_name: str, bsig: str, follow_up: str) -> List[str]:
    """The hub stages of a face redo on the stored base mesh: a re-rig alone, or the face stages of a fresh
    mesh run (``model3d.mesh_hub_stages`` without ``mesh``: [upscale,] face, rig)."""
    from app.core import model3d
    if follow_up == "rerig":
        return ["rig"]
    stages = [stage for stage in model3d.mesh_hub_stages(character_name, bsig) if stage != "mesh"]
    # A163: a face view the run renders first counts as its own (image) job.
    from app.core.face_retexture import face_view_due
    return stages if "face" in stages else [*(["face view"] if face_view_due(character_name) else []), "face", "rig"]


def base_run_all(character_name: str, *, profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """What the Base body tab's "Run all" runs now (block comment above): ``{kind, steps: [{name, jobs}],
    hub_jobs, note, running, last}`` — ``kind`` "" when every step is current (``hub_jobs`` 0) or the plan
    could not be read (``hub_jobs`` None, ``note`` says why); ``optional`` True when the plan is the full-body
    reference's rebuild of a base that is otherwise current (offered, not due); ``steps`` in run order with their first-attempt
    hub jobs (``full-body reference`` first while none is set — FULL_BODY_REF_STEP, 1 image job; ``view front``, ``skin front``, ``mesh``, ``upscale``, ``face``, ``rig``, ``cleanup``, ``repair``,
    ``tip_smoothing``, ``extension`` and ``collision`` — the last five local; ``tip_smoothing`` only on a base with a
    switched-on ``pair_tip`` group); ``face_due`` why a face retexture is planned ("missing" / "changed",
    else ""); ``running`` while a Run all of the character goes, ``last`` its last outcome
    (``{error, finished_at}``, None before the first). Read-only."""
    from app.core import base_body, model3d
    with _lock:
        state_now = {"running": character_name in _run_all_active,
                     "last": dict(_run_all_last[character_name]) if character_name in _run_all_last else None}
    state_now["live"] = live_step(character_name)  # A194: the CPU line of whatever base run goes now
    out: Dict[str, Any] = {"kind": "", "steps": [], "hub_jobs": 0, "note": "", "face_due": "", **state_now}
    try:
        profile = _profile_of(character_name, profile)
        if not on_pipeline(character_name, profile=profile):
            return out
        refresh = base_body.base_refresh_plan(character_name, profile=profile, missing=True)
        offer: Dict[str, Any] = {}
        if _full_body_reference_due(character_name, profile):
            # The reference first, then every view (made from it) and the model. 2026-12-16 (Melanie and every
            # temporary NPC: "9 steps due" while the Build and Build all saw nothing to do): a base that is otherwise
            # current is only OFFERED this rebuild (``optional``, the tab stays "Up to date") — and only when no
            # other base step is due; an outdated base still makes the reference first.
            plan = {**refresh, "views": list(base_body.BASE_VIEWS), "model": True, "reason": "reference",
                    "rig": False, "face": False}
            cost = base_body.base_rebuild_cost(character_name, profile=profile, plan=plan)
            jobs = cost.get("hub_jobs")
            offer = {**out, "kind": RUN_ALL_PLAIN, "hub_jobs": None if jobs is None else jobs + 1,
                     "optional": not (refresh.get("views") or refresh.get("model")),
                     "note": "no full-body reference: full-body reference (1 image job), then " + str(cost.get("note") or ""),
                     "steps": [{"name": FULL_BODY_REF_STEP, "jobs": 1}]
                     + [{"name": step, "jobs": jobs} for step, jobs in cost.get("steps") or []]}
            if not offer["optional"]:
                return offer
        if refresh.get("views") or refresh.get("model"):
            cost = base_body.base_rebuild_cost(character_name, profile=profile, plan=refresh)
            return {**out, "kind": RUN_ALL_PLAIN, "hub_jobs": cost.get("hub_jobs"), "note": str(cost.get("note") or ""),
                    "steps": [{"name": step, "jobs": jobs} for step, jobs in cost.get("steps") or []]}
        bsig = str(refresh.get("signature") or "")
        cleanup = model3d.face_cleanup_state(character_name, bsig) if bsig else {}
        if cleanup.get("can_reapply"):
            stages = _face_stages(character_name, bsig, str(cleanup.get("follow_up") or "rerig"))
            return {**out, "kind": RUN_ALL_CLEANUP, "hub_jobs": len(stages),
                    "note": "face cleanup not on the stored mesh: cleanup (local) + " + " + ".join(stages),
                    "steps": [{"name": CLEANUP_STEP, "jobs": 0}] + [{"name": stage, "jobs": 1} for stage in stages]}
        face_due = _face_retexture_pending(character_name, bsig) if bsig else FACE_CURRENT
        if face_due:
            stages = _face_stages(character_name, bsig, "face_retexture")
            what = ("face values changed — not applied yet: " if face_due == FACE_CHANGED
                    else "the base model has no face retexture: ")
            return {**out, "kind": RUN_ALL_FACE, "hub_jobs": len(stages), "face_due": face_due,
                    "note": what + " + ".join(stages),
                    "steps": [{"name": stage, "jobs": 1} for stage in stages]}
        base_path = model3d.find_model3d(character_name, bsig) if bsig else None
        rigger = model3d.rigger_state(character_name, base_path)
        if rigger["due"]:
            return {**out, "kind": RUN_ALL_RIG, "hub_jobs": 1,
                    "note": f"rigger changed to {rigger['pick']}, the base model was rigged by {rigger['current']}: rig",
                    "steps": [{"name": "rig", "jobs": 1}]}
        # The extension rebuild of a base with a switched-on tip group smooths its tips again (Ruling A43).
        tip = [{"name": TIP_STEP, "jobs": 0}] if _has_tip_smoothing(character_name, bsig) else []
        if _mesh_repair_due(character_name, bsig):
            return {**out, "kind": RUN_ALL_REPAIR, "hub_jobs": 0,
                    "note": "base mesh not repaired with the saved settings: repair + extension rebuild (local)",
                    "steps": [{"name": REPAIR_STEP, "jobs": 0}, *tip, {"name": EXTENSION_STEP, "jobs": 0}]}
        if _tip_smoothing_due(character_name, bsig):
            return {**out, "kind": RUN_ALL_TIP, "hub_jobs": 0,
                    "note": "tip smoothing not applied to this model yet: extension rebuild (local)",
                    "steps": [*tip, {"name": EXTENSION_STEP, "jobs": 0}]}
        path = model3d.find_model3d(character_name, bsig) if bsig else None
        due_reason = model3d.extension_due_reason(character_name, path) if path is not None else ""
        if due_reason:
            return {**out, "kind": RUN_ALL_EXTENSION, "hub_jobs": 0,
                    "note": ("extension groups changed since the last build: extension rebuild (local)"
                             if due_reason == "groups" else "tip settings saved, not built yet: extension rebuild (local)"),
                    "steps": [*tip, {"name": EXTENSION_STEP, "jobs": 0}]}
        if _collision_due(character_name):
            return {**out, "kind": RUN_ALL_COLLISION, "hub_jobs": 0,
                    "note": "channel settings changed — not applied yet: collision capsules recompute (local)",
                    "steps": [{"name": COLLISION_STEP, "jobs": 0}]}
        return offer or out
    except Exception as e:  # noqa: BLE001 — a label, never a failure of the poll
        logger.warning("Base Run all plan of %s not computable: %s", character_name, e)
        return {**out, "hub_jobs": None, "note": f"cost unknown — {e}"}


def start_base_run_all(character_name: str) -> Dict[str, Any]:
    """Start the Base body tab's "Run all": ``{"status": "started", "kind"}`` · ``"current"`` (nothing to do)
    · ``"off"`` (off the pipeline) · ``"building"`` (a Build of the character runs or holds its lock —
    ``RUN_ALL_BUILD_RUNNING``) · ``"busy"`` (a base render or a 3D run goes — ``RUN_ALL_BUSY``) · ``"failed"``
    (the profile could not be read). A face redo that its own guard refuses raises ``ValueError`` /
    ``LookupError`` (the route's 409). The plain-body step runs in a worker thread under the character's
    ``build_lock`` (a Build started meanwhile waits for it) and the 3D generation slot (``_run_step``)."""
    from app.core import base_body, model3d
    try:
        profile = _read_profile(character_name)
    except Exception as e:  # noqa: BLE001 — never "current" on an unreadable profile
        return {"status": "failed", "reason": PROFILE_UNREADABLE.format(error=str(e) or type(e).__name__)}
    if not on_pipeline(character_name, profile=profile):
        return {"status": "off", "reason": OFF_PIPELINE}
    if running(character_name):
        return {"status": "building", "reason": RUN_ALL_BUILD_RUNNING}
    with _lock:
        if character_name in _run_all_active:
            return {"status": "busy", "reason": RUN_ALL_BUSY}
    plan_now = base_run_all(character_name, profile=profile)
    kind = plan_now["kind"]
    if not kind:
        return {"status": "current"}
    bsig = base_body.base_signature(character_name, profile=profile)
    if kind == RUN_ALL_CLEANUP:
        result = model3d.trigger_face_cleanup(character_name, bsig)
        if result.get("status") == "already_running":
            return {"status": "busy", "reason": RUN_ALL_BUSY}
        return {"status": "started", "kind": kind}
    if kind == RUN_ALL_FACE:
        result = model3d.trigger_face_retexture(character_name, bsig)
        if result.get("status") == "already_running":
            return {"status": "busy", "reason": RUN_ALL_BUSY}
        return {"status": "started", "kind": kind}
    if kind == RUN_ALL_RIG:
        result = model3d.trigger_rerig(character_name, bsig)
        if result.get("status") == "already_running":
            return {"status": "busy", "reason": RUN_ALL_BUSY}
        return {"status": "started", "kind": kind}
    if kind == RUN_ALL_REPAIR:
        from app.core import base_mesh_repair
        if model3d.generation_running(character_name) or not base_mesh_repair.start_repair(character_name, bsig):
            return {"status": "busy", "reason": RUN_ALL_BUSY}
        return {"status": "started", "kind": kind}
    if kind in (RUN_ALL_EXTENSION, RUN_ALL_TIP):
        from app.core import extension_tip
        if model3d.generation_running(character_name) or not extension_tip.start_tip_rebuild(character_name, bsig):
            return {"status": "busy", "reason": RUN_ALL_BUSY}
        return {"status": "started", "kind": kind}
    if kind == RUN_ALL_COLLISION:
        return _start_collision_run_all(character_name)
    lock = build_lock(character_name)
    if not lock.acquire(blocking=False):
        return {"status": "building", "reason": RUN_ALL_BUILD_RUNNING}
    views = [v for v in base_body.BASE_VIEWS if v in {s["name"][5:] for s in plan_now["steps"]
                                                       if s["name"].startswith("view ")}]
    if model3d.generation_running(character_name) or any(
            s.get("running") for s in base_body.base_status(character_name).values()):
        lock.release()
        return {"status": "busy", "reason": RUN_ALL_BUSY}
    with _lock:
        _run_all_active.add(character_name)
    # The planned views count as running from THIS moment (the tab polls ``base_info``), as a view's Regenerate.
    base_body.reserve_views(character_name, views, step=base_body.RUN_ALL_STEP)
    step = Step("plain_body", "Plain body: " + str(plan_now["note"]), plan_now["hub_jobs"])
    reference_first = any(s["name"] == FULL_BODY_REF_STEP for s in plan_now["steps"])

    def run() -> None:
        from app.core.timeutils import utc_now_iso
        label = f"Base body · {character_name} (Run all)"
        queue, task_id = _tracked(character_name, label)
        error = "Run all failed"
        try:
            if queue is not None and task_id:
                _tracks[character_name] = (queue, task_id, label)  # A194: the row follows the live line
            error = _run_full_body_reference(character_name) if reference_first else ""
            if not error:
                identity = base_body.base_identity(character_name)
                error = _run_step(character_name, step, True)
                _note_plain_body_outcome(character_name, identity, error)
        finally:
            base_body.release_views(character_name, views)
            lock.release()
            with _lock:
                _run_all_active.discard(character_name)
                _run_all_last[character_name] = {"error": error, "finished_at": utc_now_iso()}
            if queue is not None and task_id:
                try:
                    queue.track_finish(task_id, error=error)
                except Exception:  # noqa: BLE001
                    logger.debug("Run all track %s not finished", task_id, exc_info=True)
            logger.info("Base Run all %s ended%s", character_name, f": {error}" if error else "")

    try:
        threading.Thread(target=run, daemon=True, name=f"base-run-all-{character_name}").start()
    except Exception:
        # No thread, so nobody else frees what was taken above.
        base_body.release_views(character_name, views)
        lock.release()
        with _lock:
            _run_all_active.discard(character_name)
        raise
    logger.info("Base Run all %s started (%s)", character_name, plan_now["note"])
    return {"status": "started", "kind": kind}


def _start_collision_run_all(character_name: str) -> Dict[str, Any]:
    """Run all's ``collision`` kind: the saved channel settings applied to every stored model in a worker thread under
    the character's ``build_lock`` and 3D generation slot (``_run_step``) — local, no hub job. Counts as Run all
    running (``_run_all_active``) until it ends."""
    from app.core import model3d
    lock = build_lock(character_name)
    if not lock.acquire(blocking=False):
        return {"status": "building", "reason": RUN_ALL_BUILD_RUNNING}
    if model3d.generation_running(character_name):
        lock.release()
        return {"status": "busy", "reason": RUN_ALL_BUSY}
    with _lock:
        _run_all_active.add(character_name)
    step = Step("collision", COLLISION_LABEL, 0)

    def run() -> None:
        from app.core.timeutils import utc_now_iso
        error = "Run all failed"
        try:
            error = _run_step(character_name, step, True)
        finally:
            lock.release()
            with _lock:
                _run_all_active.discard(character_name)
                _run_all_last[character_name] = {"error": error, "finished_at": utc_now_iso()}
            logger.info("Base Run all %s (collision) ended%s", character_name, f": {error}" if error else "")

    try:
        from app.core import cpu_progress
        threading.Thread(target=cpu_progress.scoped(f"figure:{character_name}", run),  # A194: live line
                         daemon=True, name=f"base-run-all-collision-{character_name}").start()
    except Exception:
        lock.release()
        with _lock:
            _run_all_active.discard(character_name)
        raise
    return {"status": "started", "kind": RUN_ALL_COLLISION}


def _shape_views(character_name: str, shape: str) -> List[Dict[str, Any]]:
    """The Body sub-tab's thumbnails of the worn body shape (round 2026-11-25): per dressed view ``{view, exists,
    stamp (the file's mtime in ns — the picture URL's cache key), empty (an EMPTY composite: the base view
    unchanged), lost_clothing (always False: a shape's views are made from a dressed picture, never composited onto
    the plain body), jobs (``base_body.shape_view_jobs_of``: the image jobs of its Regenerate)}``. Read-only,
    sidecars only."""
    from app.core import base_body, view_composite
    from app.core.model_refs import find_ref_image
    front = find_ref_image(character_name, "tpose", shape)
    out: List[Dict[str, Any]] = []
    for view in base_body.dressed_views():
        path = front if view == "front" else find_ref_image(character_name, base_body._kind(view), shape)
        try:
            stamp = str(path.stat().st_mtime_ns) if path is not None else ""
        except OSError:
            stamp = ""
        empty = path is not None and view_composite.is_empty(base_body._ref_sidecar(path).get("composite"))
        out.append({"view": view, "exists": bool(stamp), "stamp": stamp, "empty": empty,
                    "lost_clothing": False, "jobs": base_body.shape_view_jobs_of(view)})
    return out


def _outfit_name(character_name: str, pieces: Dict[str, str]) -> str:
    """The saved outfit whose pieces are exactly the worn ones, else ""."""
    ids = sorted({str(v) for v in (pieces or {}).values() if v})
    if not ids:
        return ""
    try:
        from app.models.character import get_character_outfits
        for outfit in get_character_outfits(character_name) or []:
            if sorted({str(i) for i in outfit.get("pieces") or [] if i}) == ids:
                return str(outfit.get("name") or "")
    except Exception:  # noqa: BLE001 — a label, never a failure
        logger.debug("Saved outfits of %s unreadable", character_name, exc_info=True)
    return ""


#: ``figure_info`` memo: character -> (key, monotonic, answer) (fix round T12-F1, ruling F13 f). The answer is
#: never mutated and never handed out itself (callers get copies).
_info_memo: Dict[str, Tuple[Tuple[Any, ...], float, Dict[str, Any]]] = {}
_info_lock = threading.Lock()
#: One ``figure_info`` computation per character (slot) and key at a time, plus one follower (plan
#: 2026-11-24-figure-poll-caches, Task 3).
_INFO_FLIGHT = SerialFlight()


def _stat(path) -> Tuple[int, int]:
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return 0, 0


def _key_build(build: Dict[str, Any]) -> Dict[str, Any]:
    """A copy of ``build`` whose ``step`` has no ``live`` progress (the memo key of ``_info_key``)."""
    step = build.get("step")
    if not isinstance(step, dict) or "live" not in step:
        return dict(build)
    return {**build, "step": {k: v for k, v in step.items() if k != "live"}}


def _info_key(character_name: str, profile: Dict[str, Any], build: Dict[str, Any]) -> Tuple[Any, ...]:
    """What a memoised ``figure_info`` answer stands for — taken BEFORE the
    inputs are read: the figure generation (``figure.invalidate``: every
    ref, model, garment record and config write), the profile and the worn
    items (their modes and texts) — the worn hairstyle among them (Ruling
    FR-minors: a hairstyle's mode, colour or placement is an item edit, as in
    ``figure.delivered_figure_cached``), the Build's state, and the stat of
    the character's ``model_refs`` / ``model3d`` / ``garments`` directories (an atomic publication renames
    into them; a deletion too). The build's live step progress is not part of
    the key (``_key_build``); figure_info sets the fresh build after the memo."""
    import hashlib
    from app.core import figure
    from app.models.character import get_character_dir
    from app.models.inventory import get_item
    worn = profile.get("equipped_pieces") or {}
    mesh = profile.get("equipped_mesh_pieces")
    ids = sorted({str(v) for v in worn.values() if v} | {str(i) for i in profile.get("equipped_items") or []
                                                         if isinstance(i, str)}
                 | {str(v) for v in (mesh.values() if isinstance(mesh, dict) else ()) if v})
    root = get_character_dir(character_name)
    return (figure._generation[0], hashlib.sha1(figure._canonical(profile)).hexdigest(),
            hashlib.sha1(figure._canonical({i: get_item(i) for i in ids})).hexdigest(),
            figure._canonical(_key_build(build)),
            tuple(_stat(root / name) for name in ("model_refs", "model3d", "garments")))


def _memo_stat(key: str) -> None:
    """Count one ``figure_memo`` event (``hot_path_stats``); never raises. Called outside every lock."""
    try:
        from app.core import hot_path_stats
        hot_path_stats.count("figure_memo", key)
    except Exception:  # noqa: BLE001 — statistics never disturb the poll
        pass


#: The read functions a cold figure / open-steps computation counts (``read_scope.tally`` names).
_COMPUTE_READS = ("drape_state", "cut_key", "read_record", "garment_fsig", "get_item", "profile")


def _compute_stat(ms_key: str, started: float, calls: Dict[str, int]) -> None:
    """Record one cold computation as ``figure_compute``: its wall time under ``ms_key`` plus how often each of
    ``_COMPUTE_READS`` ran inside it; never raises. Called outside every lock."""
    try:
        import time
        from app.core import hot_path_stats
        values: Dict[str, float] = {ms_key: (time.perf_counter() - started) * 1000.0}
        values.update({name: calls.get(name, 0) for name in _COMPUTE_READS})
        hot_path_stats.record("figure_compute", values)
    except Exception:  # noqa: BLE001 — statistics never disturb the poll
        pass


def figure_info(character_name: str) -> Dict[str, Any]:
    """``_figure_info`` memoised (fix round T12-F1, ruling F13 f: the Figure
    tab's GET took 2–5 s): an answer is served again while its ``_info_key``
    holds, for at most ``figure.MEMO_TTL_S``, and stored only when no write
    moved the figure generation while it was computed. The key leaves out the
    Build's live step progress; every answer gets the fresh ``build`` set after
    the memo. A miss runs under ``_INFO_FLIGHT`` (plan 2026-11-24-figure-poll-caches, Task 3): one computation
    per character and key at a time plus one follower (``single_flight.SerialFlight``); a caller with the same
    key waits for the running one. The computation reads profile, Build state and key ITSELF when it starts (a
    follower starts later than the request of the caller that created it, and callers with yet another key join
    it): it answers ``{info, build, key}`` from that one state, and a caller keeps its own ``build`` only when
    its key equals the computed one, else the computation's — so ``status`` and ``build`` never disagree
    (final review I1). Every caller gets its own copy; the stored answer is never handed out.
    Statistics: ``figure_memo`` counts ``info_hit`` (served from the memo) or ``info_miss`` (a caller that did
    not hit the memo — it computes, waits for a run or joins a follower), plus
    ``info_unstored`` for a computation not stored because the generation moved; each computation records
    ``figure_compute`` (``info_ms`` and the read calls inside it, ``read_scope``)."""
    import copy
    import time
    from app.core import figure, read_scope
    profile = _profile_of(character_name, None)
    build = state(character_name)
    key = _info_key(character_name, profile, build)
    now = time.monotonic()
    served = None
    with _info_lock:
        hit = _info_memo.get(character_name)
        if hit is not None and hit[0] == key and now - hit[1] < figure.MEMO_TTL_S:
            served = copy.deepcopy(hit[2])
    if served is not None:
        _memo_stat("info_hit")
        served["build"] = _merge_fresh_build(served, build)
        return served
    _memo_stat("info_miss")

    def compute() -> Dict[str, Any]:
        # Profile, Build state and key are read here, when the computation starts, and NOT taken from the
        # creating caller: a follower starts only after the run before it, and callers with yet another key
        # join it. Every part of the answer comes from this one state (final review I1).
        c_profile = _profile_of(character_name, None)
        c_build = state(character_name)
        c_key = _info_key(character_name, c_profile, c_build)
        c_now = time.monotonic()
        # The answer of the run before (or of another caller) may already be stored under this key.
        with _info_lock:
            hit = _info_memo.get(character_name)
            if hit is not None and hit[0] == c_key and c_now - hit[1] < figure.MEMO_TTL_S:
                return {"info": hit[2], "build": c_build, "key": c_key}
        started = time.perf_counter()
        with read_scope.measure() as calls:
            try:
                info = _figure_info(character_name, profile=c_profile, build=c_build)
            finally:
                _compute_stat("info_ms", started, calls)
        with _info_lock:
            stored = c_key[0] == figure._generation[0]
            if stored:
                if len(_info_memo) >= 256:
                    _info_memo.clear()
                # The private result of the flight: nobody mutates it, every caller gets a copy.
                _info_memo[character_name] = (c_key, c_now, info)
        if not stored:
            _memo_stat("info_unstored")
        return {"info": info, "build": c_build, "key": c_key}

    res = _INFO_FLIGHT.run(character_name, lambda: key, compute)
    out = res["info"]
    # The caller's own (fresher live progress) build only where its key is the computed one: then status, worn,
    # wanted, ... were computed from a build with the same running / failed / step name. Otherwise the build the
    # answer was computed from.
    out["build"] = _merge_fresh_build(out, build if res["key"] == key else res["build"])
    return out


#: The plan steps the character list counts as the BASE (plain) body (Ruling A112); every other step is the
#: outfit's (the worn figure: shape, pieces, hair, texture/views, fits, assembly, collision).
BASE_STEPS = frozenset({"plain_body", "base_repair", "tip_smoothing"})
#: ``open_steps`` memo: character -> (key, monotonic, answer) — the same key and TTL as ``figure_info``.
_open_memo: Dict[str, Tuple[Tuple[Any, ...], float, Dict[str, Any]]] = {}


def _open_group(steps: List[Step]) -> Dict[str, Any]:
    rows = [{"label": s.label, "jobs": s.jobs, "hold": bool(s.failed or s.manual),
             "why": s.failed or s.manual} for s in steps]
    return {"count": len(rows),
            "hub_jobs": None if any(s.jobs is None for s in steps) else sum(int(s.jobs or 0) for s in steps),
            "hold": any(r["hold"] for r in rows), "steps": rows}


def open_steps(character_name: str) -> Dict[str, Any]:
    """The character list's badges (Ruling A112): the Build's own plan (``plan``, the manual one the Figure tab
    shows) split into ``base`` (``BASE_STEPS``) and ``outfit`` — each ``{count, hub_jobs (None = unknown), hold,
    steps: [{label, jobs, hold, why}]}``; ``hold`` a step only a manual Build runs (``Step.manual``) or one that
    failed for its inputs (``Step.failed``). Plus ``building`` (a run goes). Off the pipeline both are empty.
    Read-only, no hub / LLM / Blender work; memoised like ``figure_info`` (``_info_key``, ``figure.MEMO_TTL_S``).
    An entry past the TTL with the same key is served once more and its character queued for a background
    re-plan (``_queue_refresh``: at most two daemon workers ``open-steps-refresh-0/1`` share one queue, so a
    hanging plan blocks no more than one of them). The route ``GET /characters/open-steps`` calls this through
    ``open_steps_roster`` under its serial flight (one roster run at a time plus one follower,
    ``app/core/single_flight.py``); ``figure_batch`` calls it directly.
    Never raises: an unreadable plan answers ``error`` with empty groups. Statistics: ``figure_memo`` counts
    ``open_hit`` (same key within the TTL), ``open_stale`` (same key past the TTL, served while a background
    re-plan refreshes it) or ``open_miss`` (computed now); ``_compute_open`` records ``figure_compute``."""
    import copy
    import time
    from app.core import figure
    try:
        profile = _profile_of(character_name, None)
        build = state(character_name)
        key = _info_key(character_name, profile, build)
    except Exception as e:  # noqa: BLE001 — a badge, never a failure of the list
        logger.debug("open steps of %s: key not read", character_name, exc_info=True)
        return {"building": False, "base": _open_group([]), "outfit": _open_group([]), "error": str(e)}
    now = time.monotonic()
    served, stale = None, False
    with _info_lock:
        hit = _open_memo.get(character_name)
        if hit is not None and hit[0] == key:
            stale = now - hit[1] >= figure.MEMO_TTL_S
            if stale and character_name not in _open_refreshing:
                # Past the TTL with the same key: served once more while ONE background re-plan refreshes it
                # (the list polls every character; a cold plan of ~30 characters takes about a second).
                _queue_refresh(character_name)
            served = copy.deepcopy(hit[2])
    if served is not None:
        _memo_stat("open_stale" if stale else "open_hit")
        return served
    _memo_stat("open_miss")
    return _compute_open(character_name, profile, build, key, now)


def open_steps_roster(names: List[str]) -> Dict[str, Any]:
    """The badges of a roster: ``{name: open_steps(name)}`` for every name with an open step or a running
    Build (the loop of ``GET /characters/open-steps``, which runs it under its serial flight)."""
    out: Dict[str, Any] = {}
    for name in names:
        info = open_steps(name)
        if info["building"] or info["base"]["count"] or info["outfit"]["count"]:
            out[name] = info
    return out


#: Characters queued or being re-planned in the background (no name is queued twice); guarded by ``_info_lock``.
_open_refreshing: set = set()
#: The names waiting for a background re-plan, in order; guarded by ``_info_lock``.
_open_queue: Deque[str] = deque()
#: The live refresh workers by index (0 or 1); guarded by ``_info_lock``. A worker removes itself under the
#: lock when it finds the queue empty, so a later ``_queue_refresh`` starts a new one.
_open_workers: Dict[int, threading.Thread] = {}
_OPEN_WORKERS = 2


def _queue_refresh(character_name: str) -> None:
    """Queue a background re-plan of ``character_name`` and start a worker when fewer than two run. Called
    under ``_info_lock``."""
    _open_refreshing.add(character_name)
    _open_queue.append(character_name)
    if len(_open_workers) >= _OPEN_WORKERS:
        return
    index = next(i for i in range(_OPEN_WORKERS) if i not in _open_workers)
    worker = threading.Thread(target=_open_worker, args=(index,), daemon=True,
                              name=f"open-steps-refresh-{index}")
    _open_workers[index] = worker
    try:
        worker.start()
    except RuntimeError:  # no thread available
        del _open_workers[index]
        if not _open_workers:
            # Nobody would ever drain the queue: drop it, so a later stale read of each of its names queues
            # that name again and retries the start (final review I2).
            for name in _open_queue:
                _open_refreshing.discard(name)
            _open_queue.clear()
        logger.debug("open steps refresh worker not started", exc_info=True)


def _open_worker(index: int) -> None:
    """Re-plan queued characters one after the other; end (and deregister) when the queue is empty."""
    try:
        while True:
            with _info_lock:
                if not _open_queue:
                    # Deregistered in the SAME lock block that saw the empty queue: a name queued after it
                    # finds the index free and starts a new worker (final review I2).
                    if _open_workers.get(index) is threading.current_thread():
                        del _open_workers[index]
                    return
                name = _open_queue.popleft()
            _refresh_open(name)
    finally:
        # Only an unexpected exit still holds the index here.
        with _info_lock:
            if _open_workers.get(index) is threading.current_thread():
                del _open_workers[index]


def _refresh_open(character_name: str) -> None:
    import time
    try:
        profile = _profile_of(character_name, None)
        build = state(character_name)
        _compute_open(character_name, profile, build, _info_key(character_name, profile, build), time.monotonic())
    except Exception:  # noqa: BLE001 — the stale answer stays until the next read
        logger.debug("open steps of %s: refresh failed", character_name, exc_info=True)
    finally:
        with _info_lock:
            _open_refreshing.discard(character_name)


def _compute_open(character_name: str, profile: Dict[str, Any], build: Dict[str, Any],
                  key: Tuple[Any, ...], now: float) -> Dict[str, Any]:
    import copy
    import time
    from app.core import figure, read_scope
    started = time.perf_counter()
    with read_scope.measure() as calls:
        try:
            try:
                with read_scope.scope():   # one read request (read_scope): repeated sub-reads computed once
                    steps = plan(character_name, profile=profile)
                error = ""
            except Exception as e:  # noqa: BLE001
                logger.warning("open steps of %s not computable: %s", character_name, e)
                steps, error = [], str(e)
            out: Dict[str, Any] = {"building": bool(build.get("running")),
                                   "base": _open_group([s for s in steps if s.name in BASE_STEPS]),
                                   "outfit": _open_group([s for s in steps if s.name not in BASE_STEPS])}
        finally:
            _compute_stat("open_ms", started, calls)
    if error:
        out["error"] = error
        return out
    with _info_lock:
        if key[0] == figure._generation[0]:
            if len(_open_memo) >= 256:
                _open_memo.clear()
            _open_memo[character_name] = (key, now, copy.deepcopy(out))
    return out


def _figure_info(character_name: str, *, profile: Dict[str, Any], build: Dict[str, Any]) -> Dict[str, Any]:
    """``_figure_info_body`` inside one read scope (``read_scope``, plan 2026-11-24-figure-poll-caches, Task 5): the
    profile, drape states, cut keys and fit signatures its sub-reads ask for again and again are computed once per
    call. Never on a build path: the Build calls ``figure._delivered`` / ``plan`` itself, without a scope."""
    from app.core import read_scope
    with read_scope.scope():
        return _figure_info_body(character_name, profile=profile, build=build)


def _free_text_info(profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A temporary NPC's free-text wardrobe for the Figure tab (Ruling A13b): ``{description, worn, hair}`` — the outfit
    text, whether it is worn, and the hair its plain body wears (``npc_hair.hair_text``, "" = bald); None for every
    other character."""
    from app.core import npc_hair
    from app.core.outfit_renderer import is_free_text_npc, is_outfit_worn
    if not is_free_text_npc(profile):
        return None
    return {"description": str(profile.get("outfit_description") or "").strip(), "worn": is_outfit_worn(profile),
            "hair": npc_hair.hair_text(profile)}


def _figure_info_body(character_name: str, *, profile: Dict[str, Any], build: Dict[str, Any]) -> Dict[str, Any]:
    """``GET /characters/{c}/figure``: ``{pipeline, humanoid, auto_build,
    status, changes, cost, build, wanted, delivered, served_url, served_built_at
    (when the served model was built — Ruling UI3 a), served_state (what that model is against the outfit worn
    now — Ruling A75, ``_served_state``), served_foot_pose (the
    served model's fitted-shoe pose or None — Ruling A52), free_text (a temporary NPC's outfit text and whether it
    is worn, ``_free_text_info``, else None), outfit (the
    saved outfit worn now, "" when none matches), worn (each row with the
    ``jobs`` its chain step plans), hair (with ``jobs``), body (``plain.jobs``:
    ``_plain_jobs``)}``. ``status``: ``building`` while a run goes, else ``failed`` /
    ``changes`` when the plan has steps (failed: the last run recorded a
    failure, or a planned chain failed for its input — ``Step.failed``; a step only left due is no failure),
    else ``up_to_date``. ``auto_build`` = ``auto_build_on``."""
    from app.core import figure, garment_set, model_refs
    pipeline = on_pipeline(character_name, profile=profile)
    out: Dict[str, Any] = {
        "pipeline": pipeline, "humanoid": model_refs.is_humanoid(character_name, profile=profile),
        "auto_build": auto_build_on(character_name, profile=profile),
        "build": build, "served_url": _served_url(character_name),
        "served_built_at": _served_built_at(character_name),
        "served_foot_pose": _served_foot_pose(character_name),
        "free_text": _free_text_info(profile)}
    if not pipeline:
        return {**out, "build": _build_with_dismissable(build, []), "status": "up_to_date", "changes": [],
                "cost": cost(character_name, []), "wanted": None, "delivered": None, "outfit": "", "worn": [],
                "hair": None, "body": None}
    wanted, delivered = figure._delivered(character_name, profile=profile)
    steps = plan(character_name, profile=profile, resolved=(wanted, delivered))
    out["build"] = _build_with_dismissable(build, steps)
    failures = _with_cached_failures(build["failed"], steps)
    if build["running"]:
        status = "building"
    elif steps:
        # a step left due (a drape that ran out of time or was interrupted) is no failure: still a change to build
        status = "failed" if any(not _left_due(e) for e in failures.values()) else "changes"
    else:
        status = "up_to_date"
    changes = _with_jobs(figure._pending(character_name, wanted, delivered, profile), steps)
    body_change = next((c for c in changes if c.get("key") == figure.BODY_KEY), None)
    meshed = not figure.is_plain(wanted.shape)
    if body_change is not None:
        plain_state = "missing" if body_change.get("delivered") == "missing" else "older_prompts"
        plain_note = "" if plain_state == "missing" else str(body_change.get("delivered") or "")
    else:
        # "not_needed": a dressed temporary NPC stands without one; the Build makes it when the NPC undresses.
        plain_state, plain_note = "ready" if figure.needs_plain_body(wanted) else "not_needed", ""
    body = {"plain": {"key": wanted.bsig, "state": plain_state, "note": plain_note},
            "shape": {"key": wanted.shape if meshed else "",
                      "state": ("ready" if delivered.shape == wanted.shape else "missing") if meshed else "plain"}}
    body["plain"]["jobs"] = _plain_jobs(character_name, wanted.bsig)
    if meshed:
        body["shape"]["views"] = _shape_views(character_name, wanted.shape)
    from app.core import base_body as _bb
    body["shape"]["regenerate"] = _bb.shape_view_state(character_name)
    worn = _worn_rows(character_name, wanted, delivered, failures, build["running"], profile)
    # Ruling A131: a new body is being built (a base or body-shape step runs) or the newest body has no fits of
    # pieces that were fitted on the earlier one — the tab says so once; those pieces wait for it.
    step_name = str((build.get("step") or {}).get("name") or "") if build["running"] else ""
    new_body = step_name in BASE_STEPS or step_name == "shape" or any(
        row["left_out"] == figure.LEFT_OFF_NEW_BODY for row in worn)
    if new_body:
        for row in worn:
            # a running Build's own-mesh row has no left-off reason of its own yet; a left-off row keeps its own
            if row["mode"] in garment_set.OWN_MESH_MODES and row["state"] == "building" and not row["left_out"]:
                row["left_out"] = row["note"] = figure.LEFT_OFF_NEW_BODY
    served_state = _served_state(character_name, profile=profile)
    _not_on_figure(served_state, changes, worn)
    hair = _hair_row(character_name, profile, wanted, delivered, failures, build["running"])
    for row in worn:
        row["jobs"] = _item_jobs(steps, "pieces", row["item_id"])
    hair["jobs"] = _item_jobs(steps, "plain_body" if hair.get("rebuild") else "hair", "")
    return {**out, "status": status, "changes": changes, "cost": cost(character_name, steps),
            "wanted": wanted.as_dict(), "delivered": delivered.as_dict(),
            "outfit": _outfit_name(character_name, wanted.pieces),
            "worn": worn, "hair": hair, "body": body, "served_state": served_state, "new_body": new_body,
            # Ruling A87: whether the full-body references are set — information beside the plan, never a step.
            "full_body_reference": _full_body_note(character_name, profile),
            "problem": None if build["running"] else _build_problem(character_name, steps, failures, delivered)}


def _full_body_note(character_name: str, profile: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """``full_body_reference.build_note`` (Ruling A87); None when it cannot be read."""
    try:
        from app.core import full_body_reference
        return full_body_reference.build_note(character_name, profile=profile)
    except Exception:  # noqa: BLE001 — an information line never breaks the tab
        logger.exception("Full-body reference note of %s failed", character_name)
        return None


def _left_due(entry: Dict[str, Any]) -> bool:
    """A ``failed`` entry whose step was only left due — its run ended retryable (``app.blender.outcome``: out of
    time, interrupted, no Blender), so nothing judged it."""
    from app.blender import outcome as oc
    return oc.is_retryable((entry.get("failure") or {}).get("outcome"))


#: ``problem.kind`` (Ruling A61): a failed step.
PROBLEM_FAILED = "failed"
#: A failed step's label when the plan does not list it any more.
STEP_LABELS = {"plain_body": "Plain body", "base_repair": MESH_REPAIR_LABEL, "tip_smoothing": TIP_SMOOTHING_LABEL,
               "shape": "Body shape", "pieces": "Own mesh", "template": "Template drape",
               "pendant": "Part mesh", "accessory": "Accessory", "hair": "Hair",
               "views": "Views", "fits": "Fits on the CPU", "assemble": ASSEMBLE_LABEL,
               "collision": COLLISION_LABEL}
_VIEW_IN_ERROR = re.compile(r"\b(front|back|left|right)(?: view\b|:)")


def _build_problem(character_name: str, steps: List[Step], failures: Dict[str, Dict[str, Any]],
                   delivered) -> Optional[Dict[str, Any]]:
    """What the tabs that run the Build say about a failed step (Ruling A61; the character-tab checklist point 8:
    which step, the reason in plain words, the view, the action that fixes it and its cost), None when nothing
    failed. ``{kind, step, step_label, view, body, detail, action, jobs, held}``:

    * ``failed`` — the first failed step in ``STEP_ORDER`` (the last run's or a cached one): ``detail`` its error,
      ``view`` a view the error names, ``action`` ``retry`` = a manual Build; ``jobs`` the plan's hub jobs (None when
      unknown).

    ``held``: automatic Builds do not run the step again until its inputs change (a cached failure). ``failure``
    (``failed`` only): the step's failure as data when it has one (``garment_template.failure_info``), else None.
    Never raises."""
    try:
        by_name = {s.name: s for s in steps}
        # a real failure first; a step only left due (``_left_due``) is the problem when nothing else failed
        order = [n for n in STEP_ORDER if n in failures] + [n for n in failures if n not in STEP_ORDER]
        name = next((n for n in order if not _left_due(failures[n])), order[0] if order else None)
        if name is None:
            return None
        entry = failures[name]
        detail = str(entry.get("error") or "")
        planned = by_name.get(name)
        label = (planned.running_label(True).removesuffix(RETRY_SUFFIX) if planned is not None
                 else STEP_LABELS.get(name, name.replace("_", " ").capitalize()))
        found = _VIEW_IN_ERROR.search(detail)
        unknown = any(s.jobs is None for s in _runnable(steps, True))
        any_failed = any(s.name == name and s.failed for s in steps)
        dismissable = bool(entry["dismissable"]) if "dismissable" in entry else (
            name in ("assemble", "plain_body", "shape") or not any_failed)
        return {"kind": PROBLEM_FAILED, "step": name, "step_label": label,
                "view": found.group(1) if found else "",
                "body": "", "detail": detail, "action": "retry",
                "jobs": None if unknown else sum(int(s.jobs or 0) for s in _runnable(steps, True)),
                "held": bool(any_failed), "dismissable": dismissable, "failure": entry.get("failure")}
    except Exception:  # noqa: BLE001 — a line of the tab, never a failure of the poll
        logger.debug("Build problem of %s not read", character_name, exc_info=True)
        return None
