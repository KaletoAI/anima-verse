"""Central image routing — per render occasion ONE ordered backend chain.

The chain of an occasion = the character's own backend match (position 0,
character-scoped occasions only, when set) + ``image_generation.routing
[<occasion>]`` (positions 1..n). Resolution runs BEFORE the prompt is built:
the first entry that names a backend that fits the occasion, is enabled, is
not switched off for the character and is available right now wins; inside
one glob the cheapest (``BackendPool.pick_lowest_cost``). An EMPTY chain takes
the cheapest available backend of the occasion's kind (position None, no
fallback), except rig occasions, which require a configured mesh2rig chain
and raise NoRouteError when empty; a configured chain with nothing usable raises ``NoRouteError`` —
never a silent slide onto the cheapest (possibly paid) backend.

The INTENDED entry (``intended_entry``) is the first chain entry that is not
skipped for a CONFIGURATION reason (``CONFIG_SKIP_STATUSES``: matches no
backend, wrong kind, backend disabled, switched off for the character). A
render is a fallback — and gets ``fallback_from`` in its meta — only when it
ran behind that entry, i.e. a RUNTIME failure (cooldown / offline / a failed
attempt in this call) skipped it. A typo or a wrong-kind entry in front of
the chain is configuration the admin overview shows, never a fallback.
``intended_spec_for`` applies the configuration filters alone (availability
ignored), so a cooldown never changes the intended spec.

Spec: development_instructions/plan-image-routing.md § 3 (+ review notes and
the binding coordinator decision 2).
``explain_image_routing`` never probes (it reads the cached availability and
the cooldowns); only a real render probes the intended entry's candidates once.
"""
import contextlib
import contextvars
import fnmatch
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

from app.core.log import get_logger
from app.imagegen import probes
from app.imagegen.occasions import (backend_fits, catalog_payload, get_occasion,
                                    requires_chain)

logger = get_logger("image_routing")

ROUTE_META_KEYS = ("routing", "fallback_from", "overflow_from", "passed_over")
MAX_OVERFLOWS = 2

STATUS_OK = "ok"
STATUS_COOLDOWN = "cooldown"
STATUS_UNAVAILABLE = "unavailable"
STATUS_DISABLED = "disabled"
STATUS_WRONG_KIND = "wrong_kind"
STATUS_NO_MATCH = "no_match"

STATUS_TEXT: Dict[str, str] = {
    STATUS_OK: "ok",
    STATUS_COOLDOWN: "cooling down",
    STATUS_UNAVAILABLE: "offline",
    STATUS_DISABLED: "backend disabled",
    STATUS_WRONG_KIND: "wrong kind of backend",
    STATUS_NO_MATCH: "matches no backend",
}

# Statuses that skip an entry for a CONFIGURATION reason — such an entry is
# never the intended one and never marks a render as a fallback.
CONFIG_SKIP_STATUSES = frozenset({STATUS_NO_MATCH, STATUS_WRONG_KIND, STATUS_DISABLED})


class NoRouteError(RuntimeError):
    """A configured chain has no usable entry right now (or the empty chain
    finds no backend of the occasion's kind). Carries the evaluated chain."""

    def __init__(self, occasion: str, chain: List[Dict[str, Any]]):
        self.occasion = occasion
        self.chain = list(chain)
        if self.chain:
            detail = ", ".join(f"{row['spec']} ({STATUS_TEXT.get(row['status'], row['status'])})"
                               for row in self.chain)
        elif requires_chain(occasion):
            detail = "chain is empty; configure it in /admin/settings → Media Generation → Routing"
        else:
            detail = "no backend of this kind is available"
        super().__init__(f"no backend available for {occasion}: {detail}")


def _public_reason(reason: Any) -> str:
    """A failure reason fit for a sidecar, which an export carries along: first line, no address and no path."""
    line = (str(reason).strip().splitlines() or [""])[0]
    return re.sub(r"\w+://\S+|(?<![\w.])/\S*/\S+|\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?", "…", line)[:200]


@dataclass
class Route:
    """The resolved backend of one render.

    ``intended_spec`` / ``first_position`` describe the INTENDED entry
    (``intended_entry``: the first chain entry not skipped for a
    configuration reason); both are "" / None for an empty chain.
    ``is_fallback`` is True only when the render runs behind that entry."""
    occasion: str
    backend: Any                       # ImageBackend
    position: Optional[int]            # 0 = character, 1..n = rule, None = empty chain
    spec: str
    intended_spec: str
    first_position: Optional[int]
    chain: List[Dict[str, Any]] = field(default_factory=list)

    overflow_from: str = ""
    overflow_waited_s: float = 0.0
    fallback_position: Optional[int] = None
    # Gate-retry attempt (``retry_attempt``): the attempt number and the chain
    # position it was aimed at. The aimed entry is the intended one for this
    # render, so landing there is no fallback.
    attempt: int = 0
    attempt_position: Optional[int] = None
    # Magic Prompt value this render ran with (app/imagegen/magic_prompt.py):
    # None = nothing sent, the hub default applied.
    magic_prompt: Optional[bool] = None
    # Backends this call tried first and why each did not deliver (rejected the input, or failed).
    passed_over: Dict[str, str] = field(default_factory=dict)

    @property
    def is_fallback(self) -> bool:
        position = (self.fallback_position if self.fallback_position is not None
                    else self.position)
        reference = (self.attempt_position if self.attempt_position is not None
                     else self.first_position)
        return (position is not None and reference is not None
                and position != reference)


