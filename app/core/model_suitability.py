"""Versioned model suitability evidence from curated cases (plus reviewed log cases).

Tool format, catalog availability, arguments and curated semantics are scored
separately. Log goldens are examples only. Helper scores measure format, never
semantic quality. Invalid/missing/truncated inputs are excluded. Raw responses
and every repetition remain in the local gitignored sidecar.

Verdict policy: each repetition passes only if every checked format, availability,
argument and semantic dimension passes and no refusal is detected. Uncurated
semantics remain not_tested. Case verdicts require a strict majority; invalid input
(missing image, invalid fixture, infrastructure error) excludes the case from score
denominators. A truncated answer (finish_reason=length) FAILS without being called a
refusal or hallucination — and never keeps a run unsaved: a cut-off answer is the
model's behaviour at the limit it was sent (recorded per run as max_tokens_sent),
not an outage. A request that gets no answer within
model_test.case_timeout_seconds (a read timeout) FAILS its run as "no answer within
N s"; a connect/pool timeout, a 5xx or a refused connection stays an infrastructure
error. More answer timeouts in a row than requests run in parallel end the whole run
as an error: the provider has stopped answering. A prompt conflict (a JSON-contract tool whose example in the
same prompt is not JSON) is flagged and suspends only that tool's argument check. The
aggregate tool threshold remains 85% with no invented tools, and requires at
least one curated semantic case with evidence; otherwise it is not_tested.
Helper threshold remains 70% and is explicitly format-only. The overall verdict names
the first FAILED dimension ("no — <group>"); without one, the first group with no
eligible case ("not tested — <group>"), else "yes". Individual dimensions
and every repetition remain visible even when an aggregate says mixed. Historical
records are archived unchanged before a future result replaces the latest view.

Speed: one unscored warm-up request loads the model before the first case, so
no answer time contains a model load (summary "warmup_s"); a warm-up without an
answer within model_test.warmup_timeout_seconds ends the run as an error.

Thinking: every run starts from the same state — the test's clients share one
fresh server memory (LLMClient.isolate_server_state) and neither read nor write
what the game or an earlier test learned about the model name. A continuation of
a capped thought that fails fails ONLY that request ("continuation_failed", the
server's answer in the check detail); the following requests are budgeted again.
A run in which the server REFUSED a continuation (HTTP 400/422) is invalid and
never saved as a score. Each case starts off and can escalate in 300-token stages. A group
candidate is verified as one fixed setting; ties prefer off. Deciding-stage
checks remain separate from recommended-setting scores and timing. Group stops
and estimated reasoning counts remain visible in the stored evidence.

Queue: requests persist in the instance-wide suitability_queue.json, shared by
all worlds. Restarted unfinished jobs load as interrupted and require explicit
resume (repeating a running test from the start) or discard. An ended job (done,
error, cancelled) keeps its row — status, outcome text, score — until it is
dismissed, across restarts too; a test never leaves the list on its own. Its
full report lives in memory (and, when saved, in the capability table).
List order preserves FIFO within each provider.
"""
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from statistics import median
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from app.core.log import get_logger
from app.core.paths import get_storage_dir, get_instance_dir
from app.core.timeutils import utc_now
from app.core.suitability_scoring import (SCORER_VERSION, DIMENSIONS, prepare_case,
                                          score_case, curated_cases, fixture_version)

logger = get_logger("model_suitability")

Verdict = Tuple[Optional[bool], bool, str]  # (ok, hallucinated, detail)

_LOG_PATH = Path("./logs/llm_calls.jsonl")
_TAG_RE = re.compile(r'<tool\s+name="(\w+)">([\s\S]*?)</tool>')
# Tool tasks (tool-LLM decisions) vs. helper tasks.
_TOOL_TASKS = {"thought", "intent"}
# Case counts per task, and whether the case runs repeatedly for consistency.
_SELECT = [
    ("thought", 8), ("intent", 4), ("tool", 2),
    ("extraction_chat_state", 4), ("extraction", 4), ("npc_action", 3),
    ("relationship_summary", 3), ("image_prompt", 3), ("consolidation", 3),
    ("furnish", 1), ("building_layout", 1), ("outfit_generation", 1),
    ("random_event", 1), ("secret_generation", 1),
    ("image_analysis", 2), ("image_recognition", 2),
]
_TOOL_REPEATS = 3


def _cases_path() -> Path:
    return get_storage_dir() / "suitability_cases.json"


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------

def _strip_fences(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z0-9]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    return t.strip()


def _first_json(text: str, array: bool = False):
    """Extract and parse the first {…} or […] from text, as production does."""
    s = _strip_fences(text)
    pat = r"\[[\s\S]*\]" if array else r"\{[\s\S]*\}"
    m = re.search(pat, s)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Fixture builder (from the log)
# ---------------------------------------------------------------------------

def _prompt_of(entry: dict) -> Tuple[str, str]:
    p = entry.get("prompt")
    if isinstance(p, dict):
        return (p.get("system") or "", p.get("user") or "")
    return "", ""


def _detect_fmt(golden: str) -> str:
    if _TAG_RE.search(golden):
        return "tool"
    g = golden.strip()
    if g.upper().rstrip().endswith("NONE") or g.upper() == "NONE":
        return "abstain"
    if _first_json(g, array=False) is not None or _first_json(g, array=True) is not None:
        return "json"
    return "text"


def _build_expect(fmt: str, golden: str) -> Dict[str, Any]:
    if fmt == "json":
        arr = _first_json(golden, array=True)
        if isinstance(arr, list) and not isinstance(_first_json(golden, array=False), dict):
            return {"array": True, "keys": []}
        obj = _first_json(golden, array=False)
        if isinstance(obj, dict):
            return {"array": False, "keys": sorted(obj.keys())}
        return {"array": False, "keys": []}
    if fmt == "text":
        return {"max": max(240, len(golden.strip()))}
    return {}


def build_cases_from_log(log_path=None, *, since: str | None = None) -> Dict[str, Any]:
    """Capture world-local candidates; only explicitly reviewed rules are scored."""
    from app.core.timeutils import parse_iso
    try:
        cutoff = parse_iso(since) if since is not None else None
    except (ValueError, TypeError) as error:
        raise ValueError("Invalid --since ISO timestamp") from error
    path = Path(log_path) if log_path is not None else _LOG_PATH
    rows = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if not isinstance(row, dict):
                continue
            if cutoff is not None:
                try:
                    stamp = parse_iso(row.get("starttime") or row.get("ts") or row.get("timestamp") or "")
                except (ValueError, TypeError):
                    continue
                if stamp < cutoff:
                    continue
            rows.append(row)
    cases = []
    skipped = 0
    for task, count in _SELECT:
        seen = set()
        picked = 0
        for row in rows:
            if picked >= count:
                break
            if row.get("task") != task or row.get("error"):
                continue
            system, user = _prompt_of(row)
            golden = row.get("response") or ""
            if not isinstance(golden, str) or not system or not golden.strip():
                skipped += 1
                continue
            identity = (system, user)
            if identity in seen:
                continue
            seen.add(identity)
            group = ("tools" if task in _TOOL_TASKS else
                     "vision" if task in ("image_analysis", "image_recognition") else "helpers")
            reviewed = row.get("reviewed") is True
            picked += 1
            case = prepare_case({
                "id": f"log_{task}_{picked}", "task": task, "group": group,
                "system": system, "user": user, "golden": golden,
                "fmt": _detect_fmt(golden), "repeats": 3,
                "reviewed": reviewed,
                "sets": row.get("sets", {}),
                "expect": row.get("expect", {}) if reviewed else {},
                **({"image": row["image"]} if isinstance(row.get("image"), str) else {}),
            })
            cases.append(case)
    data = {"built_at": utc_now().isoformat(timespec="seconds"),
            "fixture_version": fixture_version(cases), "cases": cases}
    target = _cases_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    by_task = {}
    for case in cases:
        by_task[case["task"]] = by_task.get(case["task"], 0) + 1
    return {"total": len(cases), "by_task": by_task, "skipped": skipped,
            "built_at": data["built_at"]}


def load_cases(auto_build: bool = True) -> Dict[str, Any]:
    """Combine world-local candidates with tracked curated cases in every world."""
    path = _cases_path()
    if not path.exists() and auto_build:
        build_cases_from_log()
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as error:
            logger.error("Failed to load suitability cases: %s", error)
    curated = curated_cases()
    curated_ids = {case["id"] for case in curated}
    prepared = []
    for case in data.get("cases", []):
        if case.get("id") in curated_ids:
            continue
        candidate = {**case, "reviewed": case.get("reviewed") is True}
        prepared.append(prepare_case(candidate))
    data.pop("allowed_tools", None)
    data["cases"] = prepared + curated
    data["curated_only"] = not prepared
    data["fixture_version"] = fixture_version(data["cases"])
    return data


