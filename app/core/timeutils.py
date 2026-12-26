"""Central time helpers — system clock AND game clock.

**Two clocks, and the border between them is the TYPE** (plan-game-calendar.md
§1). Never call ``datetime.now()``/``time.time()`` in game logic directly:

- ``datetime`` = SYSTEM time. ``utc_now()`` / ``utc_now_iso()`` /
  ``parse_iso()`` for everything technical: persisted timestamps
  (chat/memories/state history), ordering, cooldowns, queue timing, logs.
  ``local_now()`` / ``to_local()`` / ``to_world_tz()`` render such a stamp in
  the configured display timezone — that is *display of system time only*.
- :class:`~app.core.game_time.GameTime` = GAME time. ``game_time()`` for
  everything the game world "sees": time of day in prompts, day/night
  backgrounds, narration clock, night/day rules, in-world durations
  (conditions, state-flag lifecycle, hourly stat ticks).

The game clock has **no timezone** — the world calendar knows seasons and
days, not zones, so there is no game-time counterpart to ``to_world_tz``.

The game clock is anchored to the system clock and persisted in ``world_kv``
(``anchor_real`` = ISO system stamp, ``anchor_game`` = CANONICAL GameTime
string, ``factor``):

    game_time() = anchor_game + (utc_now() − anchor_real) × factor

``factor`` ≥ 0 lets game time run x-times as fast as system time. The world
freeze stops the game clock (``on_freeze_change``); the sleep mode does not.

Movement does NOT run on the game clock: journeys, party followers, approaches
and prop-action entry clips walk in REAL time on the MOTION clock
(``motion_time()`` / ``motion_rate()``) — real seconds the world has run
unfrozen, untouched by the factor and by time jumps, stopped by the freeze.

Server stores/sends timezone-aware UTC ISO strings (``…+00:00``) for system
stamps; the clients render them in the configured display timezone
(``display_timezone_name``) and clock format (``display_time_format``), both
carried in the ``/world/game-time`` payload. Works regardless of the server's
own timezone.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from app.core.game_time import (EPOCH, GameDuration, GameTime,
                                calendar_to_dict, display_time_format)
from app.core.log import get_logger, swallowed

logger = get_logger("timeutils")


def utc_now() -> datetime:
    """Current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def utc_now_iso(timespec: str = "seconds") -> str:
    """Current UTC time as an ISO string with a +00:00 offset."""
    return datetime.now(timezone.utc).isoformat(timespec=timespec)


# Zone names already reported as unusable — the warning below is once per name,
# not once per formatted stamp.
_tz_warned: set = set()

def _world_tz():
    """Configured display timezone (``server.timezone``, IANA name).

    Drives how SYSTEM stamps are *displayed* — never storage (which stays UTC)
    and never game time (a ``GameTime`` has no zone at all). Falls back to UTC
    when unset or unknown."""
    name = ""
    try:
        from app.core import config
        name = (config.get("server.timezone") or "").strip()
        if not name:
            return timezone.utc
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception as exc:
        # An unknown zone name used to fail silently: every system stamp then
        # read as UTC with nothing in the log to explain why.
        if name and name not in _tz_warned:
            _tz_warned.add(name)
            logger.warning("server.timezone %r is not a usable IANA zone (%s) — "
                           "showing system stamps in UTC", name, exc)
        return timezone.utc


def clock_body_attrs() -> str:
    """``data-`` attributes for the ``<body>`` of a server-rendered admin page.

    The page's ``static/admin/clock-format.js`` reads the clock format and the
    display timezone from here instead of fetching them, so the first rendered
    row already carries the configured shape."""
    from html import escape
    return (f'data-clock-format="{escape(display_time_format(), quote=True)}" '
            f'data-clock-timezone="{escape(display_timezone_name(), quote=True)}"')


def display_timezone_name() -> str:
    """IANA name of the display timezone, or ``"UTC"``. Handed to the clients so
    they format SYSTEM stamps in the configured zone instead of the browser's."""
    return getattr(_world_tz(), "key", None) or "UTC"