# Gate-retry attempt of the current render (1 = first try). Set by the retry
# loops of quality-gated steps through ``gate_attempts`` (a single second try
# outside a loop, the view guard's re-render: ``retry_attempt``); read only by
# ``run_routed``. An explicit backend pick never consults it.
_ATTEMPT: contextvars.ContextVar[int] = contextvars.ContextVar("image_route_attempt", default=1)


@contextlib.contextmanager
def retry_attempt(attempt: int):
    """Run the routed renders inside the block as gate-retry ``attempt``
    (1-based): attempt N aims at the N-th entry of the occasion's chain,
    clamped to the last entry — the second try of a gated step runs on the
    SECOND backend of its chain. A single-entry or empty chain is unchanged.
    A loop of attempts uses ``gate_attempts``; this is the single second try
    of a step whose first try ran elsewhere."""
    token = _ATTEMPT.set(max(1, int(attempt or 1)))
    try:
        yield
    finally:
        _ATTEMPT.reset(token)


def current_attempt() -> int:
    return _ATTEMPT.get()


def gate_attempts(n: int) -> Iterator[int]:
    """The attempts of a quality-gated step: yields 1..``n``, the loop body of attempt k running inside
    ``retry_attempt(k)`` — attempt 1 on the chain's first usable entry, attempt 2 on its second (clamped to the last).
    The caller ``break``s when an attempt passes its gate; a raise ends the loop too (a failure is never retried
    here — ``run_routed`` has re-run a dead backend already). Outside the loop body the attempt is back to what it
    was before the loop.

    Nested: a gated step that runs inside an attempt of an outer one (the view guard's re-render of a dressed back
    under ``retry_attempt(2)`` runs the draft loop of ``base_body._dress_view``) continues the outer count — its
    attempt k runs as attempt ``outer + k - 1``. The yielded number stays 1..``n`` (the step's own records and
    files); only the chain entry moves on, so the outer second try never lands back on entry 1."""
    outer = current_attempt()
    for attempt in range(1, max(1, int(n or 1)) + 1):
        token = _ATTEMPT.set(outer + attempt - 1)
        try:
            yield attempt
        finally:
            _ATTEMPT.reset(token)


def attempt_order(n_entries: int, attempt: int) -> List[int]:
    """Chain indices in the order a gate-retry ``attempt`` tries them: the
    aimed index ``min(attempt, n) - 1`` first, then the later entries, then the
    earlier ones walking back toward the first. Attempt 1 = plain chain order."""
    if n_entries <= 0:
        return []
    k = min(max(1, attempt), n_entries) - 1
    return list(range(k, n_entries)) + list(range(k - 1, -1, -1))


def normalize_spec(spec: Any) -> str:
    """One stored chain entry in canonical form: the legacy ``workflow:``
    prefix is rewritten like ``workflow_spec_migration`` does, ``backend:``
    is dropped, whitespace trimmed."""
    from app.core.workflow_spec_migration import strip_legacy_workflow_prefix
    s = strip_legacy_workflow_prefix(spec)
    s = str(s or "").strip()
    if s.lower().startswith("backend:"):
        s = s[len("backend:"):].strip()
    return s


def describe_backend(b: Any) -> Dict[str, Any]:
    """Kind + live state of an instantiated backend (admin datalist, fits)."""
    media = getattr(b, "MEDIA_TYPE", "image") or "image"
    rs = b.runtime_status() if hasattr(b, "runtime_status") else {}
    out: Dict[str, Any] = {
        "name": b.name,
        "media": media,
        "category": (getattr(b, "category", "") or "").lower(),
        "ref_slot_count": int(getattr(b, "ref_slot_count", 0) or 0),
        "image_family": getattr(b, "image_family", "") or "",
        "enabled": bool(getattr(b, "instance_enabled", True)),
        "runtime_status": rs,
    }
    occasions = getattr(b, "ALLOWED_OCCASIONS", None)
    if occasions:
        out["occasions"] = list(occasions)
    return out


def _magic_supported(b: Any) -> Optional[bool]:
    from app.imagegen.magic_prompt import supported
    return supported(b)