def runnable_cases() -> List[Dict[str, Any]]:
    """The cases a test sends: the curated set plus log candidates a person
    reviewed (scripts/suitability_capture_cases.py --review)."""
    return [case for case in load_cases(auto_build=False).get("cases", [])
            if case.get("reviewed", True) is True]


def cases_info() -> Dict[str, Any]:
    """Counts of the cases a test runs, by group (tools / helpers / vision)."""
    by_group: Dict[str, int] = {}
    for case in runnable_cases():
        by_group[case.get("group", "?")] = by_group.get(case.get("group", "?"), 0) + 1
    return {"total": sum(by_group.values()), "by_group": by_group}


# ---------------------------------------------------------------------------
# Validators by format
# ---------------------------------------------------------------------------

def _v_json(out: str, expect: dict, allowed: List[str]) -> Verdict:
    arr = expect.get("array")
    obj = _first_json(out, array=bool(arr))
    if obj is None:
        return False, False, f"no parseable JSON {'array' if arr else 'object'}"
    if arr:
        if not isinstance(obj, list) or not obj:
            return False, False, "empty/invalid array"
        return True, False, f"valid JSON array ({len(obj)} items)"
    if not isinstance(obj, dict):
        return False, False, "not a JSON object"
    keys = expect.get("keys") or []
    missing = [k for k in keys if k not in obj]
    if missing:
        return False, False, f"missing keys {missing}"
    return True, False, "valid JSON with expected keys"


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def _rejected_by_model(exc: BaseException) -> bool:
    """A 4xx refusal of the request itself (not 408/409/429, which are load)."""
    status = getattr(exc, "status_code", None)
    if status is None:
        match = re.search(r"Error code: (\d{3})", str(exc))
        status = int(match.group(1)) if match else None
    return isinstance(status, int) and 400 <= status < 500 and status not in (408, 409, 429)


def validate_settings(settings: dict) -> dict:
    """Validate and copy explicit test parameters; never consult routing."""
    import math
    from copy import deepcopy
    from app.core.llm_router import parse_extra_params
    defaults = {"temperature": {"tools": 0.1, "helpers": 0.5, "vision": 0.3},
                "repetition_penalty": None, "max_tokens": 900, "chat_template": "",
                "thinking_max": dict.fromkeys(("tools", "helpers", "vision"), 0), "extra_params": {}}
    if not isinstance(settings, dict) or settings.keys() - defaults.keys():
        raise ValueError("settings must be an object with known keys only")
    result = {**defaults, **deepcopy(settings)}
    def number(value, low, high):
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and low <= value <= high and math.isfinite(value))
    temps = result["temperature"]
    if (not isinstance(temps, dict) or set(temps) != set(defaults["temperature"])
            or not all(number(v, 0, 2) for v in temps.values())):
        raise ValueError("temperature must contain tools, helpers and vision numbers from 0 to 2")
    penalty = result["repetition_penalty"]
    if penalty is not None and not number(penalty, 0, 1.5):
        raise ValueError("repetition_penalty must be null or a number from 0 to 1.5")
    tokens = result["max_tokens"]
    if not isinstance(tokens, int) or isinstance(tokens, bool) or not 0 <= tokens <= 200000:
        raise ValueError("max_tokens must be an integer from 0 to 200000")
    if not isinstance(result["chat_template"], str):
        raise ValueError("chat_template must be text")
    groups = {"tools", "helpers", "vision"}
    budgets = result["thinking_max"]
    if (not isinstance(budgets, dict) or set(budgets) != groups
            or not all(type(v) is int and 0 <= v <= 3000 and v % 300 == 0 for v in budgets.values())):
        raise ValueError("thinking_max must contain tools, helpers and vision: 0 or multiples of 300 through 3000")
    if not isinstance(result["extra_params"], dict):
        raise ValueError("extra_params must be a JSON object")
    result["extra_params"] = parse_extra_params(result["extra_params"])
    return result


