"""The avatar's position report: is the point it says it stands at plausible, standable and allowed?

``take_report`` is ``POST /play/pos`` without HTTP; a refusal is a :class:`PositionRefused`, which the route answers
with its status and detail.

The chain, in order:

  0. SUPERSEDED — the avatar's state lock is taken without waiting; a
     report that finds another one of the SAME avatar in the handler is
     dropped SILENTLY (200 ``{ok: false, superseded: true}``). Waiting
     would park a threadpool worker per report behind a slow write, and
     the point would be stale by the time it got the lock anyway,
  1. a party FOLLOWER owns no movement at all (403 ``party_follower``, the
     same backstop ``/play/travel`` applies),
 1a. a furniture run that OWNS the figure (``pos_report_mode`` "owned":
     arrived or entering) drops the report SILENTLY (200 ``{ok: false,
     server_owned: true}``) right after the number check of 2 — before
     the stamp fields and the reason, so such a report is neither
     reason-checked nor counted; the client sends none there (plan E4,
     decision 6),
  2. the numbers are finite (400): a NaN sails through every comparison
     below and poisons the JSON encoder afterwards,
 2a. the REASON is one of ``POS_REASONS`` (400 otherwise), checked after
     the stamp fields; every report with valid fields is counted per
     reason (``hot_path client_exec_pos_reasons``),
  3. STALE — a report whose ``seq`` is not newer than the last ACCEPTED
     one is dropped SILENTLY (200 ``{ok: false, stale: true}``), see the
     paragraph below,
  4. THROTTLE BY REASON — a ``tick`` within ``_POS_REPORT_INTERVAL_S``
     (1.5 s) of the last ACCEPTED report, any other reason within
     ``_POS_EVENT_INTERVAL_S`` (0.2 s), is dropped SILENTLY (200
     ``{ok: false, throttled: true}``): a client that reports too eagerly
     must not collect error toasts for it, and an event is never held
     back by the tick interval,
  5. plausible step against the elapsed time since the last ACCEPTED
     report, allowance ``max(5 m, 3 × travel_speed × elapsed,
     3 × 1.5 m/s × elapsed)`` — all in REAL seconds (movement runs in real
     time since 2026-11-05, the game factor plays no part); the last term
     covers a free walker faster than the travel pace (409 ``too_far``).
     ``elapsed`` is the CLIENT's own ``t_ms`` difference when the client
     sends the triple, and the server's processing-time difference when
     it does not,
  6. the LOCATION of the point (``location_at_point``) — derived FIRST,
     because it decides whether step 7 applies at all,
  7. terrain ``passability_at`` at the point, ONLY OUT IN THE WILDERNESS
     (409 ``impassable``) — inside a placed footprint the FOOTPRINT WINS
     (decision 2026-08-13), see below. PASSABILITY only: the terrain's
     ``speed_factor`` is not gated anywhere in this chain — it applies
     everywhere, footprint included (finding 3, § A15), and the client
     walks it,
  8. the LOCATION TRANSITION through the FULL gate (below),
  9. the SLOPE AT THE POINT (409 ``too_steep``), only when the last
     point AND the reported one lie in the wilderness: the ground under
     the point against the ground ``_POS_SLOPE_PROBE_M`` (1.0 m) back
     along the walking direction (``core/relief.slope_blocks``, which
     over a full metre applies the slope limit only). The direction is
     the optional ``dir`` (radians, like ``yaw``: where the figure
     stepped over its last 0.25 m); without it the chord from the last
     point, but only up to ``_POS_SLOPE_CHORD_MAX_M`` (1.5 m) — a longer
     chord is not probed. Inside a footprint the navmesh decides; a report
     that did not move (a pure turn) and a report without a previous
     point are not probed.

Every refusal carries ``{reason, message, pos, location_id}`` where ``pos``
is the LAST VALID point — the client snaps the figure back onto it, so a
refusal never leaves the two views disagreeing.

ORDER AND ELAPSED TIME — THE CLIENT'S REPORT STAMP
(2026-08-23). This route used to measure the step against its own
PROCESSING time, and it took whichever report reached the handler as the
newest one. Both break the moment the event loop stalls for seconds (a
backend probe blocking it is enough): the client hits its own deadline,
ABORTS the request and walks on, the stalled server then processes that
long-abandoned report anyway, sets the baseline point back to where the
figure stood seconds ago and stamps it NOW — and the next honest report is
judged as a long stride in no time and refused. The player is snapped
backwards, over and over, walking a straight line.

The session, sequence and time stamp close both holes without loosening the speed gate:

  * ``seq`` — a counter the client raises for every report of its session.
    A report that is not newer than the last ACCEPTED one is a leftover of
    exactly that kind and is dropped without writing anything and without
    a correction (``{ok: false, stale: true}``; a correction is what
    snapped the figure back). Ordering never expires within a session.
    A new random session token retires the previous session and resets
    the time basis; retired sessions remain stale until process restart.
  * ``t_ms`` — the client's own duration clock.
    The step allowance is built from ``t_ms − last_t_ms``, the time that
    really passed WHILE WALKING, instead of from the gap between two
    handler runs, which a stall compresses to nothing. Clamped from below
    by ``_POS_ELAPSED_FLOOR_S`` (0.25 s — not the 1.5 s tick interval,
    which would grant every event 3 × 1.5 × 1.5 = 6.75 m) and from above by
    ``_POS_CLIENT_ELAPSED_CAP_S`` — a client clock is not a trusted clock.

A client that omits all three stamp fields is judged without ordering, on
the server's clock.

FOOTPRINT WINS — FOR THE PASSABILITY (decision 2026-08-13, narrowed by
finding 3). Painted terrain judges whether one MAY STAND out in the
WILDERNESS, not inside a placed location: a point inside ANY footprint
skips the terrain check entirely. What it does NOT skip is the pace and
the movement animation — those belong to the topmost terrain everywhere,
so a village on a lake is waded through instead of being strolled over
(§ A15). A location is placed ON the
world, it does not inherit the ground somebody painted under it — a hall
on a rock plateau or an island of a village on water would otherwise be a
place one can never stand in (acceptance finding B1), and entry there is
gated by openings and rules already, which is the gate that belongs to a
place. It is also the PREREQUISITE for the E8 heightmap plateau: the
ground under a footprint is levelled there, and painted rock under that
levelling must not keep refusing the flattened ground. The slope probe
(step 9) follows the same rule.

THE TRANSITION GATE. ``location_at_point`` derives the location of the
reported point. Same location, or wilderness → wilderness, is accepted as
it stands. Otherwise:

  * ENTRY (a different, non-empty location): ``boundary_entry.may_enter``
    judges the point against the cached ``worldmap_payload.location_entry_geometry``
    — a fenced plot (non-empty ``boundary_openings``) requires crossing at
    a gate (within ``GATE_TOLERANCE_M``, else 403 ``no_opening``), and
    entering a walled level-0 room requires crossing at one of its outside
    doors (``at_door``, else 403 ``no_door``). The entered room comes from
    the point (``room_at_point``) and replaces the arrival-room default —
    written WITHOUT a server stand point (``stand=False``, plan E4
    decision 5b): the reported point is already judged, and a stand
    point written after it would be a position without origin.
    Then ``accessible_when`` and the access rules apply as before.
  * EXIT: ``boundary_entry.may_leave`` with the room the avatar stands in
    — a fenced plot requires a gate, and leaving a walled room requires one
    of its outside doors (except under the no-trap rule: an unfenced
    location with zero level-0 outside doors lets one leave from any room;
    ``entry_room`` plays no role) — AND ``rules.check_leave``, the same
    rule gate every other movement path asks before it moves anybody.
  * location → location (adjacent or NESTED footprints — a hut on a
    village square) is both: the exit check of the old one, then the
    entry check of the new one.

ONLY THE REPORTED POINT IS JUDGED, never the way to it. That is by
design, not an oversight: reconstructing the path server-side would be a
SECOND movement model beside the one the client walks — the model that
would then disagree with the picture. The client walks its figure on the
navmesh and the ground itself; this route checks that the point it
reports is plausible (the step bound), standable (terrain, slope) and
allowed (the transition gate).

A running journey is cancelled by the first accepted report — free walking
OVERRIDES travel deliberately (``set_character_pos`` does it for every
position write that is not a travel step; the ticker would otherwise pull
the figure back onto its baked polyline on the next tick).

OFF THE EVENT LOOP (2026-08-24). Everything after the body parse is
blocking work — a dozen DB reads, the terrain and relief lookups, the
position write. The route therefore only parses the body and resolves what
is REQUEST-SCOPED (the active character), then hands the whole judgement to
the threadpool; ``take_report`` serializes it per avatar so the loop's
implicit serialization is not lost.

Gates hand-derived in ``scripts/smoke_play_pos.py`` and
``scripts/smoke_slope_gate.py``.
"""
import math
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from app.core import relief as _relief
from app.core.log import get_logger