def describe_config_backend(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Kind of a config backend; category is normalized like the live backend.

    The rig is a delivery property, so it does not participate in matching.
    """
    from app.imagegen.registry import BACKEND_REGISTRY
    cls = BACKEND_REGISTRY.get(str(entry.get("api_type") or "").strip().lower())
    media = getattr(cls, "MEDIA_TYPE", "image") if cls else "image"
    fixed_cat = getattr(cls, "FIXED_CATEGORY", None) if cls else None
    category = str(fixed_cat or entry.get("category") or "").strip().lower()
    ref = entry.get("ref_slot_count")
    if cls:
        # The same rule the live instance applies (ImageBackend.__init__).
        ref = cls.config_ref_slot_count(category, ref)
    out: Dict[str, Any] = {
        "name": str(entry.get("name") or ""),
        "media": media,
        "category": category,
        "ref_slot_count": int(ref or 0),
        "enabled": entry.get("enabled", True) is not False,
    }
    occasions = getattr(cls, "ALLOWED_OCCASIONS", None) if cls else None
    if occasions:
        out["occasions"] = list(occasions)
    return out


# ── test seams: looked up at call time, replaced in the smokes ───────────

def _rules(occasion: str) -> List[str]:
    from app.core import config
    rules = config.get("image_generation.routing", {}) or {}
    chain = (rules[occasion] if isinstance(rules, dict) and occasion in rules
             else get_occasion(occasion).get("default_chain"))
    return list(chain) if isinstance(chain, list) else []


def _character_spec(occ_def: Dict[str, Any], character: str,
                    spec_overrides: Optional[Dict[str, str]] = None) -> str:
    """The character's own glob for an occasion (position 0). ``spec_overrides``
    = unsaved values of single ``outfit_imagegen`` keys laid over the stored
    record (the character editor's LoRA list follows its draft)."""
    if not character or not occ_def.get("character_scoped"):
        return ""
    try:
        from app.models.character import get_character_profile
        ovr = (get_character_profile(character) or {}).get("outfit_imagegen") or {}
    except Exception:
        return ""
    if not isinstance(ovr, dict):
        return ""
    if spec_overrides:
        ovr = {**ovr, **spec_overrides}
    from app.imagegen.occasions import spec_fields
    for field in spec_fields(occ_def):
        spec = normalize_spec(ovr.get(field))
        if spec:
            return spec
    return ""


# ── resolution ──────────────────────────────────────────────────────────

def _pool(pool: Any = None) -> Any:
    if pool is not None:
        return pool
    from app.imagegen.service import get_image_service
    return get_image_service().pool


def chain_for(occasion: str, character: str = "", *,
              spec_overrides: Optional[Dict[str, str]] = None) -> List[Tuple[str, str, int]]:
    """``[(spec, source, position)]`` — source "character" (position 0) or
    "rule" (1..n). Empty and duplicate entries are dropped."""
    occ = get_occasion(occasion)
    out: List[Tuple[str, str, int]] = []
    cs = _character_spec(occ, character, spec_overrides)
    if cs:
        out.append((cs, "character", 0))
    seen = set()
    pos = 0
    for raw in _rules(occasion):
        s = normalize_spec(raw)
        if not s or s.lower() in seen:
            continue
        seen.add(s.lower())
        pos += 1
        from app.core import config
        rules = config.get("image_generation.routing", {}) or {}
        source = "default" if occ.get("default_chain") and occasion not in rules else "rule"
        out.append((s, source, pos))
    return out


def intended_entry(chain_rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The INTENDED chain row: the first one whose status is not a
    configuration skip (``CONFIG_SKIP_STATUSES``) — so ok / cooldown /
    unavailable, an ``exclude`` hit included. None when every row is a
    configuration skip (or the chain is empty)."""
    for row in chain_rows:
        if row.get("status") not in CONFIG_SKIP_STATUSES:
            return row
    return None


def _prefer_img2img(live: List[Any], has_ref: bool) -> List[Any]:
    if not has_ref:
        return live
    img2img = [b for b in live if (getattr(b, "category", "") or "") == "img2img"]
    return img2img or live


def _config_filter(occasion: str, spec: str, backends: List[Any]
                   ) -> Tuple[Optional[str], List[Any], List[str]]:
    """The CONFIGURATION filters of one chain entry, in order matched ->
    fits -> enabled. Returns ``(skip_status, enabled, names)``:
    ``skip_status`` is one of ``CONFIG_SKIP_STATUSES`` or None when the entry
    passes; ``names`` is every backend name the glob matched."""
    pl = spec.lower()
    matched = [b for b in backends if fnmatch.fnmatch(b.name.lower(), pl)]
    names = [b.name for b in matched]
    if not matched:
        return STATUS_NO_MATCH, [], names
    fitting = [b for b in matched if backend_fits(occasion, describe_backend(b))]
    if not fitting:
        return STATUS_WRONG_KIND, [], names
    enabled = [b for b in fitting if getattr(b, "instance_enabled", True)]
    if not enabled:
        return STATUS_DISABLED, [], names
    return None, enabled, names


def _evaluate(occasion: str, spec: str, backends: List[Any],
              exclude: set,
              has_ref: bool) -> Tuple[str, List[Any], List[str]]:
    """Status of ONE chain entry plus its live candidates and every name the
    glob matched (for the admin page)."""
    skip, allowed, names = _config_filter(occasion, spec, backends)
    if skip is not None:
        return skip, [], names
    live = [b for b in allowed if b.name not in exclude and b.available]
    if not live:
        cooled = any(b.name in exclude or b.in_cooldown() for b in allowed)
        return (STATUS_COOLDOWN if cooled else STATUS_UNAVAILABLE), [], names
    if any(ch in spec for ch in "*?["):
        live = _prefer_img2img(live, has_ref)
    return STATUS_OK, live, names


def intended_spec_for(occasion: str, character: str = "", pool: Any = None) -> str:
    """The spec of the INTENDED chain entry (see ``intended_entry``) from the
    configuration filters alone — availability is ignored, so a cooldown or
    an offline backend never changes it. "" for an empty chain or when every
    entry is a configuration skip. The one source Route, the overview and
    the scene signature agree on."""
    get_occasion(occasion)                       # UnknownOccasionError
    backends = list(_pool(pool).backends)
    rows = []
    for spec, _source, pos in chain_for(occasion, character):
        skip, _enabled_b, _names = _config_filter(occasion, spec, backends)
        # A configuration-passing entry counts as ok here (availability ignored).
        rows.append({"spec": spec, "position": pos, "status": skip or STATUS_OK})
    row = intended_entry(rows)
    return row["spec"] if row else ""


def _cheapest_no_rotation(live: List[Any]) -> Any:
    return sorted(live, key=lambda b: b.effective_cost)[0] if live else None


def intended_backend(occasion: str, character: str = "", pool: Any = None) -> Any:
    """The backend the occasion is MEANT to run on, from the configuration
    filters alone (availability ignored, no rotation turn consumed): the
    cheapest backend of the intended chain entry (``intended_spec_for``), or
    for an empty chain the cheapest fitting enabled backend. None when the
    chain has entries but every one is a configuration skip, when the chain
    is empty on an occasion that requires one, or when nothing fits.
    For fingerprints that depend on a backend's configuration (the HairDeck
    hsig), so a cooldown never changes them."""
    p = _pool(pool)
    backends = list(p.backends)
    spec = intended_spec_for(occasion, character, pool=p)
    if spec:
        skip, allowed, _names = _config_filter(occasion, spec, backends)
        return _cheapest_no_rotation(allowed) if skip is None else None
    if chain_for(occasion, character) or requires_chain(occasion):
        return None
    return _cheapest_no_rotation([b for b in backends
                                  if backend_fits(occasion, describe_backend(b))
                                  and getattr(b, "instance_enabled", True)])


def _empty_chain_pick(occasion: str, backends: List[Any],
                      exclude: set, has_ref: bool, pool: Any, rotate: bool,
                      advance_rotation: bool = True) -> Any:
    if requires_chain(occasion):
        return None
    live = [b for b in backends
            if backend_fits(occasion, describe_backend(b))
            and getattr(b, "instance_enabled", True)
            and b.name not in exclude and b.available]
    live = _prefer_img2img(live, has_ref)
    if not live:
        return None
    if rotate:
        return pool.pick_lowest_cost(live, rotation_key=f"route:{occasion}:*",
                                    advance_rotation=advance_rotation)
    return _cheapest_no_rotation(live)


def resolve_image_route(occasion: str, *, character: str = "",
                        has_ref: bool = False, exclude: Iterable[str] = (),
                        probe: bool = False, pool: Any = None,
                        not_applicable: Optional[Dict[str, str]] = None,
                        advance_rotation: bool = True,
                        attempt: int = 1) -> Route:
    """Resolve the chain of ``occasion`` to ONE backend (see module doc).

    ``attempt`` (gate retry, see ``retry_attempt``): entries are tried in
    ``attempt_order`` — attempt N starts at the N-th entry; availability,
    cooldown and the configuration filters apply exactly as for attempt 1.

    ``exclude``: backend names that already failed in this routed call.
    ``probe``: run ``check_availability`` once on the INTENDED entry's
    candidates — the first entry that passes the configuration filters —
    except the ones in ``exclude`` or in a cooldown, and on every candidate
    nobody has checked yet (a real render does; the overview never does).
    ``advance_rotation=False`` is a non-mutating preflight: choose the next
    equal-cost backend without consuming its round-robin turn."""
    get_occasion(occasion)                       # UnknownOccasionError
    p = _pool(pool)
    rejected = not_applicable or {}
    backends = [b for b in p.backends if b.name not in rejected]
    excl = set(exclude or ())
    entries = chain_for(occasion, character)

    if probe:
        # What nobody has checked yet (right after a start or a settings
        # change) is checked first: an unprobed backend counts as available.
        candidates = ([b for spec, _s, _p in entries
                       for b in _config_filter(occasion, spec, backends)[1]] if entries
                      else [b for b in backends if backend_fits(occasion, describe_backend(b))
                            and getattr(b, "instance_enabled", True)])
        fresh = probes.ensure_checked({id(b): b for b in candidates if b.name not in excl}.values())
        for spec, _source, _pos in entries:
            skip, allowed, _names = _config_filter(occasion, spec, backends)
            if skip is None:
                # A backend that failed in this call or is cooling down is not
                # probed — after a failure the intended entry IS that backend,
                # and every re-entry would wait on a dead endpoint.
                probes.probe([b for b in allowed
                              if b.name not in excl and not b.in_cooldown()
                              and not any(b is f for f in fresh)])
                break

    if not entries:
        b = _empty_chain_pick(occasion, backends, excl, has_ref, p, rotate=True,
                              advance_rotation=advance_rotation)
        if b is None:
            raise NoRouteError(occasion, [])
        return Route(occasion, b, None, "", "", None, [])

    chain: List[Dict[str, Any]] = []
    lives: List[List[Any]] = []
    for spec, source, pos in entries:
        status, live, names = _evaluate(occasion, spec, backends, excl, has_ref)
        row = {"spec": spec, "source": source, "position": pos, "status": status,
               "backend": "", "matches": names}
        if status == STATUS_OK:
            row["backend"] = _cheapest_no_rotation(live).name
        reasons = {n: reason for n, reason in rejected.items()
                   if fnmatch.fnmatch(n.lower(), spec.lower())}
        if reasons:
            row["not_applicable"] = reasons
        chain.append(row)
        lives.append(live)
    # Attempt N counts only entries the configuration lets run (a typo or a
    # wrong-kind entry is no "backend" of the chain).
    usable = [i for i, r in enumerate(chain) if r["status"] not in CONFIG_SKIP_STATUSES]
    order = [usable[j] for j in attempt_order(len(usable), attempt)]
    chosen: Optional[Tuple[Any, int, str]] = None
    for i in order:
        if chain[i]["status"] != STATUS_OK:
            continue
        spec, pos = chain[i]["spec"], chain[i]["position"]
        b = p.pick_lowest_cost(lives[i], rotation_key=f"route:{occasion}:{spec}",
                               advance_rotation=advance_rotation)
        chain[i]["backend"] = b.name
        chosen = (b, pos, spec)
        break
    if chosen is None:
        raise NoRouteError(occasion, chain)
    intended = intended_entry(chain)
    route = Route(occasion, chosen[0], chosen[1], chosen[2],
                  intended["spec"] if intended else "",
                  intended["position"] if intended else None, chain)
    if attempt > 1 and order:
        aimed = chain[order[0]]
        route.attempt = attempt
        route.attempt_position = aimed["position"]
    return route


def _channel_room(name: str) -> bool:
    """Only an existing channel with an unreserved GPU slot accepts overflow."""
    from app.core.provider_manager import get_provider_manager
    queue = get_provider_manager().get_queue_for_provider(name)
    return queue is not None and queue.free_gpu_slots() > 0


def overflow_target(route: Route, *, left: Iterable[str], character: str = "",
                    has_ref: bool = False, pool: Any = None,
                    channel_room: Optional[Callable[[str], bool]] = None) -> Optional[Route]:
    """Pick an accepting backend at the current chain entry or a later one."""
    if route.position is None:
        return None
    p = _pool(pool)
    room = channel_room if channel_room is not None else _channel_room
    excluded = set(left)
    for spec, _source, pos in chain_for(route.occasion, character):
        if pos < route.position:
            continue
        _skip, allowed, _names = _config_filter(route.occasion, spec, list(p.backends))
        live = [b for b in allowed if b.name not in excluded
                and not b.in_cooldown() and b.available
                and getattr(b, "accepts_overflow", False) and room(b.name)]
        if any(ch in spec for ch in "*?["):
            live = _prefer_img2img(live, has_ref)
        if not live:
            continue
        backend = p.pick_lowest_cost(live, rotation_key=f"route:{route.occasion}:{spec}")
        return Route(route.occasion, backend, pos, spec, route.intended_spec,
                     route.first_position, route.chain,
                     overflow_from=route.overflow_from or route.backend.name,
                     overflow_waited_s=route.overflow_waited_s,
                     fallback_position=(route.fallback_position
                                        if route.fallback_position is not None
                                        else route.position))
    return None


def chain_candidates(occasion: str, pool: Any = None) -> List[Tuple[Any, int, str]]:
    """Every backend the chain of ``occasion`` could run, in chain order:
    ``[(backend, position, spec)]`` after the CONFIGURATION filters (match,
    kind, enabled); availability is not checked. A backend matched by two
    entries is listed once, at its first. The model picker of a dialog offers
    exactly these."""
    get_occasion(occasion)
    backends = list(_pool(pool).backends)
    out: List[Tuple[Any, int, str]] = []
    seen = set()
    for spec, _source, pos in chain_for(occasion):
        _skip, allowed, _names = _config_filter(occasion, spec, backends)
        for b in allowed:
            if b.name not in seen:
                seen.add(b.name)
                out.append((b, pos, spec))
    return out


def resolve_spec(occasion: str, spec: str, *, character: str = "",
                 has_ref: bool = False, pool: Any = None) -> Tuple[str, Any]:
    """Resolve ONE spec with the occasion's filters (no chain, no fallback) —
    the fallback re-render (R3) runs the INTENDED spec explicitly."""
    get_occasion(occasion)
    spec = normalize_spec(spec)                  # one round-robin key per canonical spec
    p = _pool(pool)
    status, live, _names = _evaluate(occasion, spec, list(p.backends),
                                     set(), has_ref)
    if status != STATUS_OK:
        return status, None
    return status, p.pick_lowest_cost(live, rotation_key=f"route:{occasion}:{spec}")


def _pos_label(position: Optional[int]) -> str:
    return "character match" if position == 0 else f"order {position}"


def _explain_one(row: Dict[str, Any], character: str, backends: List[Any],
                 p: Any,
                 has_ref: bool = False,
                 spec_overrides: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    oid = row["id"]
    entries = chain_for(oid, character, spec_overrides=spec_overrides)
    chain, resolved, position = [], None, None
    for spec, source, pos in entries:
        status, live, names = _evaluate(oid, spec, backends, set(), has_ref)
        b = _cheapest_no_rotation(live) if status == STATUS_OK else None
        _skip, allowed, _names = _config_filter(oid, spec, backends)
        row_out = {"spec": spec, "source": source, "position": pos,
                   "status": status, "status_text": STATUS_TEXT[status],
                   "backend": b.name if b else "", "matches": names,
                   "overflow_targets": [x.name for x in allowed
                                        if getattr(x, "accepts_overflow", False)]}
        if b is not None:
            # the reference wording this entry's prompts get, and what its
            # request parameters set against it (app/imagegen/edit_prompt.py)
            from app.imagegen.edit_prompt import lint_backend, resolve_dialect
            row_out["dialect"], row_out["dialect_source"] = resolve_dialect(b)
            row_out["dialect_notes"] = lint_backend(b)
            from app.imagegen.magic_prompt import entry_value
            row_out["magic_prompt"] = {"supported": _magic_supported(b),
                                       "value": entry_value(oid, spec)}
        chain.append(row_out)
        if b is not None and resolved is None:
            resolved, position = b.name, pos
    if not entries:
        b = _empty_chain_pick(oid, backends, set(), has_ref, p, rotate=False)
        via = "cheapest" if b else "none"
        resolved = b.name if b else None
        reason = (str(NoRouteError(oid, [])) if requires_chain(oid)
                  else "empty chain — cheapest available backend of this kind" if b
                  else "empty chain — no backend of this kind is available")
    elif resolved is None:
        via = "none"
        reason = "no backend available: " + ", ".join(
            f"{r['spec']} ({r['status_text']})" for r in chain)
    else:
        via = "chain"
        skipped = [r for r in chain if r["position"] < position]
        reason = _pos_label(position)
        if skipped:
            reason += " — " + ", ".join(
                f"{_pos_label(r['position'])} skipped: {r['status_text']}" for r in skipped)
    if chain and chain[0]["source"] == "default":
        reason += " (default chain)"
    intended = intended_entry(chain)
    # Which entry a gate retry (attempt 2) aims at — ``resolve_image_route``
    # with ``attempt=2`` counts the configuration-passing entries.
    usable = [r for r in chain if r["status"] not in CONFIG_SKIP_STATUSES]
    retry = None
    if len(usable) >= 2:
        retry = {"position": usable[1]["position"], "spec": usable[1]["spec"]}
    elif usable:
        retry = {"position": usable[0]["position"], "spec": usable[0]["spec"]}
    return {**row, "chain": chain, "resolved": resolved, "position": position,
            "via": via, "reason": reason,
            "intended_spec": intended["spec"] if intended else "",
            "retry_entry": retry}


def explain_occasion(occasion: str, character: str = "", pool: Any = None, *,
                     has_ref: bool = False,
                     spec_overrides: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """``explain_image_routing`` for ONE occasion (dialog preselection, the
    LoRA list of a character render, the mesh dialogs' default). Never
    probes, never advances the round-robin.

    ``has_ref``: the render will slot a reference image — inside a glob the
    img2img backends are preferred, exactly as ``resolve_image_route`` does
    for that render (the character LoRA list passes the variant render's
    ``render_has_reference_image``, so both land on the same backend).

    ``spec_overrides``: unsaved ``outfit_imagegen`` values laid over the
    character's stored ones (see ``_character_spec``)."""
    get_occasion(occasion)
    p = _pool(pool)
    row = next(r for r in catalog_payload() if r["id"] == occasion)
    return _explain_one(row, character, list(p.backends), p, has_ref=has_ref,
                        spec_overrides=spec_overrides)


def explain_image_routing(character: str = "", pool: Any = None) -> Dict[str, Any]:
    """Per occasion: the chain with a status per entry and what a render would
    use right now. Never probes, never advances the round-robin."""
    p = _pool(pool)
    backends = list(p.backends)
    return {"character": character,
            "occasions": [_explain_one(row, character, backends, p)
                          for row in catalog_payload()]}


def route_meta(route: Optional[Route]) -> Dict[str, Any]:
    """The meta fields every routed generation stores next to ``backend``:
    ``routing`` always; ``fallback_from`` (with the INTENDED spec and
    position) only when the render ran behind the intended entry."""
    if route is None:
        return {}
    meta: Dict[str, Any] = {"routing": {"occasion": route.occasion,
                                        "position": route.position,
                                        "spec": route.spec}}
    if route.is_fallback:
        meta["fallback_from"] = {"occasion": route.occasion,
                                 "intended_spec": route.intended_spec,
                                 "position": route.first_position}
    if route.attempt > 1:
        meta["attempt_entry"] = {"attempt": route.attempt,
                                 "aimed_position": route.attempt_position,
                                 "position": route.position}
    if route.overflow_from:
        meta["overflow_from"] = {"backend": route.overflow_from,
                                 "waited_s": int(route.overflow_waited_s)}
    if route.magic_prompt is not None:
        meta["routing"]["magic_prompt"] = route.magic_prompt
    if route.passed_over:
        meta["passed_over"] = dict(route.passed_over)
    return meta


MAX_REENTRIES = 2


def run_routed(occasion: str, render: Callable[[Any], Any], *,
               character: str = "", has_ref: bool = False,
               pool: Any = None,
               on_route: Optional[Callable[[Route], None]] = None,
               channel_room: Optional[Callable[[str], bool]] = None) -> Tuple[Any, Route]:
    """Resolve the occasion's chain and run ``render(backend)``; when the
    render FAILS on that backend (``BackendFailedError`` — raised only after
    ``run_on_backend`` cooled the backend down, or a delivery rig mismatch
    was detected after the runner without cooldown), resolve again without it and
    run ``render`` again with the next backend. ``render`` builds everything
    backend-dependent itself (style x family, negative folding, reference
    slots, LoRA filter, model name, rig), so a re-run never reuses a prompt
    built for another backend.

    Waiting image renders may overflow to an accepting backend at the same
    or a later entry, up to ``MAX_OVERFLOWS`` times independently of failure
    re-runs. Each render gets its own watch, restored even on exceptions.
    Overflow preserves the pre-overflow fallback status and records the first
    backend left plus the accumulated queue wait in ``overflow_from``.

    At most ``MAX_REENTRIES`` failure re-runs per call. No failure re-run on
    load (``BackendBusyError``, incl. ``GpuTaskTimeout``), on a rejected input
    (4xx / ``GatewayRejectedError``), a user cancel (``GpuTaskCancelled``),
    the media master switch, a per-user quota or a missing channel — those
    propagate unchanged. An EMPTY chain (position None) is never re-run: the
    cheapest pick has no fallback by design. A chain with nothing usable left
    raises ``NoRouteError`` (chained to the last failure). Only a failure
    of the ROUTED backend re-runs (``e.backend_name`` compared by name); a
    ``BackendFailedError`` of any other backend raised inside ``render``
    propagates unchanged and excludes nothing.

    A re-run that lands on another backend of the SAME glob entry is not a
    fallback (``route_meta`` writes no ``fallback_from``): no earlier chain
    entry was skipped (coordinator decision 2). Only a re-run that moves
    past the intended entry is marked.

    ``on_route`` (optional) is told every Route right before ``render`` runs
    on it — a hub operation stores the routing meta with the job it submits,
    so a result collected after a restart carries the same marks.

    Returns ``(render result, the Route that produced it)``."""
    from app.imagegen.base import (BackendFailedError, BackendNotApplicableError,
                                   ChannelOverflow, OverflowWatch, OVERFLOW_WATCH,
                                   image_overflow_after_seconds)
    attempt = current_attempt()
    route = resolve_image_route(occasion, character=character, has_ref=has_ref,
                                probe=True, pool=pool, attempt=attempt)
    failed: List[str] = []
    rejected: Dict[str, str] = {}
    passed_over: Dict[str, str] = {}
    left: set = set()
    hops = 0
    overflow_from = ""
    waited_s = 0.0
    while True:
        if overflow_from:
            route.overflow_from = overflow_from
            route.overflow_waited_s = waited_s
        route.passed_over = dict(passed_over)
        if on_route is not None:
            on_route(route)
        after_s = image_overflow_after_seconds()
        watch = None
        if (route.position is not None
                and getattr(route.backend, "MEDIA_TYPE", "image") == "image"
                and after_s > 0 and hops < MAX_OVERFLOWS):
            watch = OverflowWatch(route.backend.name, after_s,
                                  lambda: overflow_target(
                                      route, left=left | {route.backend.name},
                                      character=character, has_ref=has_ref,
                                      pool=pool, channel_room=channel_room))
        token = OVERFLOW_WATCH.set(watch)
        # The Magic Prompt value of THIS entry (or the dialog's override); a
        # re-run or an overflow hop resolves it again for the entry it lands on.
        from app.imagegen import magic_prompt as _magic
        route.magic_prompt = (_magic.resolve(occasion, route.spec)
                              if _magic.supported(route.backend) is not None else None)
        magic_token = _magic.CURRENT.set(route.magic_prompt)
        try:
            result = render(route.backend)
        except ChannelOverflow as e:
            if e.backend_name != route.backend.name:
                raise
            left.add(route.backend.name)
            overflow_from = overflow_from or route.backend.name
            waited_s += e.waited_s
            hops += 1
            logger.info("Image routing %s: %s full for %ds — overflow to %s",
                        occasion, route.backend.name, e.waited_s, e.target.backend.name)
            route = e.target
            route.overflow_from = overflow_from
            route.overflow_waited_s = waited_s
            continue
        except BackendNotApplicableError as e:
            if route.position is None or e.backend_name != route.backend.name:
                raise
            rejected[e.backend_name] = e.reason
            passed_over[e.backend_name] = _public_reason(e.reason)
            logger.info("Image routing %s: %s not applicable (%s); no cooldown",
                        occasion, e.backend_name, e.reason)
            try:
                route = resolve_image_route(occasion, character=character,
                                            has_ref=has_ref, exclude=failed,
                                            pool=pool, not_applicable=rejected,
                                            attempt=attempt)
            except NoRouteError:
                # Preserve the mesh rejection reason for the asynchronous job.
                raise e
            continue
        except BackendFailedError as e:
            # Only a failure of the ROUTED backend re-runs: a helper step
            # inside ``render`` that fails on another backend says nothing
            # about this one — re-running would render the healthy routed
            # backend again and exclude a backend that is not in the chain.
            if (route.position is None or len(failed) >= MAX_REENTRIES
                    or (e.backend_name or "") != route.backend.name):
                raise
            failed.append(route.backend.name)
            if occasion.startswith("rig_"):      # a picture's failure is told by ``fallback_from``
                passed_over[route.backend.name] = _public_reason(e.cause)
            logger.warning("Image routing %s: %s failed (%s) — re-running the "
                           "occasion on the next chain entry (%d/%d)",
                           occasion, failed[-1], e.cause, len(failed), MAX_REENTRIES)
            try:
                route = resolve_image_route(occasion, character=character,
                                            has_ref=has_ref, exclude=failed,
                                            pool=pool, not_applicable=rejected,
                                            attempt=attempt)
            except NoRouteError as nr:
                raise nr from e
            if route.backend.name in left:
                # A full backend is still a healthy one: after the overflow
                # target failed, the re-run may land back where the render
                # started, and then it is no overflow any more.
                overflow_from, waited_s = "", 0.0
            continue
        finally:
            _magic.CURRENT.reset(magic_token)
            OVERFLOW_WATCH.reset(token)
        if failed:
            logger.info("Image routing %s: rendered on %s (%s) after %s failed",
                        occasion, route.backend.name, _pos_label(route.position),
                        ", ".join(failed))
        return result, route


def character_spec(occasion: str, character: str) -> str:
    """The character's OWN backend match for this occasion (position 0), or
    "" when it has none or the occasion is not character-scoped."""
    try:
        occ = get_occasion(occasion)
    except Exception:
        return ""
    return _character_spec(occ, character)


def is_character_match(occasion: str, character: str, backend_name: str) -> bool:
    """Whether ``backend_name`` is matched by the character's OWN spec of this
    occasion (position 0). Character-level render overrides that only make
    sense on that backend (a model name) apply only then."""
    try:
        occ = get_occasion(occasion)
    except Exception:
        return False
    spec = _character_spec(occ, character)
    return bool(spec) and fnmatch.fnmatch((backend_name or "").lower(), spec.lower())