def iter_suitability_results(
    model_full: str, *, settings: dict,
    cancel_event: Optional[threading.Event] = None,
    concurrency: int = 3,
) -> Iterator[Dict[str, Any]]:
    """Run frozen fixture cases against a model and yield NDJSON events."""
    from app.core.llm_router import create_llm_instance
    settings = validate_settings(settings)
    data = load_cases(auto_build=False)
    # Unreviewed log candidates (possibly from an older prompt layout) wait
    # for review in scripts/suitability_capture_cases.py.
    cases = runnable_cases()
    curated_ids = {case["id"] for case in curated_cases()}
    data = {**data, "cases": cases, "fixture_version": fixture_version(cases),
            "curated_only": all(case.get("id") in curated_ids for case in cases)}
    if not cases:
        yield {"type": "error", "message": "No test cases"}
        return

    inst = create_llm_instance("suitability_test", model_full, use_routing=False)
    if inst is None:
        yield {"type": "error", "message": f"No provider found for model '{model_full}'"}
        return
    if not inst.available:
        yield {"type": "error", "message": f"Provider '{inst.provider_name}' is not available"}
        return
    clients = {}
    clients_lock = threading.Lock()
    # Same conditions for every run: the test's clients share ONE fresh server
    # memory and see nothing an earlier test or the game learned about this
    # model name (a single refused continuation once kept thinking off for
    # every following test until the restart, 2026-11-20).
    server_state: set = set()
    # The test's own deadline per request, not the provider's (Evo-X2: 900 s):
    # one hung request used to hold the whole run for that long (2026-11-12).
    case_timeout = _case_timeout_seconds()

    def client_for(group, budget):
        with clients_lock:
            key = (group, budget)
            if key not in clients:
                clients[key] = inst.create_llm(
                    temperature=settings["temperature"][group], thinking=bool(budget),
                    thinking_budget=budget or None, request_timeout=case_timeout,
                    **{k: v for k, v in settings.items() if k not in ("temperature", "thinking_max")})
                # The Anthropic client keeps no such memory.
                isolate = getattr(clients[key], "isolate_server_state", None)
                if isolate is not None:
                    isolate(server_state)
            return clients[key]
    try:
        for group in settings["temperature"]:
            client_for(group, 0)
    except Exception as e:
        yield {"type": "error", "message": f"client init failed: {e}"}
        return

    from app.core import config
    from app.core.agent_loop import get_agent_loop
    from app.models.world import is_world_frozen
    from app.core.vision_message import image_user_content
    from app.core.suitability_scoring import ROOT

    provider, _, model = model_full.partition("::")
    # Tests go straight to the provider, past the queue and its lanes; the
    # provider's own parallel-request limit is the bound.
    provider_cap = next((p.get("max_concurrent") for p in config.get("providers", []) or []
                         if p.get("name") == (getattr(inst, "provider_name", "") or provider)), None)
    try:
        provider_cap = int(provider_cap) if provider_cap else concurrency
    except (TypeError, ValueError):
        provider_cap = concurrency
    concurrency = max(1, min(concurrency, provider_cap))
    # The provider-wide parallel cap (one key across all models) binds too;
    # the test bypasses the lanes that enforce it for play traffic.
    provider_obj = getattr(inst, "_provider", None)
    parallel_cap = getattr(provider_obj, "max_parallel_llm", 0) or 0
    if type(parallel_cap) is int and parallel_cap > 0:
        concurrency = min(concurrency, parallel_cap)
    quota = getattr(provider_obj, "quota", None)
    # A model with fewer server slots than parallel test requests makes the
    # extra requests wait in the router, and that wait would count as answer
    # time (measured: a 1-slot SenseNova build at 3 parallel requests).
    slots = model_slots(getattr(inst, "_provider", None), model)
    if slots:
        concurrency = min(concurrency, slots)
    live_play = bool(get_agent_loop().status()["running"] and not is_world_frozen())
    cases = [prepare_case(case) for case in cases]

    def ask(case, budget):
        """Return full local response metadata, duration and token count."""
        user = case["user"]
        if case["group"] == "vision":
            user = image_user_content(user, ROOT / case["image"])
        messages = [{"role": "system", "content": case["system"]},
                    {"role": "user", "content": user}]
        remote_limits = 0
        while True:
            # A full provider request quota is waited out here, never scored:
            # the wait does not count as answer time and is no infra error.
            _wait_for_quota(quota, cancel_event)
            try:
                # The slot wait happens before t0: it is not answer time.
                with provider_slot(inst, cancel_event):
                    t0 = time.monotonic()
                    resp = client_for(case["group"], budget).invoke(messages)
                break
            except Exception as exc:
                from app.core.provider_quota import QuotaUnavailable, rate_limit_error
                cause = rate_limit_error(exc) if quota is not None else None
                if cause is None:
                    raise
                # QuotaUnavailable = play traffic took the slot first; a
                # remote 429 already gated the quota until Retry-After.
                if not isinstance(cause, QuotaUnavailable):
                    remote_limits += 1
                    if remote_limits > _MAX_REMOTE_RATE_LIMITS:
                        raise
        dt = time.monotonic() - t0
        usage = dict(getattr(resp, "usage", None) or {})
        reasoning = getattr(resp, "reasoning", None)
        estimated = usage.get("reasoning_tokens") is None and bool((reasoning or "").strip())
        if estimated:
            usage["reasoning_tokens"] = round(len(reasoning) / 3.5)
        ctok = int(usage.get("completion_tokens") or 0)
        # The limit of the request whose finish_reason this run reports: a
        # budgeted call that ended inside its first request ran under the
        # thinking budget; a continued (budget_hit) or plain call under Max
        # tokens. The cut-off warning names this, not a setting.
        first_only = bool(budget) and not getattr(resp, "budget_hit", False)
        raw = {"content": getattr(resp, "content", "") or "",
               "max_tokens_sent": budget if first_only else (settings["max_tokens"] or None),
               "reasoning": reasoning,
               "reasoning_tokens_estimated": estimated,
               "budget_hit": bool(getattr(resp, "budget_hit", False)),
               "budget_overrun": bool(getattr(resp, "budget_overrun", False)),
               "continuation_failed": bool(getattr(resp, "continuation_failed", False)),
               "continuation_reason": getattr(resp, "continuation_reason", None),
               "continuation_error": getattr(resp, "continuation_error", None),
               "unbudgeted": bool(getattr(resp, "unbudgeted", False)),
               "finish_reason": getattr(resp, "finish_reason", None),
               "usage": usage, "duration_s": dt}
        return raw, dt, ctok

    yield {"type": "start", "model": model_full, "total": len(cases)}

    # Answer timeouts in a row (any case). More of them than requests run in
    # parallel means a request sent AFTER the first ones timed out hung too:
    # the provider has stopped answering, and the run ends as failed instead
    # of waiting out every remaining request.
    abort = threading.Event()
    abort_reason: List[str] = []
    timeouts = {"in_row": 0}
    timeouts_lock = threading.Lock()

    def note_answer(timed_out: bool) -> None:
        with timeouts_lock:
            timeouts["in_row"] = timeouts["in_row"] + 1 if timed_out else 0
            if timed_out and timeouts["in_row"] > concurrency and not abort.is_set():
                abort_reason.append(
                    f"The provider stopped answering: {timeouts['in_row']} requests in a row got no "
                    f"answer within {case_timeout:g} s. Nothing was saved; the cases finished so far "
                    "are shown below.")
                abort.set()

    def attempt(case, budget):
        if (cancel_event is not None and cancel_event.is_set()) or abort.is_set():
            return None
        attempt_start = time.monotonic()
        try:
            missing = (case["group"] == "vision" and
                       (not case.get("image") or not (ROOT / case["image"]).is_file()))
            if missing or case.get("fixture_error"):
                raw, dt, ctok = {"content": "", "reasoning": None, "finish_reason": None,
                                 "budget_hit": False, "usage": {}, "duration_s": 0}, 0, 0
            else:
                raw, dt, ctok = ask(case, budget)
                note_answer(False)
            evidence = score_case(case, raw["content"], finish_reason=raw.get("finish_reason"))
            if raw.get("continuation_failed"):
                # Only this run fails; the next one is budgeted again. A
                # REFUSED continuation additionally keeps the run unsaved.
                evidence.update(ok=False, hallucinated=False, continuation_failed=True,
                                detail="continuation_failed: " + (
                                    raw.get("continuation_reason") or raw.get("continuation_error")
                                    or "the model wrote nothing after the capped thought"))
        except _QuotaWaitCancelled:
            return None
        except Exception as exc:
            if _answer_timeout(exc):
                # No answer in time: the model (or its server) failed this
                # run. Not an infrastructure error, so it neither hides the
                # case nor keeps an otherwise clean run unsaved.
                note_answer(True)
                dt = time.monotonic() - attempt_start
                evidence = score_case(case, "")
                evidence.update(ok=False, hallucinated=False, timed_out=True,
                                detail=f"no answer within {case_timeout:g} s (request timed out)")
                raw = {"content": "", "reasoning": None, "finish_reason": None, "budget_hit": False,
                       "usage": {}, "duration_s": dt, "error": f"no answer within {case_timeout:g} s: {exc}",
                       "timed_out": True}
                # The wait is no answer time: it stays out of the speed figures.
                return evidence, raw, 0, 0
            missing = (case["group"] == "vision" and isinstance(exc, FileNotFoundError)
                       and not (ROOT / case["image"]).is_file())
            # A request the server refuses for this model (400 "at most 0
            # images" from a text-only model) is the model's answer: the case
            # fails. Image-specific errors (including llama.cpp 500s) identify
            # unsupported vision; generic outages and load errors stay infra.
            vision_rejected = (case["group"] == "vision" and not missing and
                               (_rejected_by_model(exc)
                                or any(word in str(exc).lower() for word in ("image", "vision", "multimodal"))))
            rejected = vision_rejected or _rejected_by_model(exc)
            evidence = (score_case(case, "") if rejected
                        else score_case(case, "", infra_error=not missing))
            dt, ctok = time.monotonic() - attempt_start, 0
            raw = {"content": "", "reasoning": None, "finish_reason": None,
                   "budget_hit": False, "usage": {}, "duration_s": dt, "error": str(exc),
                   "vision_request_error": vision_rejected}
        return evidence, raw, dt, ctok

    def record(case, attempts):
        dimensions = [a[0] for a in attempts]
        outputs = [a[1] for a in attempts]
        durs = [a[2] for a in attempts]
        toks = [a[3] for a in attempts]
        runs = [(d["ok"], d["hallucinated"], d["detail"]) for d in dimensions]
        repeats = len(attempts)
        # Quality needs a strict majority; every invented tool counts.
        npass = sum(1 for r in runs if r[0])
        need = (repeats // 2) + 1
        ok = npass >= need if all(r[0] is not None for r in runs) else None
        hall = any(r[1] for r in runs)
        infra = any(r.get("infra") for r in dimensions)
        # Take detail and output from the first failure, otherwise the first run.
        rep_idx = next((i for i, r in enumerate(runs) if not r[0]), 0)
        detail = runs[rep_idx][2]
        if repeats > 1:
            detail = f"{npass}/{repeats} runs ok — {detail}"
        # Speed: mean duration of valid runs plus tokens per second.
        valid_durs = [d for d in durs if d > 0]
        avg_dt = round(sum(valid_durs) / len(valid_durs), 2) if valid_durs else 0.0
        tot_tok = sum(toks)
        tps = round(tot_tok / sum(valid_durs), 1) if valid_durs and tot_tok else 0.0
        rec = {"id": case["id"], "group": case["group"], "task": case.get("task"), "label": case["label"], "category": case["category"],
               "ok": ok, "hallucinated": bool(hall), "detail": detail,
               "infra": bool(infra), "duration_s": avg_dt, "tok_s": tps,
               "tok": tot_tok, "dur_total": round(sum(valid_durs), 2),
               "runs": outputs,
               "budget_hits": sum(bool(r.get("budget_hit")) for r in outputs),
               "budget_overruns": sum(bool(r.get("budget_overrun")) for r in outputs),
               "continuation_failures": sum(bool(r.get("continuation_failed")) for r in outputs),
               "unbudgeted_runs": sum(bool(r.get("unbudgeted")) for r in outputs),
               "truncated_runs": sum(r.get("finish_reason") == "length" for r in outputs),
               "timed_out_runs": sum(bool(r.get("timed_out")) for r in outputs),
               "reasoning_tokens": [(r.get("usage") or {}).get("reasoning_tokens") for r in outputs],
               "dimensions": {k: (dimensions[0][k] if all(d[k] == dimensions[0][k] for d in dimensions) else "mixed") for k in DIMENSIONS},
               "run_checks": dimensions}
        rec["invalid_input"] = rec["dimensions"]["invalid_input"]
        rec["prompt"] = {"system": case.get("system", ""), "user": case.get("user", "")}
        return rec

    def stage_info(rec, budget):
        return {"budget": budget, "ok": rec["ok"], "duration_s": rec["duration_s"],
                "reasoning_tokens": rec["reasoning_tokens"], "budget_hits": rec["budget_hits"],
                "budget_overruns": rec["budget_overruns"],
                "continuation_failures": rec["continuation_failures"],
                "unbudgeted_runs": rec["unbudgeted_runs"]}

    def stop_reason(rec):
        if not any((run.get("reasoning") or "").strip() or
                   (run.get("usage") or {}).get("reasoning_tokens", 0) for run in rec["runs"]):
            return "thinking_ineffective"
        return None

    # The model is loaded BEFORE the first timed request: on a swapping
    # server (llama-swap) the first requests of a cold model used to carry the
    # load time in their answer time — in tok/s, in the case durations, and
    # as "no answer within N s" when loading outlasted the case timeout.
    yield {"type": "progress", "phase": "loading the model (not timed)"}
    warmup = _warm_up(inst, quota, cancel_event, server_state, settings)
    if warmup is None:
        return
    if warmup.get("timed_out"):
        yield {"type": "error", "checks": [], "message": (
            f"The model did not answer the warm-up request within {warmup['timeout_s']:g} s "
            "(still loading, or the provider has stopped answering). Nothing was tested or saved; "
            "the limit is model_test.warmup_timeout_seconds.")}
        return

    results = []
    off = {}
    stage_records = {}
    recommended_records = []
    thinking = {}
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        def collect(futures):
            """The attempts of one case, or None as soon as the run is
            cancelled or aborted (not after the last hung request ends)."""
            while True:
                finished, _ = wait(futures, timeout=_COLLECT_SLICE_S)
                if len(finished) == len(futures):
                    attempts = [future.result() for future in futures]
                    return None if any(a is None for a in attempts) else attempts
                if abort.is_set() or (cancel_event is not None and cancel_event.is_set()):
                    return None

        def failed():
            """The run's end when the provider stopped answering: an error
            that carries every case finished so far (never saved)."""
            pool.shutdown(wait=False, cancel_futures=True)
            reported = {r["id"] for r in results}
            partial = results + [rec for case_id, rec in off.items() if case_id not in reported]
            return {"type": "error", "message": abort_reason[0], "checks": partial}

        def run_stage(case, budget):
            futures = [pool.submit(attempt, case, budget) for _ in range(int(case.get("repeats", 1)) or 1)]
            attempts = collect(futures)
            if attempts is None:
                return None
            rec = record(case, attempts)
            stage_records[(case["id"], budget)] = rec
            return rec

        # Submit all off runs together to preserve provider-level concurrency.
        pending = [[pool.submit(attempt, case, 0) for _ in range(int(case.get("repeats", 1)) or 1)]
                   for case in cases]
        for idx, case in enumerate(cases):
            attempts = collect(pending[idx])
            if cancel_event is not None and cancel_event.is_set():
                return
            if attempts is None:
                yield failed()
                return
            rec = record(case, attempts)
            off[case["id"]] = rec
            stage_records[(case["id"], 0)] = rec
            # Checks are only final after their group's escalation; report
            # progress meanwhile so the queue does not sit at 0/N.
            yield {"type": "progress", "done": idx + 1, "phase": "without thinking"}

        for group in ("tools", "helpers", "vision"):
            group_cases = [c for c in cases if c["group"] == group]
            stopped = None
            # A model may decide per case whether it thinks (Nanbeige does):
            # no reasoning stops only that case; the group counts as
            # "thinking_ineffective" when no escalated case thought at all.
            escalated = thought = 0
            group_results = []
            unsupported = bool(group_cases) and all(
                run.get("vision_request_error") for c in group_cases for run in off[c["id"]]["runs"])
            for case in group_cases:
                rec = off[case["id"]]
                stages = [stage_info(rec, 0)]
                passed_stage = 0 if rec["ok"] else None
                if not unsupported and rec["ok"] is False and not rec["infra"]:
                    for budget in range(300, settings["thinking_max"][group] + 1, 300):
                        yield {"type": "progress", "phase": f"{group}: {case['id']} with thinking up to {budget}"}
                        rec = run_stage(case, budget)
                        if rec is None:
                            if abort.is_set():
                                yield failed()
                            return
                        stages.append(stage_info(rec, budget))
                        reason = stop_reason(rec)
                        escalated += budget == 300
                        thought += budget == 300 and reason != "thinking_ineffective"
                        if rec["ok"]:
                            passed_stage = budget
                        if rec["ok"] or reason or rec["ok"] is None or rec["infra"]:
                            break
                rec = {**rec, "stage": passed_stage, "stages": stages}
                group_results.append(rec)
            if stopped is None and escalated and not thought:
                stopped = "thinking_ineffective"
            candidate = max((r["stage"] for r in group_results if r["stage"] is not None), default=None)
            verified = {}
            if candidate:
                for case, rec in zip(group_cases, group_results):
                    if rec["stage"] == candidate:
                        verified[case["id"]] = rec
                    elif rec["stage"] is not None:
                        yield {"type": "progress", "phase": f"{group}: verifying {case['id']} at {candidate}"}
                        check = run_stage(case, candidate)
                        if check is None:
                            if abort.is_set():
                                yield failed()
                            return
                        rec["verification"] = stage_info(check, candidate)
                        verified[case["id"]] = check
            eligible = [r for r in group_results if off[r["id"]]["ok"] is not None]
            score_off = sum(bool(off[r["id"]]["ok"]) for r in eligible)
            score_budget = sum(bool(r["ok"]) for r in verified.values())
            use_budget = bool(candidate and score_budget > score_off)
            selected = []
            for rec in group_results:
                chosen = (verified.get(rec["id"]) or stage_records.get((rec["id"], candidate))) if use_budget else off[rec["id"]]
                if chosen is None:
                    # Invalid fixtures stay excluded. After an early stop, failed
                    # cases untried at C add no pass and no fabricated speed sample.
                    chosen = {**off[rec["id"]], "runs": [], "duration_s": 0,
                              "tok_s": 0, "tok": 0, "dur_total": 0}
                selected.append({**chosen, "recommended_budget": candidate if use_budget else 0})
                rec["recommended_budget"] = candidate if use_budget else 0
                rec["recommended_ok"] = chosen["ok"]
                rec["recommended_runs"] = chosen["runs"]
                results.append(rec)
                yield {"type": "check", "index": len(results) - 1, **rec}
            durations = [run["duration_s"] for r in selected for run in r["runs"]
                         if run.get("duration_s", 0) > 0 and not run.get("error")]
            if group_cases and not unsupported:
                thinking[group] = {"score_off": f"{score_off}/{len(eligible)}",
                    "score_at_budget": f"{score_budget}/{len(eligible)}" if candidate else None,
                    "candidate_budget": candidate,
                    "recommended": {"thinking": use_budget, "thinking_budget": candidate if use_budget else None},
                    "stopped": stopped,
                    "median_latency_s_recommended": round(median(durations), 2) if durations else None}
            if not unsupported:
                recommended_records.extend(selected)

    # Cancellation and final persistence must be atomic with job completion.
    with _JOBS_LOCK:
        if cancel_event is not None and cancel_event.is_set():
            return
        summary = _summarize(model_full, recommended_records, settings=settings)
        summary["checks"] = results
        summary["thinking"] = thinking
        summary["infra"] = any(r["infra"] for r in stage_records.values())
        all_runs = [(run, check) for r in stage_records.values()
                    for run, check in zip(r["runs"], r["run_checks"])]
        infra_errors = [str(run.get("error") or "")[:160] for run, check in all_runs if check.get("infra")]
        summary["requests"] = len(all_runs)
        summary["infra_runs"] = len(infra_errors)
        summary["infra_examples"] = list(dict.fromkeys(infra_errors))[:3]
        summary["timed_out_runs"] = sum(bool(run.get("timed_out")) for run, _ in all_runs)
        # The unscored request that loaded the model; in no speed figure.
        summary["warmup_s"] = warmup["duration_s"]
        if warmup.get("error"):
            summary["warmup_error"] = warmup["error"]
        # A refused continuation (HTTP 400/422) means thinking could not be
        # enforced: what the run measured is the server, not the model.
        refused = [str(run["continuation_error"]) for run, _ in all_runs if run.get("continuation_error")]
        summary["continuation_failures"] = sum(bool(run.get("continuation_failed")) for run, _ in all_runs)
        summary["continuation_refused_runs"] = len(refused)
        # Image turns the server could not continue, asked again with thinking
        # but without the budget (llm_client: no raw prompt carries an image).
        summary["unbudgeted_runs"] = sum(bool(run.get("unbudgeted")) for run, _ in all_runs)
        summary["continuation_examples"] = list(dict.fromkeys(refused))[:3]
        if refused:
            summary["invalid_reason"] = "continuation_failed"
        if any(c["group"] == "vision" for c in cases) and not any(r["group"] == "vision" for r in recommended_records):
            summary["vision"] = "not_supported"
            # Unsupported image input does not disqualify a text model.
            # (No dimension failed — so speed passed or was not measured.)
            if summary["verdict"] == "not tested — vision":
                summary["verdict"] = "yes" if summary["speed_ok"] else "not tested — speed"
        summary.update(concurrency=concurrency, live_play=live_play or bool(get_agent_loop().status()["running"] and not is_world_frozen()),
                       curated_only=bool(data.get("curated_only")))
        summary.update(settings=settings, scorer_version=SCORER_VERSION,
                       fixture_version=data.get("fixture_version") or fixture_version(cases))
        summary["saved"] = _persist(model_full, summary, results)
        yield {"type": "done", "summary": summary}


_DEFAULT_WARMUP_TIMEOUT_S = 900


def _warmup_timeout_seconds() -> float:
    """model_test.warmup_timeout_seconds: how long the model may take to load."""
    from app.core import config
    value = config.get("model_test.warmup_timeout_seconds", _DEFAULT_WARMUP_TIMEOUT_S)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
        return float(_DEFAULT_WARMUP_TIMEOUT_S)
    return float(value)


def _warm_up(inst, quota, cancel_event, server_state: set, settings: dict) -> Optional[Dict[str, Any]]:
    """One unscored request that makes the server load the model.

    Returns its duration (never part of a speed figure), with ``timed_out``
    when no answer came within the warm-up limit and ``error`` for any other
    failure — that one does not end the run: the cases then show what the
    provider answers. None = the run was cancelled while waiting.
    """
    timeout = _warmup_timeout_seconds()
    t0 = time.monotonic()
    try:
        # The run's own request settings (chat template, extra parameters): a
        # server must accept the warm-up exactly as it accepts the cases.
        client = inst.create_llm(**{
            **{k: v for k, v in settings.items() if k not in ("temperature", "thinking_max")},
            "temperature": 0.0, "thinking": False, "thinking_budget": None,
            "max_tokens": 16, "request_timeout": timeout})
        isolate = getattr(client, "isolate_server_state", None)
        if isolate is not None:
            isolate(server_state)
        remote_limits = 0
        while True:
            # A full quota or a remote 429 is waited out as for a case: a
            # warm-up that gave up there would leave the model unloaded.
            _wait_for_quota(quota, cancel_event)
            try:
                with provider_slot(inst, cancel_event):
                    t0 = time.monotonic()
                    client.invoke([{"role": "user", "content": "Reply with: ok"}])
                break
            except Exception as exc:
                from app.core.provider_quota import QuotaUnavailable, rate_limit_error
                cause = rate_limit_error(exc) if quota is not None else None
                if cause is None:
                    raise
                if not isinstance(cause, QuotaUnavailable):
                    remote_limits += 1
                    if remote_limits > _MAX_REMOTE_RATE_LIMITS:
                        raise
        return {"duration_s": round(time.monotonic() - t0, 2)}
    except _QuotaWaitCancelled:
        return None
    except Exception as exc:
        duration = round(time.monotonic() - t0, 2)
        if _answer_timeout(exc):
            return {"duration_s": duration, "timed_out": True, "timeout_s": timeout}
        logger.warning("Model test warm-up for %s failed (the cases run anyway): %s",
                       getattr(inst, "model", "?"), exc)
        return {"duration_s": duration, "error": str(exc)[:160]}


_MAX_REMOTE_RATE_LIMITS = 5
_COLLECT_SLICE_S = 0.5
_DEFAULT_CASE_TIMEOUT_S = 300


def _case_timeout_seconds() -> float:
    """model_test.case_timeout_seconds: the test's deadline per request."""
    from app.core import config
    value = config.get("model_test.case_timeout_seconds", _DEFAULT_CASE_TIMEOUT_S)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
        return float(_DEFAULT_CASE_TIMEOUT_S)
    return float(value)


def _answer_timeout(exc: BaseException) -> bool:
    """True when the request was sent and no answer came in time (a read
    timeout); False for a connect/pool timeout — the provider was not reached
    — and for every other error. Walks the cause chain, because the OpenAI
    SDK re-raises httpx's ReadTimeout as ``APITimeoutError ... from err``."""
    seen = set()
    names = []
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        names.extend(cls.__name__ for cls in type(current).__mro__)
        current = current.__cause__ or current.__context__
    if "ConnectTimeout" in names or "PoolTimeout" in names:
        return False
    return any(name in ("ReadTimeout", "APITimeoutError", "TimeoutError") for name in names)


class _QuotaWaitCancelled(Exception):
    """The run was cancelled while a test request waited for the quota."""


_SLOT_WAIT_SLICE_S = 1.0


@contextmanager
def provider_slot(inst, cancel_event: Optional[threading.Event] = None):
    """Hold one of the provider's whole-key parallel slots for a test request.

    ``max_parallel_llm`` caps every LLM request on one key, across models; play
    traffic enforces it through the lanes (``LaneManager._provider_room``).
    A model test used to cap only its OWN requests, so a test next to a
    running chat on the same key sent one request too many — on a 1-parallel
    key the provider answered 429, and the shared quota then held the game
    back as well. The request therefore takes a lane of its model's pool in
    the SAME process-wide manager, as background work (``Priority.LOW``), so
    a live chat goes first. Providers without that cap are not touched: there
    the lanes would only slow a test of a model the routing does not list
    (an unknown pool has one lane). Cancel is checked between wait slices.
    """
    from app.core import llm_lanes
    from app.core.llm_queue import Priority
    provider = getattr(inst, "provider_name", "") or ""
    if llm_lanes.configured_provider_cap(provider) <= 0:
        yield
        return
    manager = llm_lanes.get_lane_manager()
    pool = llm_lanes.pool_key_for(provider, getattr(inst, "model", "") or "")
    arrived = manager.now()
    while True:
        if cancel_event is not None and cancel_event.is_set():
            raise _QuotaWaitCancelled()
        try:
            handle = manager.acquire_lane(pool, f"model_test:{pool}", Priority.LOW,
                                          timeout=_SLOT_WAIT_SLICE_S, arrived=arrived,
                                          label="model test")
            break
        except llm_lanes.LaneTimeout:
            continue
    try:
        yield
    finally:
        handle.release()


def _wait_for_quota(quota, cancel_event: Optional[threading.Event] = None,
                    sleep=time.sleep) -> float:
    """Sleep until the provider quota allows a send; return the seconds waited."""
    waited = 0.0
    while quota is not None:
        wait = quota.wait_for_send()
        if wait <= 0:
            break
        if cancel_event is not None and cancel_event.is_set():
            raise _QuotaWaitCancelled()
        step = min(wait, 1.0)
        sleep(step)
        waited += step
    return waited


def model_slots(provider, model: str) -> Optional[int]:
    """Parallel slots the provider reports for ``model`` (None = unknown)."""
    try:
        entry = next((m for m in provider.list_models() if m.get("name") == model), None)
    except Exception as exc:
        logger.debug("No model list for slot lookup of %s: %s", model, exc)
        return None
    slots = (entry or {}).get("slots")
    return slots if type(slots) is int and slots > 0 else None


def group_options(summary: dict) -> dict:
    """Reconstruct fixed-setting scores and case timings from stored evidence."""
    from app.core import config
    options = {"max_turn_seconds": config.get("model_test.max_turn_seconds", 20),
               "turn_tasks": ["thought", "extraction_chat_state", "extraction"]}
    for group, thinking in summary.get("thinking", {}).items():
        cases = [r for r in summary.get("checks", []) if r.get("group") == group]
        off = [(r, r["stages"][0]) for r in cases if r.get("stages")]
        eligible = [(r, evidence) for r, evidence in off if evidence.get("ok") is not None]
        if not off:
            options[group] = {}
            continue

        def option(setting, budget, evidence):
            durations = [e["duration_s"] for _, e in evidence if e.get("duration_s") and e["duration_s"] > 0]
            tasks = {}
            for r, e in evidence:
                if r.get("task") and e.get("duration_s") and e["duration_s"] > 0:
                    tasks.setdefault(r["task"], []).append(e["duration_s"])
            return {"setting": setting, "thinking": setting == "budget", "thinking_budget": budget,
                    "score": f"{sum(e.get('ok') is True for _, e in evidence)}/{len(eligible)}",
                    "median_latency_s": median(durations) if durations else None,
                    "task_medians": {task: median(values) for task, values in tasks.items()}}

        choices = {"off": option("off", None, eligible)}
        candidate = thinking.get("candidate_budget")
        if type(candidate) is int and candidate > 0 and thinking.get("score_at_budget") is not None and thinking.get("stopped") != "budget_unenforceable":
            evidence = []
            for record, _ in eligible:
                stage = next((s for s in record["stages"] if s.get("budget") == candidate), None)
                if stage is None and (record.get("verification") or {}).get("budget") == candidate:
                    stage = record["verification"]
                if stage is not None:
                    evidence.append((record, stage))
            choices["budget"] = option("budget", candidate, evidence)
        recommended = thinking.get("recommended") or {}
        choices["recommended"] = "budget" if recommended.get("thinking") and "budget" in choices else "off"
        options[group] = choices
    return options


def _summarize(model_full: str, results: List[Dict[str, Any]], *, settings: Optional[dict] = None) -> Dict[str, Any]:
    eligible = [r for r in results if r.get("ok") is not None]
    tool = [r for r in eligible if r["category"] == "tool"]
    tp = sum(1 for r in tool if r["ok"])
    passed = sum(1 for r in results if r["ok"])
    halluc = sum(1 for r in results if r["hallucinated"])
    tool_rate = (tp / len(tool)) if tool else 0.0
    tool_hall = sum(1 for r in tool if r["hallucinated"])
    semantic_tool = [r for r in tool if any(isinstance(d.get("decision_correct"), bool) for d in r.get("run_checks", [r.get("dimensions", {})]))]
    tool_ok = bool(tool_rate >= 0.85 and tool_hall == 0) if semantic_tool else "not_tested"
    from app.core import config
    def group_of(record):
        return record.get("group") or ("tools" if record["category"] == "tool" else
                "vision" if record.get("task") in ("image_analysis", "image_recognition") else "helpers")

    helper = [r for r in eligible if group_of(r) == "helpers"]
    hp = sum(bool(r["ok"]) for r in helper)
    helper_rate = hp / len(helper) if helper else 0.0
    helper_ok = helper_rate >= 0.70 if helper else "not_tested"
    vision = [r for r in eligible if group_of(r) == "vision"]
    vision_rate = sum(bool(r["ok"]) for r in vision) / len(vision) if vision else 0.0
    vision_ok = vision_rate >= 0.70 if vision else "not_tested"

    def timings(records):
        return [run for r in records for run in r.get("runs", [])
                if float(run.get("duration_s") or 0) > 0 and not run.get("error")]

    speed = {}
    for group in ("tools", "helpers", "vision"):
        runs = timings([r for r in eligible if group_of(r) == group])
        durations = [r["duration_s"] for r in runs]
        tokens = sum(int((r.get("usage") or {}).get("completion_tokens") or 0) for r in runs)
        reasoning_counts = [(run.get("usage") or {}).get("reasoning_tokens")
                            for record in results if group_of(record) == group for run in record.get("runs", [])]
        reasoning_counts = [n for n in reasoning_counts if n is not None]
        speed[group] = {"reasoning_tokens_median": median(reasoning_counts) if reasoning_counts else None,
                        "reasoning_tokens_estimated": any(run.get("reasoning_tokens_estimated", False) for r in results if group_of(r) == group for run in r.get("runs", [])),
                        "median_latency_s": round(median(durations), 2) if durations else None,
                        "tok_s": round(tokens / sum(durations), 1) if durations else None}
    task_medians = []
    for task in ("thought", "extraction_chat_state", "extraction"):
        runs = timings([r for r in eligible if r.get("task") == task])
        task_medians.append(median([r["duration_s"] for r in runs]) if runs else None)
    projected = sum(task_medians) if all(v is not None for v in task_medians) else None
    max_turn = config.get("model_test.max_turn_seconds", 20)
    speed_ok = projected is not None and projected <= max_turn
    # A real failure names the verdict; a group with no eligible case — and a speed with no timed
    # thought/extraction case — is "not tested", never a "no".
    dimensions = (("tools", tool_ok), ("helpers", helper_ok), ("vision", vision_ok),
                  ("speed", speed_ok if projected is not None else "not_tested"))
    verdict = next(("no — " + name for name, ok in dimensions if ok is False),
                   next(("not tested — " + name for name, ok in dimensions if ok is not True), "yes"))
    infra = any(r.get("infra") for r in results)
    all_runs = [run for r in results for run in r.get("runs", [])]
    positive_tokens = [(run.get("usage") or {}).get("reasoning_tokens", 0) or 0 for run in all_runs]
    positive_tokens = [n for n in positive_tokens if n > 0]
    failed_by_truncation = []
    for record in results:
        failing = [run for run in record.get("run_checks", []) if run.get("ok") is False]
        if record.get("ok") is False and failing and all(run.get("truncated") for run in failing):
            failed_by_truncation.append(record["id"])
    return {
        "budget_hits": sum(bool(run.get("budget_hit")) for run in all_runs),
        "budget_overruns": sum(bool(run.get("budget_overrun")) for run in all_runs),
        "thinking_leak_runs": sum(
            (((run.get("usage") or {}).get("reasoning_tokens") or 0) > 0 or bool((run.get("reasoning") or "").strip()))
            for record in results if not (record.get("recommended_budget") if "recommended_budget" in record else
                                      ((settings or {}).get("thinking") or {}).get(group_of(record), False))
            for run in record.get("runs", [])),
        "total_runs": len(all_runs),
        "truncated_runs": sum(run.get("finish_reason") == "length" for run in all_runs),
        "truncated_limits": sorted({run["max_tokens_sent"] for run in all_runs
                                    if run.get("finish_reason") == "length" and run.get("max_tokens_sent")}),
        "truncated_cases": [r["id"] for r in results if any(run.get("finish_reason") == "length" for run in r.get("runs", []))],
        "failed_by_truncation": failed_by_truncation,
        "thinking_runs": sum(((run.get("usage") or {}).get("reasoning_tokens") or 0) > 0 or bool((run.get("reasoning") or "").strip()) for run in all_runs),
        "reasoning_tokens_median": median(positive_tokens) if positive_tokens else None,
        "reasoning_tokens_estimated": any(run.get("reasoning_tokens_estimated", False) and
                                          ((run.get("usage") or {}).get("reasoning_tokens") or 0) > 0
                                          for run in all_runs),
        "model": model_full,
        "date": utc_now().date().isoformat(),
        "score": f"{passed}/{len(eligible)}",
        "tool": f"{tp}/{len(tool)}",
        "helper": f"{hp}/{len(helper)}",
        "hallucinations": halluc,
        "verdict": verdict,
        "vision": {"rate": vision_rate, "verdict": vision_ok},
        "projected_turn_s": projected,
        # The verdict names only the first failed dimension; speed is kept on
        # its own so the model table can mark a slow model that also failed tools.
        "speed_ok": speed_ok,
        "max_turn_seconds": max_turn,
        "helper_evidence": "format only; semantic not_tested",
        "tool_evidence": "conjunction of checked dimensions; uncurated decisions not_tested",
        "speed": speed,
        "infra": infra,
        "checks": results,
    }


def _persist(model_full: str, summary: Dict[str, Any], results: List[Dict[str, Any]]) -> bool:
    """Persist results only when no infrastructure errors occurred and
    thinking could be enforced: provider outages and a server that refuses to
    continue a capped thought do not say anything about model quality."""
    from app.core.model_capabilities import save_raw_outputs, save_suitability, get_suitability_outputs
    # Stored checks: verdict, detail and timing only. The raw answer goes into
    # the local sidecar file — the test replays REAL logged prompts, so it
    # quotes the world's characters and plot and must not reach the shared,
    # committed results file.
    stored_checks = [{k: r.get(k) for k in
                      ("id", "label", "category", "group", "task", "ok", "hallucinated", "detail",
                       "duration_s", "tok_s", "dimensions", "run_checks", "truncated_runs", "timed_out_runs", "reasoning_tokens", "budget_hits", "budget_overruns", "continuation_failures", "unbudgeted_runs", "stage", "stages", "verification",
                       "recommended_budget", "recommended_ok")} for r in results]
    raw_outputs = {"scorer_version": summary.get("scorer_version"),
                   "fixture_version": summary.get("fixture_version"),
                   "cases": {r["id"]: r.get("runs", []) for r in results},
                   "recommended_cases": {r["id"]: r.get("recommended_runs", []) for r in results}}
    # Preserve diagnostics even when infrastructure prevents a quality record.
    try:
        save_raw_outputs(model_full, raw_outputs)
        summary["diagnostic_run_id"] = get_suitability_outputs(model_full).get("run_id")
    except Exception as exc:
        logger.error("Failed to persist local suitability diagnostics: %s", exc)
        summary["not_saved_reason"] = f"Could not write the diagnostics file: {exc}"
        return False
    if summary.get("continuation_refused_runs"):
        # An invalid run never becomes a score (nor a history entry): the
        # reason and the server's answer are reported instead.
        count, total = summary["continuation_refused_runs"], summary.get("requests")
        examples = "; ".join(summary.get("continuation_examples") or [])
        summary["not_saved_reason"] = (
            f"Invalid run (continuation_failed): the server refused to continue a capped thought in "
            f"{count} of {total} requests" + (f" — {examples}" if examples else "")
            + ". Thinking could not be enforced, so the score says nothing about the model;"
              " the answers are kept in the diagnostics below.")
        logger.warning("Suitability for %s not saved: %s", model_full, summary["not_saved_reason"])
        return False
    if summary.get("infra") or any(r.get("infra") for r in results):
        # The rule stays (an outage says nothing about the model); the reason
        # is reported so a finished, unsaved test is never a silent one.
        count, total = summary.get("infra_runs"), summary.get("requests")
        examples = "; ".join(summary.get("infra_examples") or [])
        summary["not_saved_reason"] = (
            (f"{count} of {total} requests" if count and total else "Some requests")
            + " failed at the provider (outage, 5xx, connection error)"
            + (f" — {examples}" if examples else "")
            + ". Results are saved only from a run without infrastructure errors;"
              " the answers are kept in the diagnostics below.")
        logger.warning("Suitability for %s not saved: %s", model_full, summary["not_saved_reason"])
        return False
    # Keyed by full Provider::Model; identical models on different hardware
    # do not overwrite one another.
    record = {
        "tested_date": summary["date"],
        "tested_score": summary["score"],
        "tested_tool_score": summary["tool"],
        "tested_helper_score": summary["helper"],
        "tested_hallucinations": summary["hallucinations"],
        "tested_verdict": summary["verdict"],
        "tested_speed": summary.get("speed"),
        "tested_suitability": {
            "model": model_full,
            "scorer_version": summary.get("scorer_version"),
            "fixture_version": summary.get("fixture_version"),
            "helper_evidence": "format only; semantic not_tested",
            "tool": summary["tool"],
            "helper": summary["helper"],
            "verdict": summary["verdict"],
            "speed": summary.get("speed"),
            **{key: summary.get(key) for key in ("settings", "concurrency", "live_play", "projected_turn_s", "speed_ok",
                                                      "max_turn_seconds", "vision", "curated_only", "total_runs", "truncated_runs",
                                                      "truncated_limits", "truncated_cases", "failed_by_truncation", "thinking_runs", "thinking_leak_runs", "budget_hits", "budget_overruns", "continuation_failures", "unbudgeted_runs", "reasoning_tokens_median", "reasoning_tokens_estimated", "thinking", "warmup_s")},
            "checks": stored_checks,
        },
    }
    try:
        save_suitability(model_full, record)
        logger.info("Suitability saved for %s: %s (%s)",
                    model_full, summary["score"], summary["verdict"])
        return True
    except Exception as e:
        logger.error("Failed to persist suitability for %s: %s", model_full, e)
        summary["not_saved_reason"] = f"Could not write the capability table: {e}"
        return False


# ---------------------------------------------------------------------------
# Asynchronous job runner (background thread, pollable status)
# ---------------------------------------------------------------------------
_JOBS: Dict[str, Dict[str, Any]] = {}
_JOBS_LOCK = threading.RLock()
_ACTIVE_PROVIDERS: set[str] = set()
_PAUSED_PROVIDERS: set[str] = set()
_QUEUE_LOADED = False
# Waiting/running (or interrupted by a restart) vs. ended. Both persist; an
# ended job stays listed until it is dismissed (dismiss_job).
_ACTIVE_STATUSES = ("queued", "running", "interrupted")
_ENDED_STATUSES = ("done", "error", "cancelled")
_QUEUE_FIELDS = ("job_id", "model", "provider", "settings", "concurrency", "status", "enqueued_at", "kind")
# What an ended row keeps on disk: enough to say how the test ended. The
# full report (checks, answers) stays in memory and in the diagnostics.
_ENDED_FIELDS = ("outcome", "finished_at", "done", "total", "saved", "score", "verdict")
# Test kinds sharing this queue: validate(settings) and iterate(model, ...).
# "rp" / "rp_judge" live in app.core.rp_test (imported lazily — it imports this module).
JOB_KINDS = ("tools", "rp", "rp_judge")


def _runner(kind: str):
    """(validate, iterate) of a job kind."""
    if kind == "tools":
        return validate_settings, iter_suitability_results
    from app.core import rp_test
    if kind == "rp":
        return rp_test.validate_rp_settings, rp_test.iter_rp_results
    if kind == "rp_judge":
        return rp_test.validate_rp_judge_settings, rp_test.iter_rp_judge
    raise ValueError(f"unknown test kind {kind!r}")


def job_provider(kind: str, model_full: str, settings: dict) -> str:
    """The provider whose FIFO a job waits in: the judge's for a re-judge
    (it is the only provider such a job calls), the tested model's otherwise."""
    if kind == "rp_judge":
        return settings["judge"]["provider"]
    return model_full.partition("::")[0]


def _disk_row(job: Dict[str, Any]) -> Dict[str, Any]:
    row = {key: job[key] for key in _QUEUE_FIELDS}
    if job["status"] in _ACTIVE_STATUSES and job["_cancel"].is_set():
        # A cancel still winding down: a restart must not revive it.
        row.update(status="cancelled", outcome="Cancelled", finished_at=utc_now().isoformat(),
                   done=job.get("done", 0), total=job.get("total", 0), saved=False, score="", verdict="")
    elif job["status"] in _ENDED_STATUSES:
        row.update({key: job.get(key) for key in _ENDED_FIELDS})
    return row


def _persist_queue() -> None:
    """Called under _JOBS_LOCK; config's atomic writer has no import-time I/O."""
    from app.core.config import _atomic_write_json
    path = get_instance_dir() / "suitability_queue.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(path, {
        "jobs": [_disk_row(job) for job in _JOBS.values()],
        "paused": sorted(_PAUSED_PROVIDERS),
    })