logger = get_logger("play")

# The metre world has no cells, so it has no compass step either: the client
# walks freely and REPORTS where it stands. Everything below is the price of
# that freedom — the gates that used to sit on the step have to sit on the
# report, all of them (the E3-C1 lesson: a location change derived from a
# point, without the entry gates, is a hole in every rule the world has).

#: Why a report is sent (plan E4): ``stop`` (the figure came to rest),
#: ``room`` (after a room/storey change the client decided), ``action`` (before
#: a furniture reservation or a takeover of a server journey), ``tick`` (at
#: most every 2 s while walking), ``location`` (the footprint under the
#: figure changed). Required on every report.
POS_REASONS = ("stop", "room", "action", "tick", "location")
#: Minimum real-time distance (seconds) of a ``tick`` to the last ACCEPTED
#: report of the same avatar. The client sends a tick at the earliest 2.0 s
#: after its last send, so 1.5 s is headroom for jitter, not a budget. Read as
#: a module attribute so a smoke can turn wall-clock behaviour off for the
#: cases that are not about it.
_POS_REPORT_INTERVAL_S = 1.5
#: The same for every EVENT reason (``stop``, ``room``, ``action``,
#: ``location``): flood protection only. The client keeps 0.25 s between two
#: sends; 50 ms under that, so an event sent on time is never dropped on clock
#: jitter (second review K4). A client labelling everything an event gets at
#: most five a second.
_POS_EVENT_INTERVAL_S = 0.2
#: Lower clamp of the CLIENT-measured elapsed time the step allowance is built
#: from (seconds). Its own constant, not the throttle interval: clamped at the
#: 1.5 s tick interval every event would buy 3 · 1.5 · 1.5 = 6.75 m.
_POS_ELAPSED_FLOOR_S = 0.25
#: Length of the slope probe at the reported point (metres): exactly the
#: step/slope line of ``relief.slope_blocks``, so only the SLOPE limit applies
#: there — under one metre the step rule would refuse slopes the client's own
#: walk climbs (second review W1).
_POS_SLOPE_PROBE_M = _relief.STEP_DISTANCE_M
#: A report WITHOUT ``dir`` probes along the chord last point → reported point
#: only up to this length (metres). Over a 2 s tick the chord is not the step:
#: a zigzag up a flank has its chord on the fall line although every leg is
#: walkable (closing review E4, Important 1).
_POS_SLOPE_CHORD_MAX_M = 1.5
#: Nobody is refused a step shorter than this, whatever the clock says (metres).
_POS_STEP_FLOOR_M = 5.0
#: How many times the world's travel speed a free walker may make. Generous on
#: purpose: this is an ANTI-TELEPORT bound, not a precision anticheat — the
#: client's own walk is 1.5 m/s (3.5 m/s running with Shift, the native
#: client's ``NpcWalk.RunSpeed``) and every honest report stays below the
#: 3 × 1.5 = 4.5 m/s it buys — times the fastest terrain factor, because the
#: client runs a road faster (``pos_step_allowance``).
_POS_STEP_FACTOR = 3.0
#: The client's own walking pace in REAL metres per second — a mirror of
#: the native client's ``NpcWalk.WalkSpeed`` (1.5 m/s since 2026-12-17, user
#: decision; 1.4 from 2026-12-10, 3.4 before), kept here for one reason:
#: a world whose travel speed is set below the client's walking pace would
#: otherwise refuse an honest free walker with 409s. Both terms count REAL
#: seconds (movement runs in real time since 2026-11-05); the allowance is the
#: LARGEST of the three (floor, travel-speed term, walking term).
_POS_WALK_SPEED_M_S = 1.5
#: When each avatar's last ACCEPTED report came in (``time.monotonic``).
#: Process-local on purpose: it is a rate limit and a plausibility baseline,
#: not world state — a restart simply grants everyone one free first report,
#: which is the same grace a takeover gets.
_pos_report_at: Dict[str, float] = {}
#: Accepted report time basis; session ordering is stored separately.
_pos_client_at: Dict[str, Tuple[str, int, float]] = {}
#: Current and permanently retired sessions, guarded by pos_lock.
_pos_session_current: Dict[str, str] = {}
_pos_session_retired: Dict[str, Set[str]] = {}
#: Highest accepted number; unstamped reports do not clear session ordering.
_pos_session_seq: Dict[str, int] = {}
_SESSION_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
_SEQ_MAX = 2**31 - 1
#: Upper bound of the CLIENT-measured elapsed time the step allowance is built
#: from (seconds). A client clock is not a trusted clock: without a cap a
#: single report claiming an hour of walking would buy an unbounded jump.
_POS_CLIENT_ELAPSED_CAP_S = 30.0