# ``display_time_format`` lives next to the clock it formats (game_time.py) and
# is re-exported here, because "the configured display settings" is what callers
# look for in this module.


def local_now() -> datetime:
    """Current SYSTEM time in the configured display timezone (aware). For
    real-world day boundaries and log display. Storage keeps using
    ``utc_now()``. The in-game clock is ``game_time()`` — a ``GameTime``,
    which has no timezone at all."""
    return datetime.now(timezone.utc).astimezone(_world_tz())


def to_local(dt: datetime) -> datetime:
    """UTC (or any aware) stamp → configured world timezone."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_world_tz())


def parse_iso(s: str) -> datetime:
    """ISO string -> timezone-aware datetime.

    Naive legacy data is interpreted as UTC (migration path: old timestamps were
    effectively UTC because the server ran on UTC). This is the key guard against
    "can't compare offset-naive and offset-aware" TypeErrors: every parsed stamp
    becomes aware before it is compared.
    """
    dt = datetime.fromisoformat(s)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def to_world_tz(iso_or_dt) -> datetime:
    """ISO string or aware datetime → the configured display timezone (aware).

    SYSTEM stamps only — game time is a ``GameTime`` and has no timezone."""
    dt = parse_iso(iso_or_dt) if isinstance(iso_or_dt, str) else iso_or_dt
    return dt.astimezone(_world_tz())


# ═══════════════════════════════════════════════════════════════════════════
# Game clock — anchored to the system clock, persisted in world_kv
# ═══════════════════════════════════════════════════════════════════════════

_KEY_ANCHOR_REAL = "game_time.anchor_real"
_KEY_ANCHOR_GAME = "game_time.anchor_game"
_KEY_FACTOR = "game_time.factor"
# Which freeze state the stored anchors were written FOR ("1"/"0"). The live
# flag (``is_world_frozen()``) alone cannot tell ``on_freeze_change`` whether a
# freeze/unfreeze actually changed anything, because it is persisted BEFORE the
# hook runs — so a repeated freeze would re-anchor a second time and move the
# game clock. This marker is the anchors' own record of their state.
_KEY_ANCHORS_FROZEN = "game_time.anchors_frozen"

# In-process cache of the anchors (single-process server). Invalidated by the
# setters below and by on_freeze_change; loaded lazily from world_kv.
_game_cache: Dict[str, Any] = {}


def _live_freeze(anchors_frozen: Optional[bool]) -> tuple[bool, bool]:
    """``(frozen, readable)``: the live world flag. Unreadable, it is the state the anchors were written for, and the
    caller caches nothing: a clock that took the error for "unfrozen" would run on in a frozen world."""
    from app.models.world import is_world_frozen
    try:
        return bool(is_world_frozen(strict=True)), True
    except Exception:
        swallowed(logger, "timeutils._live_freeze")
        return bool(anchors_frozen), False


def _load_game_anchors(*, strict: bool = False) -> Dict[str, Any]:
    """Anchors + factor + frozen from world_kv (cached).

    ``anchor_game`` is persisted as a CANONICAL GameTime string. A stored
    value in any other shape (a legacy ISO datetime, or garbage) is NOT
    guessed at: the boot migration (``game_calendar_migration``) converts it
    once, so seeing a non-canonical value here means the migration has not
    run (or failed). We log that loudly and fall back to the epoch with
    factor 1.0 WITHOUT caching, so the next call retries.

    ``frozen`` is the LIVE world flag. ``anchors_frozen`` is what the stored
    anchors were written for (``None`` = never recorded, i.e. anchors from
    before this marker existed).
    """
    global _game_cache
    if _game_cache.get("loaded") and (not strict or _game_cache.get("strict", False)):
        return _game_cache
    anchor_real = utc_now()
    anchor_game = EPOCH
    factor = 1.0
    frozen = False
    anchors_frozen = None
    try:
        from app.models.world import get_world_setting
        read_options = {"strict": True} if strict else {}
        raw_real = get_world_setting(_KEY_ANCHOR_REAL, "", **read_options)
        raw_game = get_world_setting(_KEY_ANCHOR_GAME, "", **read_options)
        raw_factor = get_world_setting(_KEY_FACTOR, "", **read_options)
        raw_anchors_frozen = get_world_setting(_KEY_ANCHORS_FROZEN, "", **read_options)
        if raw_anchors_frozen:
            anchors_frozen = raw_anchors_frozen == "1"
        if raw_factor:
            factor = max(0.0, float(raw_factor))
        frozen, readable = _live_freeze(anchors_frozen)
        if strict and not readable:
            raise RuntimeError("the freeze state of the world could not be read")
        source = (raw_real, raw_game, raw_factor, raw_anchors_frozen, frozen)
        if raw_game:
            if not GameTime.is_canonical(raw_game):
                if strict:
                    raise ValueError(f"Game clock anchor is not canonical: {raw_game!r}")
                logger.error(
                    "game clock anchor %r is not a canonical GameTime string "
                    "— the boot migration has not converted it; falling back "
                    "to the epoch", raw_game)
                return {"anchor_real": utc_now(), "anchor_game": EPOCH,
                        "factor": 1.0, "frozen": frozen,
                        "anchors_frozen": anchors_frozen, "loaded": False}
            anchor_game = GameTime.parse(raw_game)
            # A missing real anchor means "the world time starts counting
            # now" — never silently discard the game anchor over it.
            if raw_real:
                anchor_real = parse_iso(raw_real)
    except Exception:
        if strict:
            raise
        # DB not ready (early boot) — start at the epoch, do not cache so the
        # next call retries.
        return {"anchor_real": anchor_real, "anchor_game": anchor_game,
                "factor": factor, "frozen": frozen,
                "anchors_frozen": anchors_frozen, "loaded": False}
    if not readable:
        return {"anchor_real": anchor_real, "anchor_game": anchor_game,
                "factor": factor, "frozen": frozen,
                "anchors_frozen": anchors_frozen, "loaded": False}
    if strict and _game_cache.get("loaded") and _game_cache.get("source") == source:
        # Validating an unchanged default clock must not restart its elapsed time.
        _game_cache["strict"] = True
        return _game_cache
    _game_cache = {"anchor_real": anchor_real, "anchor_game": anchor_game,
                   "factor": factor, "frozen": frozen,
                   "anchors_frozen": anchors_frozen, "loaded": True,
                   "strict": strict, "source": source}
    return _game_cache


def _persist_game_anchors(anchor_real: datetime, anchor_game: GameTime,
                          factor: float, frozen: bool) -> None:
    """Write the anchors plus the freeze state they belong to."""
    from app.models.world import set_world_setting
    set_world_setting(_KEY_ANCHOR_REAL, anchor_real.isoformat())
    set_world_setting(_KEY_ANCHOR_GAME, anchor_game.canonical())
    set_world_setting(_KEY_FACTOR, repr(float(factor)))
    set_world_setting(_KEY_ANCHORS_FROZEN, "1" if frozen else "0")
    _game_cache.clear()


# The game clock stands still while the server is stopped. The anchor formula
# alone would count a stop as running time (a server down for 8.6 real days
# came back 8.6 game days later and every game-time TTL fired at once), so the
# running server stamps a liveness instant and the boot removes the span since.
_KEY_ALIVE_REAL = "game_time.alive_real"
GAME_ALIVE_HEARTBEAT_S = 10


def stamp_game_alive() -> None:
    """Record "the server is running now" for resume_game_clock().

    Written every GAME_ALIVE_HEARTBEAT_S seconds by the server lifespan and
    once at shutdown. After a crash the clock resumes at the last stamp, so at
    most that many real seconds x factor of game time are repeated. Never raises."""
    try:
        from app.models.world import set_world_setting
        set_world_setting(_KEY_ALIVE_REAL, utc_now().isoformat())
    except Exception as e:
        logger.debug("game clock liveness stamp failed: %s", e)


def resume_game_clock() -> float:
    """Take the server's downtime out of the game clock — ONCE, at boot.

    Returns the REAL seconds removed (0.0 when there was nothing to remove).
    The span is "since the last liveness stamp", so the caller stamps right
    after and never calls this again while it runs: a second call would remove
    the time the server has been up since.

    Only the real anchor moves (anchor_real += downtime): right after boot
    game_time() is the game time of the last stamp. Nothing is removed when no
    stamp exists (the first boot with this code), when the world is frozen (a
    frozen clock counts no time) or when the world has no stored anchor yet (it
    must not get one on this path). A stamp older than the real anchor (a time
    jump shortly before a crash) removes only the span since the anchor.

    The MOTION clock is deliberately left alone: it keeps running through a
    stop, and motion_orders.boot shifts the live orders by that downtime."""
    global _game_cache
    _game_cache = {}
    try:
        from app.models.world import get_world_setting
        raw_alive = get_world_setting(_KEY_ALIVE_REAL, "")
        raw_real = get_world_setting(_KEY_ANCHOR_REAL, "")
        raw_game = get_world_setting(_KEY_ANCHOR_GAME, "")
        if not raw_alive or not raw_real or not raw_game:
            return 0.0
        alive = parse_iso(raw_alive)
        a = _load_game_anchors()
    except Exception as e:
        logger.warning("game clock resume skipped: %s", e)
        return 0.0
    if not a.get("loaded") or a["frozen"] or a["anchors_frozen"] is True:
        return 0.0
    now = utc_now()
    anchor_real: datetime = a["anchor_real"]
    factor = a["factor"]  # read before the persist: it clears the cached dict
    downtime = min((now - alive).total_seconds(), (now - anchor_real).total_seconds())
    if downtime <= 0:
        return 0.0
    _persist_game_anchors(anchor_real + timedelta(seconds=downtime), a["anchor_game"], factor, False)
    logger.info("Game clock: %.0f s of server downtime removed (factor %s) — resumes at %s",
                downtime, factor, game_time().canonical())
    return downtime


def _game_elapsed_exact(a) -> float:
    """Exact elapsed GAME seconds since the anchor (0.0 when frozen)."""
    if a["frozen"]:
        return 0.0
    return (utc_now() - a["anchor_real"]).total_seconds() * a["factor"]


def game_time_exact(*, strict: bool = False) -> Tuple[GameTime, float]:
    """Rounded game time and the exact remainder in [-0.5, 0.5] seconds.

    Frozen or factor 0 returns remainder 0.0 without division. This technical
    payload helper describes the clock-read instant; game logic uses game_time.
    """
    a = _load_game_anchors(strict=True) if strict else _load_game_anchors()
    elapsed = _game_elapsed_exact(a)
    seconds = int(round(elapsed))
    base: GameTime = a["anchor_game"]
    gt = (base + GameDuration(seconds)) if seconds >= 0 else base.minus_clamped(GameDuration(-seconds))
    # Clamp the exact instant at the epoch just like the rounded instant.
    exact = max(0.0, base.total_seconds + elapsed)
    return gt, exact - gt.total_seconds


def game_time(*, strict: bool = False) -> GameTime:
    """Current GAME time; strict reads reject failed/malformed clock storage."""
    return (game_time_exact(strict=True) if strict else game_time_exact())[0]


def game_speed_factor() -> float:
    """Current game-clock factor; 0.0 while the world is frozen.

    How many GAME seconds pass per REAL second. Consumers turn game-time
    durations into real-time ones (a frozen world → 0.0 → no conversion).
    MOVEMENT never reads it: walking runs on :func:`motion_time`."""
    a = _load_game_anchors()
    return 0.0 if a["frozen"] else float(a["factor"])


def game_clock_factor() -> float:
    """The CONFIGURED game-clock factor, also while the world is frozen.

    For projections only — "at which pace will the calendar run once it runs"
    (e.g. a journey's displayed arrival, ``travel_engine.journey_eta``). A
    frozen world keeps its factor; :func:`game_speed_factor` reports 0.0 then.
    """
    return float(_load_game_anchors()["factor"])


# ═══════════════════════════════════════════════════════════════════════════
# Motion clock — the real seconds the world has been RUNNING
# ═══════════════════════════════════════════════════════════════════════════
#
# Everything that MOVES in the 3D world (journeys, party followers, in-room
# approaches, prop-action entry clips) runs in REAL time, whatever the game
# clock's factor is (user decision 2026-11-05; plan-bewegung-echtzeit.md). The
# one thing the world-wide pause still does to it is stop it: a frozen world
# freezes every walker. So movement needs a clock of its own:
#
#     motion_time() = anchor_s + (utc_now() − anchor_real)    (running)
#     motion_time() = anchor_s                                (frozen)
#
# It is a TECHNICAL clock (float seconds, no calendar, never shown): a factor
# change (``set_game_factor``) and a time jump (``set_game_time``) leave it
# untouched, so a running journey never jumps with either. Only the freeze
# hook re-anchors it, guarded by its own persisted marker exactly like the game
# clock (``on_freeze_change``). Without stored anchors it counts from a fixed
# epoch — no write on a read path, and the value is the same in every process.

_KEY_MOTION_ANCHOR_REAL = "motion_clock.anchor_real"
_KEY_MOTION_ANCHOR_S = "motion_clock.anchor_s"
_KEY_MOTION_ANCHORS_FROZEN = "motion_clock.anchors_frozen"
_MOTION_EPOCH_REAL = datetime(2026, 1, 1, tzinfo=timezone.utc)

_motion_cache: Dict[str, Any] = {}


def _load_motion_anchors() -> Dict[str, Any]:
    """Motion anchors + the live freeze flag from world_kv (cached).

    Unreadable storage (early boot) answers the epoch defaults WITHOUT caching,
    so the next call retries."""
    global _motion_cache
    if _motion_cache.get("loaded"):
        return _motion_cache
    anchor_real, anchor_s, frozen, anchors_frozen = _MOTION_EPOCH_REAL, 0.0, False, None
    try:
        from app.models.world import get_world_setting
        raw_real = get_world_setting(_KEY_MOTION_ANCHOR_REAL, "")
        raw_s = get_world_setting(_KEY_MOTION_ANCHOR_S, "")
        raw_frozen = get_world_setting(_KEY_MOTION_ANCHORS_FROZEN, "")
        if raw_frozen:
            anchors_frozen = raw_frozen == "1"
        frozen, readable = _live_freeze(anchors_frozen)
        if raw_real:
            anchor_real = parse_iso(raw_real)
        if raw_s:
            anchor_s = float(raw_s)
    except Exception:
        return {"anchor_real": anchor_real, "anchor_s": anchor_s, "frozen": frozen,
                "anchors_frozen": anchors_frozen, "loaded": False}
    loaded = {"anchor_real": anchor_real, "anchor_s": anchor_s, "frozen": frozen,
              "anchors_frozen": anchors_frozen, "loaded": readable}
    if readable:
        _motion_cache = loaded
    return loaded


def motion_time() -> float:
    """Seconds on the MOTION clock: real seconds the world has run unfrozen.

    The time base of every movement (``travel_engine.journey_state``, the
    prop-action entry clips). Only differences mean anything."""
    a = _load_motion_anchors()
    if a["frozen"]:
        return float(a["anchor_s"])
    return float(a["anchor_s"]) + (utc_now() - a["anchor_real"]).total_seconds()


def motion_rate() -> float:
    """Motion seconds per real second: 1.0 while the world runs, 0.0 frozen."""
    return 0.0 if _load_motion_anchors()["frozen"] else 1.0


def _motion_on_freeze_change(frozen: bool) -> None:
    """Re-anchor the motion clock for a freeze/unfreeze — idempotent.

    The value at the switch is computed from what the STORED anchors were
    written for (the marker), never from the live flag, which is already the
    new one here. A missing marker means "never re-anchored": anchors from the
    epoch defaults that counted as running — unless the world thaws, in which
    case it was frozen all along and the stored ``anchor_s`` is its value."""
    global _motion_cache
    _motion_cache = {}
    a = _load_motion_anchors()
    if a["anchors_frozen"] is not None and bool(a["anchors_frozen"]) == bool(frozen):
        _motion_cache = {}
        return
    from app.models.world import set_world_setting
    now = utc_now()
    value = float(a["anchor_s"])
    if frozen and a["anchors_frozen"] is not True:
        value += (now - a["anchor_real"]).total_seconds()
    set_world_setting(_KEY_MOTION_ANCHOR_REAL, now.isoformat())
    set_world_setting(_KEY_MOTION_ANCHOR_S, repr(value))
    set_world_setting(_KEY_MOTION_ANCHORS_FROZEN, "1" if frozen else "0")
    _motion_cache = {}


def set_game_time(when: GameTime) -> None:
    """Re-anchor the game clock to ``when`` (time jumps, factor unchanged).

    Strictly typed: a ``datetime`` or a string is rejected instead of being
    parsed. Callers hold world time, and world time is a ``GameTime``."""
    if not isinstance(when, GameTime):
        raise TypeError(
            f"set_game_time expects a GameTime, got {type(when).__name__} "
            f"({when!r}) — game time is not a datetime/ISO string")
    a = _load_game_anchors()
    _persist_game_anchors(utc_now(), when, a["factor"], bool(a["frozen"]))


def set_game_factor(factor: float) -> None:
    """Change the tick factor. Re-anchors at the current game time first so
    the clock is continuous (no jump)."""
    factor = max(0.0, float(factor))
    current = game_time()
    a = _load_game_anchors()
    _persist_game_anchors(utc_now(), current, factor, bool(a["frozen"]))


def on_freeze_change(frozen: bool) -> None:
    """World-freeze hook: freeze stops the game clock, unfreeze resumes it.

    Called by ``set_world_frozen`` AFTER the flag is persisted. Freeze
    re-anchors at the current game time (so ``game_time()`` returns the frozen
    anchor); unfreeze re-anchors the real side so no frozen span is counted.

    Idempotent: re-anchoring twice for the SAME state moves the game clock
    (a second freeze would add the frozen real span, a second unfreeze would
    subtract the span since the unfreeze). Two admin tabs, a browser back or a
    repeated POST are enough to trigger that, so a call that does not change
    the state is a no-op. The live flag cannot answer "did it change?" — it is
    already the new value here — hence the persisted ``anchors_frozen``
    marker. ``None`` means the marker predates this guard: then we re-anchor
    as before (and the marker exists from that moment on).

    The MOTION clock (:func:`motion_time`) stops and resumes with it, under
    its own marker."""
    try:
        _motion_on_freeze_change(frozen)
    except Exception as e:
        logger.warning("motion clock freeze hook failed: %s", e)
    a = _load_game_anchors()
    if a["anchors_frozen"] is not None and bool(a["anchors_frozen"]) == bool(frozen):
        return
    if frozen:
        # Compute the game time BEFORE the flag flip took effect in our cache:
        # anchors are still the running ones here.
        elapsed = (utc_now() - a["anchor_real"]).total_seconds() * a["factor"]
        seconds = int(round(elapsed))
        anchor_game: GameTime = a["anchor_game"]
        frozen_at = (anchor_game + GameDuration(seconds) if seconds >= 0
                     else anchor_game.minus_clamped(GameDuration(-seconds)))
        _persist_game_anchors(utc_now(), frozen_at, a["factor"], True)
    else:
        _persist_game_anchors(utc_now(), a["anchor_game"], a["factor"], False)


def get_game_clock_info(lang: str = "en") -> Dict[str, Any]:
    """Clock info for the API/UI: system now, the world instant (fully
    rendered — clients never compute), anchors, factor, freeze, calendar."""
    a = _load_game_anchors()
    anchor_game: GameTime = a["anchor_game"]
    return {
        "system_now": utc_now_iso(),
        "game": game_time().to_dict(lang),
        "anchor_real": a["anchor_real"].isoformat(timespec="seconds"),
        "anchor_game": anchor_game.canonical(),
        "factor": a["factor"],
        "frozen": bool(a["frozen"]),
        "calendar": calendar_to_dict(lang=lang),
        # Display settings — the clients format both clocks with these. The
        # zone applies to `system_now` only; game time has none.
        "time_format": display_time_format(),
        "timezone": display_timezone_name(),
    }


def invalidate_game_clock_cache() -> None:
    """Drops the in-process anchor caches of the game AND the motion clock
    (next read reloads from world_kv)."""
    _game_cache.clear()
    _motion_cache.clear()


# ═══════════════════════════════════════════════════════════════════════════
# Back-projection — SYSTEM stamp ↔ GAME day
# ═══════════════════════════════════════════════════════════════════════════
#
# Clock mathematics, so it lives next to the clock. Both directions run the
# CURRENT rate backwards/forwards; they are for GROUPING and MIGRATING rows
# that were stamped in system time, never for durations and never for stamps
# that get persisted as game time.


def _start_of_day_key(day_key: str) -> Optional[GameTime]:
    """Start of the game day named by a ``day_key`` (``Y0002-D109``), or None."""
    if not isinstance(day_key, str) or not day_key.strip():
        return None
    try:
        return GameTime.parse(f"{day_key.strip()}T00:00:00")
    except ValueError:
        return None


def game_time_at(when: Any) -> Optional[GameTime]:
    """The GAME time a SYSTEM stamp belongs to, or ``None`` if unusable.

    The world keeps no clock history — only the current anchor (game time,
    real time, factor) exists. A past system stamp is therefore placed by
    running the CURRENT rate backwards::

        game_at(t) = game_time() − (utc_now() − t) × factor

    That is exact as long as anchor and factor have not moved since ``t`` and
    the world was not frozen in between — the very assumption ``game_time()``
    already makes for the present. Its ONLY jobs are to sort SYSTEM-stamped
    rows (scenes, chat messages, memories) into game days and to backfill a
    game stamp during a migration: never for durations, never for a stamp that
    is then persisted as the authoritative game time of a NEW row (those call
    ``game_time()``). Stamps that project before the world epoch clamp to it.
    """
    if isinstance(when, datetime):
        dt = when
    elif isinstance(when, str) and when.strip():
        try:
            dt = parse_iso(when.strip())
        except (ValueError, TypeError):
            return None
    else:
        return None
    factor = game_speed_factor()
    if factor <= 0:
        factor = 1.0
    behind = (utc_now() - dt).total_seconds() * factor
    if behind <= 0:
        return game_time() + GameDuration.of(seconds=-behind)
    return game_time().minus_clamped(GameDuration.of(seconds=behind))


def system_window_of_game_day(day_key: str) -> Optional[Tuple[str, str]]:
    """SYSTEM window ``(start_iso, end_iso)`` covering one game day.

    The inverse of :func:`game_time_at`, with the same caveat, for the one job
    that needs it: selecting SYSTEM-stamped rows (``chat_messages.ts``,
    ``mood_history.ts``, ``state_history.ts``) that belong to a given game
    day. ``start`` inclusive, ``end`` exclusive.
    """
    start = _start_of_day_key(day_key)
    if start is None:
        return None
    factor = game_speed_factor()
    if factor <= 0:
        factor = 1.0
    now, now_game = utc_now(), game_time()

    def _real(point: GameTime) -> str:
        ahead = (now_game - point).total_seconds / factor
        return (now - timedelta(seconds=ahead)).isoformat()

    return _real(start), _real(start.next_day_start())