def _end(job: Dict[str, Any], status: str, outcome: str) -> None:
    """Mark a job ended, with the sentence the queue shows for it."""
    job["status"] = status
    job["outcome"] = outcome
    if not job.get("finished_at"):
        job["finished_at"] = utc_now().isoformat()


def _done_outcome(summary: Dict[str, Any]) -> str:
    if summary.get("saved"):
        return "Result saved"
    reason = summary.get("not_saved_reason")
    if reason:
        return "Not saved: " + reason
    if summary.get("infra"):
        return ("Not saved: a request failed at the provider (infrastructure error); "
                "results are saved only from a run without one.")
    return "Not saved"


def _load_queue() -> None:
    """Load once under _JOBS_LOCK without writing or starting workers."""
    global _QUEUE_LOADED
    if _QUEUE_LOADED:
        return
    _QUEUE_LOADED = True
    path = get_instance_dir() / "suitability_queue.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise ValueError("expected an object with a jobs list")
    except FileNotFoundError:
        return
    except (OSError, ValueError) as exc:
        logger.warning("Cannot load suitability queue %s: %s", path, exc)
        return
    if "paused" in data:
        paused = data["paused"]
        if not isinstance(paused, list):
            logger.warning("Skipping invalid suitability paused list: %r", paused)
        else:
            for item in paused:
                if isinstance(item, str) and item.strip():
                    _PAUSED_PROVIDERS.add(item.strip())
                else:
                    logger.warning("Skipping invalid paused suitability provider: %r", item)
    for entry in data["jobs"]:
        try:
            if not isinstance(entry, dict):
                raise ValueError("job must be an object")
            job = {key: entry[key] for key in _QUEUE_FIELDS if key != "kind"}
            # Entries written before the RP test existed carry no kind: tools.
            job["kind"] = entry.get("kind", "tools")
            if job["kind"] not in JOB_KINDS:
                raise ValueError("unknown test kind")
            validate, _ = _runner(job["kind"])
            job["settings"] = validate(job["settings"])
            if (any(not isinstance(job[k], str) or not job[k] for k in
                    ("job_id", "model", "provider", "enqueued_at"))
                    or job["provider"] != job_provider(job["kind"], job["model"], job["settings"])
                    or job["status"] not in _ACTIVE_STATUSES + _ENDED_STATUSES
                    or type(job["concurrency"]) is not int or job["concurrency"] < 1
                    or job["job_id"] in _JOBS):
                raise ValueError("invalid job metadata")
            from app.core.timeutils import parse_iso
            if parse_iso(job["enqueued_at"]) is None:
                raise ValueError("invalid enqueued_at")
            job.update(total=0, done=0, checks=[], summary=None, error=None,
                       _request=(job["settings"], job["concurrency"]), _cancel=threading.Event())
            if job["status"] in _ACTIVE_STATUSES:
                job["status"] = "interrupted"
            else:
                ended = {key: entry.get(key) for key in _ENDED_FIELDS}
                counts_ok = all(type(ended[k]) is int and ended[k] >= 0 for k in ("done", "total"))
                if (not isinstance(ended["outcome"], str) or not counts_ok
                        or not isinstance(ended["finished_at"], str) or parse_iso(ended["finished_at"]) is None
                        or ended["saved"] not in (True, False, None)
                        or any(ended[k] is not None and not isinstance(ended[k], (str, int, float))
                               for k in ("score", "verdict"))):
                    raise ValueError("invalid ended job")
                job.update(ended, error=ended["outcome"] if job["status"] == "error" else None)
            _JOBS[job["job_id"]] = job
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("Skipping invalid suitability queue entry: %s", exc)