def pos_step_allowance(name: str, elapsed: float) -> float:
    """How far (metres) ``name`` may have walked in ``elapsed`` REAL seconds.

    An ANTI-TELEPORT bound, never a speed rule: the client decides how fast
    its avatar walks (user decision 2026-12-19 — a run refused with "You
    cannot get there that quickly" kept snapping the avatar back). The
    LARGEST of the floor, the travel-speed term and the walking term; both
    speed terms are multiplied by

    - the character's ``travel_speed`` rule factor
      (``travel_engine.travel_pace_factor``, the worldmap's
      ``travel_speed_factor`` the client multiplies its pace by) — but never
      by LESS than 1: a slowing rule (exhaustion, 0.7) slows the client, and a
      report that arrives before the client has read the new factor must not
      be refused as a jump;
    - the FASTEST terrain of the effective catalog (never below 1): the client
      walks a road at the road's ``speed_factor`` (``WalkGround.TerrainPace``),
      and the report does not say which ground it crossed.

    The floor stays unscaled — it is about no clock at all.
    """
    from app.core.terrain_types import effective_catalog
    from app.core.travel_engine import get_travel_speed_m_s, travel_pace_factor
    pace = max(1.0, travel_pace_factor(name))
    ground = 1.0
    for entry in effective_catalog().values():
        try:
            factor = float(entry.get("speed_factor", 1.0) or 1.0)
        except (TypeError, ValueError):
            continue
        if math.isfinite(factor):
            ground = max(ground, factor)
    return max(_POS_STEP_FLOOR_M,
               # metres per REAL second — movement does not scale with the
               # game clock's factor
               _POS_STEP_FACTOR * get_travel_speed_m_s() * pace * ground * elapsed,
               _POS_STEP_FACTOR * _POS_WALK_SPEED_M_S * pace * ground * elapsed)

#: Namespace of the AVATAR-STATE lock (``app/core/keyed_lock``): everything
#: that writes where one avatar is standing shares it — the position report
#: AND the room change, because both derive the avatar's whereabouts, and a
#: room change landing between a report's read and its write would be lost.
#: The state used to be serialized IMPLICITLY, by running on the event loop;
#: now that these routes run in the threadpool two of them can be in their
#: handlers at once, and they would race the two baselines
#: (``_pos_report_at``/``_pos_client_at``) against the position write: the
#: later report could read the older one's baseline, or be overtaken by it at
#: ``set_character_pos``. Per AVATAR, so two players never wait for each other.
_AVATAR_STATE_NS = "avatar_state"


def pos_lock(avatar: str) -> threading.Lock:
    """The avatar-state lock of one avatar, created on first ask."""
    from app.core.keyed_lock import keyed_lock
    return keyed_lock(_AVATAR_STATE_NS, avatar)


class PositionRefused(Exception):
    """The report is refused. ``detail`` is the answer the client reads: a sentence for a malformed report, else
    ``{reason, message, …}``."""

    def __init__(self, status_code: int, detail: Any):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class _Report:
    """One report on its way through the chain: what the client sent, then what each stage read for the next ones."""
    avatar: str
    lang: str
    x: float
    z: float
    #: "" or "quiet" (``prop_action_engine.pos_report_mode``).
    mode: str = ""
    yaw: Any = None
    walk_dir: Optional[float] = None
    seq: Optional[int] = None
    t_ms: Optional[float] = None
    session: Optional[str] = None
    reason: str = ""
    now: float = 0.0
    last_at: Optional[float] = None
    client_base: Optional[Tuple[str, int, float]] = None
    #: The last valid point and the location it is in.
    here: Optional[Dict[str, float]] = None
    current_id: str = ""
    locations: List[Dict[str, Any]] = field(default_factory=list)
    areas: Optional[List[Dict[str, Any]]] = None
    derived: Optional[Dict[str, Any]] = None
    derived_id: str = ""
    entry_room: str = ""

    def refuse(self, status: int, reason: str, message: str):
        """Refuse with the last VALID point — the client snaps back onto it."""
        raise PositionRefused(status, {
            "reason": reason, "message": message,
            "pos": self.here, "location_id": self.current_id})