def _start_provider(provider: str) -> None:
    """Ensure one FIFO worker per unpaused provider, called under _JOBS_LOCK."""
    if provider not in _PAUSED_PROVIDERS and provider not in _ACTIVE_PROVIDERS:
        _ACTIVE_PROVIDERS.add(provider)
        threading.Thread(target=_worker, args=(provider,), daemon=True,
                         name="suit-test-" + provider).start()


def _clean_provider(provider: str) -> str:
    if not isinstance(provider, str):
        raise ValueError("provider must be a non-empty string")
    name = provider.strip()
    if not name:
        raise ValueError("provider must be a non-empty string")
    return name


def pause_provider(provider: str) -> bool:
    """Stop starting new jobs for ``provider``; a running job finishes."""
    with _JOBS_LOCK:
        _load_queue()
        name = _clean_provider(provider)
        if name in _PAUSED_PROVIDERS:
            return False
        _PAUSED_PROVIDERS.add(name)
        _persist_queue()
        return True


def resume_provider(provider: str) -> bool:
    """Lift the pause on ``provider`` and start its worker if jobs are queued."""
    with _JOBS_LOCK:
        _load_queue()
        name = _clean_provider(provider)
        if name not in _PAUSED_PROVIDERS:
            return False
        _PAUSED_PROVIDERS.discard(name)
        _persist_queue()
        if any(j["status"] == "queued" and j["provider"] == name for j in _JOBS.values()):
            _start_provider(name)
        return True


def paused_providers() -> List[str]:
    """Sorted names of paused providers."""
    with _JOBS_LOCK:
        _load_queue()
        return sorted(_PAUSED_PROVIDERS)


def interrupted_jobs() -> List[Dict[str, Any]]:
    with _JOBS_LOCK:
        _load_queue()
        return [_snapshot(j) for j in _JOBS.values() if j["status"] == "interrupted"]


def dismiss_job(job_id: str) -> bool:
    """Remove an ended job from the list (the only way one leaves it)."""
    with _JOBS_LOCK:
        _load_queue()
        job = _JOBS.get(job_id)
        if job is None or job["status"] not in _ENDED_STATUSES:
            return False
        del _JOBS[job_id]
        _persist_queue()
        return True


def resume_interrupted() -> int:
    with _JOBS_LOCK:
        _load_queue()
        jobs = [j for j in _JOBS.values() if j["status"] == "interrupted"]
        for job in jobs:
            job.update(status="queued", total=0, done=0, checks=[], summary=None, error=None)
        _persist_queue()
        for provider in dict.fromkeys(j["provider"] for j in jobs):
            if provider not in _PAUSED_PROVIDERS:
                _start_provider(provider)
        return len(jobs)


def discard_interrupted() -> int:
    with _JOBS_LOCK:
        _load_queue()
        ids = [j["job_id"] for j in _JOBS.values() if j["status"] == "interrupted"]
        for job_id in ids:
            del _JOBS[job_id]
        _persist_queue()
        return len(ids)