def take_report(avatar: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """One report of ``POST /play/pos``, SERIALIZED PER AVATAR.

    The lock replaces what the event loop used to give this route for free:
    two reports of the same avatar must not interleave, because each of them
    reads the two baselines, judges against them and writes the position — and
    two reports of DIFFERENT avatars have nothing to say to each other and stay
    parallel. See the module docstring for the gates themselves.

    THE LOCK IS NEVER WAITED FOR. If the holder is stuck in a slow DB write,
    every follow-up report would park a threadpool worker behind it — a
    handful of walkers would drain the shared executor, which is exactly the
    stall this route was moved off the event loop to avoid. And a report that
    waited would be pointless anyway: by the time it got the lock the figure
    has walked on, and the client's next report carries a fresher point. So a
    contended report is DROPPED like the throttle drops one: 200
    ``{ok: false, superseded: true}``, which the client reads as "not taken"
    and reports again.

    Blocking: call it off the event loop, inside the request's context. Returns
    the answer of the route; a refusal is raised as :class:`PositionRefused`.
    """
    lock = pos_lock(avatar)
    if not lock.acquire(blocking=False):
        return {"ok": False, "superseded": True}
    try:
        from app.core.auth_dependency import get_current_user_from_ctx
        from app.models.account import get_active_character_for_user
        user = get_current_user_from_ctx()
        if user and get_active_character_for_user(user["id"]) != avatar:
            raise PositionRefused(409, {"reason": "no_avatar"})
        return judge_report(avatar, body)
    finally:
        lock.release()


def judge_report(avatar: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """The chain itself, for a caller that holds :func:`pos_lock`. The order of the stages is part of the contract."""
    from app.models.character import (get_character_current_location,
                                      get_character_current_room, get_character_pos)
    r = _parse_point(avatar, body)
    r.mode = _run_mode(r)
    if r.mode == "owned":
        return {"ok": False, "server_owned": True}
    _parse_fields(r, body)
    dropped = _check_session(r)
    if dropped is not None:
        return dropped
    r.here = get_character_pos(avatar)
    r.current_id = get_character_current_location(avatar) or ""
    _check_step(r)
    _locate(r)
    _check_terrain(r)
    if r.derived_id != r.current_id:
        if r.current_id:
            _check_leave(r)
        if r.derived_id:
            _check_enter(r)
    _check_slope(r)
    written = _commit(r)
    _after_accept(r, written)
    _note_accepted(r)
    return {"ok": True, "pos": written["pos"],
            "location_id": written["location_id"],
            "room_id": get_character_current_room(avatar) or ""}


def _parse_point(avatar: str, body: Dict[str, Any]) -> _Report:
    """Who reports, and the point: a follower owns no movement, the numbers are finite."""
    from app.core.i18n import t
    from app.models.character import get_character_language

    lang = get_character_language(avatar) or "de"

    from app.core.party_engine import is_party_follower
    if is_party_follower(avatar):
        raise PositionRefused(403, {
            "reason": "party_follower",
            "message": t("You are part of a party and your leader takes you "
                         "along — you cannot move on your own.", lang)})

    try:
        x, z = float(body.get("x")), float(body.get("z"))
    except (TypeError, ValueError, OverflowError):
        raise PositionRefused(400, "x/z must be numbers")
    if not (math.isfinite(x) and math.isfinite(z)):
        raise PositionRefused(400, "x/z must be finite")
    return _Report(avatar, lang, x, z)


def _run_mode(r: _Report) -> str:
    """How a furniture run or a pair's approach takes the report: "" (ordinary), "quiet" or "owned"."""
    avatar, x, z = r.avatar, r.x, r.z
    # Plan E3 Task 7: while a furniture run has the avatar APPROACHING, the
    # player walks its own figure to the access, so a report in the target
    # room is written WITHOUT ending the run ("quiet"). Once it has arrived
    # (POST /play/order/arrived) or the entry plays, the server holds the
    # figure exactly on its access and the report is dropped ("owned"). A
    # report from another room before the arrival ends the run (reason
    # "position") through the ordinary write below.
    from app.core import prop_action_engine as _engine
    _mode = _engine.pos_report_mode(avatar, x, z)
    if not _mode:
        # The same two modes for the walker of a free pair's approach (plan
        # E5 decision 15): at the target quiet, after its arrival owned.
        from app.core import pair_orders as _pair_orders
        _mode = _pair_orders.pos_report_mode(avatar, x, z)
    return _mode


def _parse_fields(r: _Report, body: Dict[str, Any]) -> None:
    """Facing, walking direction, the ordering stamp and the reason; a malformed one is a 400."""
    from app.models.character import KEEP_YAW

    # The facing in radians (view vector (sin, 0, cos) in world x/z), stored
    # with the point so a restart shows the avatar looking the same way. A
    # report without one keeps the stored facing.
    yaw = KEEP_YAW
    if body.get("yaw") is not None:
        raw_yaw = body["yaw"]
        try:
            if isinstance(raw_yaw, bool):
                raise TypeError
            yaw = float(raw_yaw)
        except (TypeError, ValueError, OverflowError):
            raise PositionRefused(400, "yaw must be a number")
        if not math.isfinite(yaw):
            raise PositionRefused(400, "yaw must be finite")
        yaw = round(math.remainder(yaw, 2 * math.pi), 4)
    # The WALKING direction in radians, the same convention as ``yaw`` (unit
    # vector (sin, cos) in world x/z): where the figure stepped over its last
    # 0.25 m. Only the slope probe (step 9) reads it; it is not stored.
    walk_dir = None
    if body.get("dir") is not None:
        raw_dir = body["dir"]
        try:
            if isinstance(raw_dir, bool):
                raise TypeError
            walk_dir = float(raw_dir)
        except (TypeError, ValueError, OverflowError):
            raise PositionRefused(400, "dir must be a number")
        if not math.isfinite(walk_dir):
            raise PositionRefused(400, "dir must be finite")

    # PRESENCE is the KEY, not its value: an explicit null is a malformed stamp (400),
    # only a report that omits all three keys is judged unstamped (contract § A15).
    keys = ("seq", "t_ms", "session")
    present = [k for k in keys if k in body]
    raw = {k: body.get(k) for k in keys}
    seq = t_ms = session = None
    if present:
        if len(present) != 3:
            raise PositionRefused(400, "seq, t_ms and session come together or not at all")
        s, tm, se = raw["seq"], raw["t_ms"], raw["session"]
        if isinstance(s, bool) or not isinstance(s, int) or not (1 <= s <= _SEQ_MAX):
            raise PositionRefused(400, "seq must be an integer in 1..2^31-1")
        if isinstance(tm, bool) or not isinstance(tm, (int, float)):
            raise PositionRefused(400, "t_ms must be a finite number >= 0")
        try:
            tm = float(tm)
        except (TypeError, ValueError, OverflowError):
            raise PositionRefused(400, "t_ms must be a finite number >= 0")
        if not math.isfinite(tm) or tm < 0:
            raise PositionRefused(400, "t_ms must be a finite number >= 0")
        if not isinstance(se, str) or not _SESSION_RE.fullmatch(se):
            raise PositionRefused(400, "session must match [A-Za-z0-9_-]{8,64}")
        seq, t_ms, session = s, tm, se

    # THE REASON (plan E4): why the client sends this report. Required — it
    # decides the throttle interval below. Checked after the stamp fields, so
    # a malformed stamp keeps its own 400; counted for every report whose
    # fields are valid (the measurement's reason rows, flushed by the next
    # ordinary count, never from this threadpool path).
    reason = body.get("reason")
    if not isinstance(reason, str) or reason not in POS_REASONS:
        raise PositionRefused(400, "reason must be one of " + ", ".join(POS_REASONS))
    from app.core import hot_path_stats
    hot_path_stats.count("client_exec_pos_reasons", reason, flush=False)
    r.yaw, r.walk_dir, r.reason = yaw, walk_dir, reason
    r.seq, r.t_ms, r.session = seq, t_ms, session


def _check_session(r: _Report) -> Optional[Dict[str, Any]]:
    """Order and rate: the answer of a report that is dropped silently (stale, throttled), else None."""
    avatar, session, seq, reason = r.avatar, r.session, r.seq, r.reason
    now = time.monotonic()
    last_at = _pos_report_at.get(avatar)
    client_base = _pos_client_at.get(avatar)   # (session, seq, t_ms) of the last accepted
    if session is not None:
        # A RETIRED session is a tab that was reloaded or taken over: its reports are
        # dropped however late they come (contract § A15).
        if session in _pos_session_retired.get(avatar, ()):
            return {"ok": False, "stale": True}
        cur = _pos_session_current.get(avatar)
        if cur != session:
            # TAKEOVER: the first report of an unknown session. Every baseline goes —
            # the new session is judged "as given" like any fresh one (terrain and
            # transition gate still apply).
            if cur is not None:
                _pos_session_retired.setdefault(avatar, set()).add(cur)
            _pos_session_current[avatar] = session
            _pos_session_seq.pop(avatar, None)
            _pos_client_at.pop(avatar, None)
            _pos_report_at.pop(avatar, None)
            client_base = last_at = None
        # ORDER inside ONE session never expires and survives unstamped reports: the
        # token, not a time window, tells a reload apart, so a late leftover of THIS
        # session stays stale.
        floor = _pos_session_seq.get(avatar)
        if floor is not None and seq <= floor:
            logger.debug("pos stale: %s seq %d <= %d", avatar, seq, floor)
            return {"ok": False, "stale": True}

    # THROTTLE BY REASON (plan E4, decision 2): one interval per reason. A
    # ``tick`` 0.3 s after an event is dropped; an event (a ``stop`` 0.5 s after
    # a tick, the ``action`` before a reservation) never waits for the tick.
    interval = _POS_REPORT_INTERVAL_S if reason == "tick" else _POS_EVENT_INTERVAL_S
    if last_at is not None and now - last_at < interval:
        return {"ok": False, "throttled": True}
    r.now, r.last_at, r.client_base = now, last_at, client_base
    return None


def _check_step(r: _Report) -> None:
    """The way since the last accepted report against the time it took."""
    from app.core.i18n import t
    avatar, lang, x, z, here = r.avatar, r.lang, r.x, r.z, r.here
    now, last_at, client_base, session, t_ms = r.now, r.last_at, r.client_base, r.session, r.t_ms
    # The step. Measured against the last ACCEPTED report, because that is the
    # last point this route vouched for; without one (a fresh session, a
    # takeover, an admin move) there is no baseline and the point is taken as
    # given — the terrain and the transition gate still judge it.
    if here is not None and last_at is not None:
        # WHOSE CLOCK. The client's, whenever it stamped both reports: what
        # the allowance is about is the time the figure spent WALKING, and a
        # blocked event loop compresses the gap between two handler runs to
        # nothing while the player keeps covering ground (2026-08-23). The
        # server's own gap is the fallback for a client that sends no stamp.
        if session is not None and client_base is not None and client_base[0] == session:
            elapsed = min(_POS_CLIENT_ELAPSED_CAP_S,
                          max(_POS_ELAPSED_FLOOR_S,
                              (t_ms - client_base[2]) / 1000.0))
        else:
            elapsed = max(0.0, now - last_at)
        allowance = pos_step_allowance(avatar, elapsed)
        if math.hypot(x - here["x"], z - here["z"]) > allowance:
            # The clock is NAMED in the line: reading "in 0.40s" without
            # knowing whose 0.40 s that was is what made this refusal so hard
            # to read while the event loop was stalling (2026-08-23).
            logger.info("pos refused (too far): %s %.2f,%.2f -> %.2f,%.2f "
                        "in %.2fs %s (allowance %.2f m)", avatar,
                        here["x"], here["z"], x, z, elapsed,
                        "client" if (t_ms is not None
                                     and client_base is not None)
                        else "server", allowance)
            r.refuse(409, "too_far",
                     t("You cannot get there that quickly.", lang))


def _locate(r: _Report) -> None:
    """The location the point lies in."""
    from app.core.world_geometry import location_at_point
    from app.models.world import list_locations
    # ONE snapshot for the whole report — the terrain gate below, the
    # transition gate and the sight discovery at the end ask the same question
    # of the same table. Reading it twice costs a full table read plus the
    # per-row meta parsing every time.
    r.locations = list_locations()
    derived = location_at_point(r.x, r.z, r.locations)
    derived_id = (derived.get("id") or "") if derived else ""
    r.derived, r.derived_id = derived, derived_id


def _check_terrain(r: _Report) -> None:
    """May one stand on this ground?"""
    from app.core.i18n import t
    avatar, lang, x, z, derived_id = r.avatar, r.lang, r.x, r.z, r.derived_id
    # TERRAIN — AND ONLY OUT IN THE WILDERNESS (decision 2026-08-13,
    # "footprint wins"). The location is derived FIRST on purpose: painted
    # ground is the surface of the world BETWEEN the places, not the floor of
    # a placed one. Inside a footprint the place brings its own floor and its
    # own gate (openings + rules, below), so a hall on a rock plateau or a
    # village on a lake stays a place one can stand in instead of a spot every
    # single report is refused on (acceptance finding B1). It is also what E8's
    # heightmap plateau needs: the ground under a footprint is levelled there,
    # and the rock painted under that levelling must not veto the flat top.
    if not derived_id:
        # ONE terrain read for the check AND for the answer: ``walk_entry_at``
        # returns both the effective walk kind (overlay rule included) and its
        # catalog entry in one pass, so a barrier over grass or sand is
        # reported and logged as the barrier rather than as the ground under it.
        from app.core.terrain_query import walk_entry_at
        from app.core.terrain_types import effective_catalog
        from app.models.terrain import list_areas
        # The painted areas: `npc_spawn.consider_point` at the end of the report
        # wants the same list, and None there means "use your own cache" — see
        # `npc_spawn._slot_areas`.
        _areas = r.areas = list_areas()
        _catalog = effective_catalog()
        kind, entry = walk_entry_at(x, z, areas=_areas, catalog=_catalog)
        if not bool(entry.get("passable", True)):
            # NAME THE BLOCKING KIND. "You cannot walk there." was true and
            # useless: the player gets the catalog's display name (or the kind
            # slug when empty) so an impassable area can be told apart from a
            # rule, a party lock or a missing opening.
            ground = str(entry.get("name") or "").strip() or kind
            # …and it LOGS like every other refusal reason. This was the only
            # one without a line, which is exactly why the finding needed the
            # user to explain the world to us.
            logger.info("pos refused (impassable): %s at %.2f,%.2f on %s",
                        avatar, x, z, kind)
            r.refuse(409, "impassable",
                     t("You cannot walk there — that is {ground}.", lang)
                     .format(ground=ground))


def _check_leave(r: _Report) -> None:
    """Out of the location the avatar is in: through a door or a gate, and no rule holds it."""
    from app.core.boundary_entry import (
        at_door, at_gate, fenced, may_leave,
        room_at_point, room_is_open, room_level, segment_crosses_door,
    )
    from app.core.i18n import t
    from app.core.worldmap_payload import location_entry_geometry
    from app.models.character import get_character_current_room
    from app.models.world import get_location_by_id, GROUND_ROOM_ID
    avatar, lang, x, z = r.avatar, r.lang, r.x, r.z
    here, current_id, derived_id = r.here, r.current_id, r.derived_id
    current_loc = get_location_by_id(current_id) or {}
    current_room = get_character_current_room(avatar) or ""
    current_geo = location_entry_geometry(current_id)
    effective_room = current_room
    # Client room-switching has a 1.5 s hold (RoomEntryChannel), so a
    # level-0 avatar who already stepped onto the yard (``here`` is on
    # ``__ground__``) or walked straight through an adjacent level-0
    # room / short yard out an outside door can reach the plot boundary
    # before ``/play/enter-room`` lands. Upper storeys stay strict.
    on_ground_storey = (bool(current_room)
                        and room_level(current_loc, current_room) == 0)
    if (on_ground_storey
            and not room_is_open(current_loc, current_room)
            and here is not None
            and room_at_point(current_geo, here["x"], here["z"]) == GROUND_ROOM_ID):
        effective_room = GROUND_ROOM_ID
    leave_geo_ok, leave_geo_reason = may_leave(
        current_loc, current_geo, effective_room, x, z)
    if (not leave_geo_ok and on_ground_storey
            and (not fenced(current_loc) or at_gate(current_loc, x, z))):
        doors = ((current_geo.get("doors") or [])
                 if isinstance(current_geo, dict) else [])
        if any(at_door(d, x, z)
               or (here is not None and segment_crosses_door(
                   d, here["x"], here["z"], x, z))
               for d in doors):
            leave_geo_ok, leave_geo_reason = True, ""
    if not leave_geo_ok:
        logger.info("pos refused (leave): %s out of %s from room %r "
                    "at %.2f,%.2f", avatar, current_id, current_room,
                    x, z)
        r.refuse(403, leave_geo_reason or "leave_blocked",
                 t("You cannot leave here — use a door or a gate.", lang))
    # ``rules.check_leave`` — the RULE side of leaving, and the one
    # every other movement path in this world asks: ``/play/travel``
    # before it sets off, the travel ticker at the arrival, the
    # SetLocation skill, the scheduler, and the grid step that used to
    # sit here. Geometry alone is not the gate: a ``confine`` or
    # danger rule that holds the avatar in place must hold it when it
    # WALKS out too, or the movement channel quietly undoes what
    # ``/play/notices`` is telling the player at that very moment.
    from app.models.rules import check_followers_leave, check_leave
    leave_ok, leave_reason = check_leave(avatar,
                                         target_location_id=derived_id)
    if leave_ok:
        # Stepping out drags the party along — a confined follower
        # holds it at the boundary like the avatar's own rule would.
        leave_ok, leave_reason = check_followers_leave(
            avatar, target_location_id=derived_id)
    if not leave_ok:
        logger.info("pos refused (leave rule): %s out of %s: %s",
                    avatar, current_id, leave_reason)
        r.refuse(403, "block_leave", leave_reason)


def _check_enter(r: _Report) -> None:
    """Into another location: through a gate or a door, and its conditions and rules let the avatar in."""
    from app.core.boundary_entry import may_enter
    from app.core.i18n import t
    from app.core.worldmap_payload import conditions_pass, location_entry_geometry
    avatar, lang, x, z, derived, derived_id = r.avatar, r.lang, r.x, r.z, r.derived, r.derived_id
    enter_geo_ok, enter_geo_reason, entry_room = may_enter(
        derived, location_entry_geometry(derived_id), x, z)
    if not enter_geo_ok:
        logger.info("pos refused (%s): %s into %s at %.2f,%.2f",
                    enter_geo_reason, avatar, derived_id, x, z)
        msg = (t("The fence has no gate here.", lang)
               if enter_geo_reason == "no_opening"
               else t("There is no door here.", lang))
        r.refuse(403, enter_geo_reason, msg)
    if not conditions_pass(derived.get("accessible_when") or [],
                           avatar, derived_id):
        logger.info("pos refused (accessible_when): %s into %s",
                    avatar, derived_id)
        r.refuse(403, "not_accessible",
                 t("This place is not accessible to you.", lang))
    from app.core.danger_system import check_location_access
    enter_ok, enter_reason = check_location_access(avatar, derived)
    if not enter_ok:
        logger.info("pos refused (access rule): %s into %s: %s",
                    avatar, derived_id, enter_reason)
        r.refuse(403, "block_enter", enter_reason)
    r.entry_room = entry_room


def _check_slope(r: _Report) -> None:
    """The slope of the ground at the point."""
    from app.core.i18n import t
    avatar, lang, x, z = r.avatar, r.lang, r.x, r.z
    here, walk_dir, current_id, derived_id = r.here, r.walk_dir, r.current_id, r.derived_id
    # THE GROUND PUSHES BACK — AT THE POINT (E8 task 1, narrowed by plan E4
    # decision 4). Height is a RULE: a slope too steep refuses the report, on
    # the ONE baked world relief. Only the reported POINT is judged: the ground
    # under it against the ground ``_POS_SLOPE_PROBE_M`` back along the walking
    # direction — two lookups, through the ``relief`` module so a smoke can
    # replace the ground. The walking direction is the report's ``dir``; a
    # report without one falls back to the chord from the last point, but only
    # up to ``_POS_SLOPE_CHORD_MAX_M`` — a longer chord is not the step (a
    # zigzag up a flank would be judged on the fall line), so it is not probed. Measuring between the last report and this one (the
    # gate before E4) was a WAY gate, and at one report every 2 s over several
    # metres it said nothing about the ground under the figure.
    #
    # ONLY OUT IN THE WILDERNESS, at both ends: inside a footprint the navmesh
    # decides, like the terrain gate's "footprint wins" — and no stand height
    # or second containment search is needed. Without a previous point (a
    # fresh character) there is no direction, and a report that did not move
    # (a pure turn) has none either: no probe in both cases. It sits AFTER the
    # transition gate as before, which leaves wilderness → wilderness the only
    # case it sees.
    if here is not None and not current_id and not derived_id:
        dx, dz = x - here["x"], z - here["z"]
        dist = math.hypot(dx, dz)
        if walk_dir is not None:
            ux, uz = math.sin(walk_dir), math.cos(walk_dir)
        elif dist <= _POS_SLOPE_CHORD_MAX_M:
            ux, uz = (dx / dist, dz / dist) if dist > 0.0 else (0.0, 0.0)
        else:
            ux = uz = 0.0
        if dist > 0.0 and (ux or uz):
            px = x - _POS_SLOPE_PROBE_M * ux
            pz = z - _POS_SLOPE_PROBE_M * uz
            dh = _relief.ground_at(x, z) - _relief.ground_at(px, pz)
            max_step = _relief.get_max_step_height_m()
            if _relief.slope_blocks(dh, _POS_SLOPE_PROBE_M, max_step,
                                    _relief.get_max_slope_deg()):
                # NAME THE OBSTACLE (the B1 lesson). Over the full probe metre
                # (= relief.STEP_DISTANCE_M) only the slope limit can fire, so
                # the sentence is always the slope one.
                logger.info("pos refused (too steep): %s at %.2f,%.2f "
                            "dh %.2f m over %.2f m", avatar, x, z, dh,
                            _POS_SLOPE_PROBE_M)
                r.refuse(409, "too_steep",
                         t("That slope is too steep to climb.", lang))


def _commit(r: _Report) -> Dict[str, Any]:
    """Write the accepted point, its report stamp and the entered room."""
    from app.models.character import save_character_current_room, set_character_pos
    avatar, x, z, yaw, session, seq = r.avatar, r.x, r.z, r.yaw, r.session, r.seq
    from contextlib import nullcontext
    from app.core import prop_action_engine as _engine
    with (_engine.quiet_report() if r.mode == "quiet" else nullcontext()):
        written = set_character_pos(avatar, x, z,
                                    origin=(session, seq) if session is not None else None, yaw=yaw)
    # THE REPORT STAMP (plan E4, Task 6): only for an accepted, written point,
    # on the TECHNICAL clock — the motion clock stands in a frozen world
    # (decision 10). The world-map row hands it to the other clients.
    from app.core import avatar_reports
    avatar_reports.note(avatar, written["pos"], r.reason, time.monotonic())
    if r.entry_room:
        # No server stand point (plan E4, decision 5b): the reported point is
        # already judged, and ``stand_up`` would move it to a point without
        # origin right after this acceptance.
        save_character_current_room(avatar, r.entry_room, stand=False)
    return written


def _after_accept(r: _Report, written: Dict[str, Any]) -> None:
    """What an accepted point brings along: the party, discovery, exploration, NPC slots, waking up."""
    from app.models.character import is_character_sleeping, KEEP_YAW, set_is_sleeping
    avatar, x, z, yaw, walk_dir = r.avatar, r.x, r.z, r.yaw, r.walk_dir
    reason, derived_id, _locs, _areas = r.reason, r.derived_id, r.locations, r.areas
    # A PARTY LEADER'S REPORT WALKS ITS FREE FOLLOWERS (plan E7 Task 7,
    # decision 7): the accepted point goes onto the leader's trail and the
    # followers onto their formation slots behind it (a ``stop`` settles them).
    # Outside every profile lock of the avatar — each follower write takes its
    # own — but INSIDE ``pos_lock(avatar)``: the leader's reports stay
    # serialized, two threads never write the same followers out of order (a
    # report arriving meanwhile is ``superseded`` and sent again). Lock order
    # avatar_state -> character_profile(<follower>). The heading is the
    # report's walking direction, else its facing — unit vector (sin, cos) in
    # world x/z. A failure is logged, never answered: the leader's report
    # stands accepted.
    try:
        from app.core import party_trail
        _ang = walk_dir if walk_dir is not None else (yaw if yaw is not KEEP_YAW else None)
        party_trail.note_report(
            avatar, written["pos"]["x"], written["pos"]["z"], reason, derived_id,
            heading=(math.sin(_ang), math.cos(_ang)) if _ang is not None else None,
            locations=_locs)
    except Exception as e:  # noqa: BLE001
        logger.warning("party trail of %s failed: %s", avatar, e)
    # DISCOVERY BY SIGHT (E6): walking past a place reveals it, the same rule
    # the travel ticker applies to everybody else. AFTER the gates on purpose
    # — a refused report moved nobody and must reveal nothing, and every
    # refusal leaves ``judge_report`` in a stage before this one. The avatar
    # gets it here rather than from the ticker alone so the map fills in at
    # walking pace instead of at tick pace. It reuses the snapshot the
    # transition gate already read (``r.locations``, set by ``_locate``).
    try:
        from app.core.discovery import discover_in_range
        discover_in_range(avatar, x, z, locations=_locs)
    except Exception as e:
        logger.debug("sight discovery failed for %s: %s", avatar, e)
    # THE EXPLORATION MEMORY (2026-08-16), for the same reason and at the same
    # place: an ACCEPTED point is where the avatar really stood, and that is
    # what the overview veil spares from now on. It costs nothing per report —
    # `mark_explored` returns without a query while the figure stays inside the
    # cell it was last marked in (see app/core/exploration.py).
    from app.core.exploration import mark_explored
    mark_explored(avatar, x, z)
    # NPC SLOTS BY APPROACH (plan-npc-auto-spawn.md § 2), at the same place
    # and for the same reason: an accepted point is where the avatar really
    # is, and coming near a place is what makes it fill its NPC slots. What
    # runs HERE is only the cheap half — distance against the `_locs` snapshot
    # this report already read, plus a per-location GAME-time cooldown; the
    # counting and every LLM turn happen in the queued job it submits. It
    # swallows its own errors: no walker is ever refused over an NPC.
    from app.core.npc_spawn import consider_point
    consider_point(avatar, x, z, locations=_locs, areas=_areas)
    # Walking is player-driven movement, and that is the clearest wake signal
    # there is — the same rule ``/play/enter-room`` and ``/play/travel`` apply
    # (a sleeping avatar must not walk a road in its sleep). It sits AFTER the
    # gates on purpose: a refused report moved nobody, so it wakes nobody.
    if is_character_sleeping(avatar):
        set_is_sleeping(avatar, False)
        logger.info("pos: %s woke up by walking", avatar)


def _note_accepted(r: _Report) -> None:
    """The baselines the next report is measured against."""
    avatar, session, seq, t_ms = r.avatar, r.session, r.seq, r.t_ms
    _pos_report_at[avatar] = r.now
    # The client baseline follows the accepted report — or is DROPPED when
    # this one came without a stamp, so a stamped and an unstamped client on
    # the same avatar never measure against each other's clock.
    if session is not None:
        _pos_client_at[avatar] = (session, seq, t_ms)
        _pos_session_seq[avatar] = seq
    else:
        _pos_client_at.pop(avatar, None)