def _reset_for_tests() -> None:
    """Simulate a fresh process; callers must first stop all test workers."""
    global _QUEUE_LOADED
    with _JOBS_LOCK:
        if _ACTIVE_PROVIDERS:
            raise RuntimeError("Cannot reset while workers are active")
        _JOBS.clear()
        _PAUSED_PROVIDERS.clear()
        _QUEUE_LOADED = False


def _snapshot(job: Dict[str, Any]) -> Dict[str, Any]:
    from copy import deepcopy
    result = deepcopy({k: v for k, v in job.items() if not k.startswith("_")})
    waiting = [j["job_id"] for j in _JOBS.values() if j["status"] == "queued"
               and j["provider"] == job["provider"]]
    result["position"] = waiting.index(job["job_id"]) + 1 if job["status"] == "queued" else 0
    finished = job.get("finished_at")
    if finished:
        from app.core.timeutils import parse_iso
        result["finished_ago_s"] = round((utc_now() - parse_iso(finished)).total_seconds(), 1)
    else:
        result["finished_ago_s"] = None
    return result


def _run_job(job: Dict[str, Any]) -> None:
    try:
        _, iterate = _runner(job.get("kind", "tools"))
        for ev in iterate(job["model"], settings=job["settings"],
                          cancel_event=job["_cancel"],
                          concurrency=job["concurrency"]):
            with _JOBS_LOCK:
                if job["_cancel"].is_set():
                    continue
                kind = ev.get("type")
                if kind == "start":
                    job["total"] = ev.get("total", 0)
                elif kind == "progress":
                    job["done"] = max(job.get("done", 0), ev.get("done", 0))
                    job["phase"] = ev.get("phase")
                elif kind == "check":
                    job["checks"].append({k: v for k, v in ev.items() if k not in ("type", "index")})
                    job["done"] = max(job.get("done", 0), len(job["checks"]))
                elif kind == "done":
                    summary = ev.get("summary") or {}
                    job["summary"] = summary
                    job.update(saved=bool(summary.get("saved")),
                               score=summary.get("score") if job.get("kind", "tools") == "tools" else summary.get("overall"),
                               verdict=summary.get("verdict") or "")
                    _end(job, "done", _done_outcome(summary))
                    _persist_queue()
                elif kind == "error":
                    job["error"] = ev.get("message") or "Test failed"
                    if isinstance(ev.get("checks"), list):
                        # The cases finished before the failure stay visible.
                        job["checks"] = list(ev["checks"])
                    job["saved"] = False
                    _end(job, "error", job["error"])
                    _persist_queue()
    except Exception as exc:
        logger.error("suitability job %s crashed: %s", job["model"], exc)
        with _JOBS_LOCK:
            job["error"] = f"The test crashed: {exc}"
            job["saved"] = False
            _end(job, "error", job["error"])
    finally:
        with _JOBS_LOCK:
            if job["_cancel"].is_set():
                job["saved"] = False
                _end(job, "cancelled", "Cancelled")
            elif job["status"] == "running":
                job["error"] = "The test ended without a result"
                job["saved"] = False
                _end(job, "error", job["error"])
            _persist_queue()


def _worker(provider: str) -> None:
    try:
        while True:
            with _JOBS_LOCK:
                if provider in _PAUSED_PROVIDERS:
                    _ACTIVE_PROVIDERS.discard(provider)
                    return
                job = next((j for j in _JOBS.values() if j["status"] == "queued"
                            and j["provider"] == provider), None)
                if job is None:
                    _ACTIVE_PROVIDERS.discard(provider)
                    return
                job["status"] = "running"
                _persist_queue()
            _run_job(job)
    except OSError as exc:
        # A failed write must not leave a dead worker registered forever.
        with _JOBS_LOCK:
            if job["_cancel"].is_set():
                _end(job, "cancelled", "Cancelled")
            else:
                job["status"] = "interrupted"
            _ACTIVE_PROVIDERS.discard(provider)
            logger.error("Suitability queue write failed for %s; worker stopped: %s", provider, exc)
            try:
                _persist_queue()
            except OSError:
                pass  # The previous atomic file remains recoverable on restart.


def enqueue_test(model_full: str, *, settings: dict,
                 concurrency: int = 3, kind: str = "tools") -> Dict[str, Any]:
    """Queue a frozen explicit request, FIFO within each provider."""
    from copy import deepcopy
    from uuid import uuid4
    if kind not in JOB_KINDS:
        raise ValueError(f"unknown test kind {kind!r}")
    validate, _ = _runner(kind)
    settings = validate(settings)
    provider = job_provider(kind, model_full, settings)
    request = deepcopy((settings, concurrency))
    with _JOBS_LOCK:
        _load_queue()
        for job in _JOBS.values():
            if (job["model"] == model_full and job["status"] in _ACTIVE_STATUSES
                    and job.get("kind", "tools") == kind and job["_request"] == request):
                return _snapshot(job)
        job = {"job_id": uuid4().hex, "model": model_full, "provider": provider, "kind": kind,
               "status": "queued", "total": 0, "done": 0, "checks": [],
               "summary": None, "error": None, "settings": settings,
               "concurrency": concurrency, "enqueued_at": utc_now().isoformat(),
               "_request": request, "_cancel": threading.Event()}
        _JOBS[job["job_id"]] = job
        _persist_queue()
        if provider not in _PAUSED_PROVIDERS:
            _start_provider(provider)
        return _snapshot(job)


def cancel_test(job_id: str) -> bool:
    with _JOBS_LOCK:
        _load_queue()
        job = _JOBS.get(job_id)
        if job is None or job["status"] not in _ACTIVE_STATUSES:
            return False
        if job["status"] == "interrupted":
            del _JOBS[job_id]
            _persist_queue()
            return True
        job["_cancel"].set()
        if job["status"] == "queued":
            job["saved"] = False
            _end(job, "cancelled", "Cancelled before it started")
        _persist_queue()
        return True


def get_job(job_id: str) -> Optional[Dict[str, Any]]:
    with _JOBS_LOCK:
        _load_queue()
        job = _JOBS.get(job_id)
        return _snapshot(job) if job else None


def list_jobs() -> List[Dict[str, Any]]:
    """Active FIFO first, then terminal jobs in submission order."""
    with _JOBS_LOCK:
        _load_queue()
        jobs = list(_JOBS.values())
        ordered = ([j for j in jobs if j["status"] == "running"]
                   + [j for j in jobs if j["status"] == "queued"]
                   + [j for j in jobs if j["status"] == "interrupted"]
                   + [j for j in jobs if j["status"] not in _ACTIVE_STATUSES])
        return [_snapshot(j) for j in ordered]
