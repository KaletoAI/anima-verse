#!/usr/bin/env python3
"""Smoke: Magic Prompt — capability, per-entry resolution, the request key and the revised prompt
(app/imagegen/magic_prompt.py; spec docs/superpowers/specs/2026-12-19-magic-prompt-design.md).

Usage:  ./.venv/bin/python scripts/smoke_magic_prompt.py

No server, no network, no world DB: the hub schema read and the hub POST are stubbed, routing runs on fake
backends in a real BackendPool, the GPU queue is a fake that runs the job on a NEW thread (a thread inherits no
context variables — the same situation as the real channel worker).

Hub contract (verified live 2026-12-19 on Qwen2.1-UC): the alias schema lists
{"name": "use_magic_prompt", "type": "bool", "default": false} in "params"; the OpenAI images response carries
data[i].revised_prompt.

EXPECTED (by hand):
[1] schema_default: params with use_magic_prompt default false -> False; default true -> True; params without it ->
    None; schema None -> None. supported(backend): openai_diffusion + that schema -> False; the schema read raising
    -> None; a backend of another api_type -> None (the schema is not even read).
[2] entry_value with image_generation.magic_prompt = {"photo": {"Qwen*": true, "Flux*": false}}:
    ("photo", "Qwen*") -> True, ("photo", "Flux*") -> False, ("photo", "Z*") -> None, ("event", "Qwen*") -> None;
    a malformed {"photo": true} -> None.
[3] run_routed, chain ["qdead1", "qok2"], stored {"qdead1": true, "qok2": false}, both supported (q* names),
    qdead1 fails with HTTP 500 (cooldown -> BackendFailedError -> re-run): render sees CURRENT [True, False];
    route.magic_prompt False; route_meta(route)["routing"]["magic_prompt"] False.
    Same chain inside override(True): render sees [True, True].
    Chain ["plain1"] (unsupported) with a stored true: render sees [None], route_meta has no magic_prompt key.
    After run_routed CURRENT is None again.
[4] openai_diffusion generate() inside current(True), schema default false:
    payload["use_magic_prompt"] is True; log_meta["magic_prompt"] True; response revised_prompt "X used" ->
    log_meta["revised_prompt"] == "X used"; the logged row carries both; params keep no "_revised_prompt" /
    "_magic_prompt".
    current(None) -> no key in the payload, no "magic_prompt" in log_meta.
    An alias without the param (schema {"params": []}) inside current(True) -> no key.
    A response without revised_prompt -> no "revised_prompt" in log_meta.
    _generate_edits inside current(False) -> form field "use_magic_prompt" == "false".
[5] run_on_backend_channel: the caller sets current(True); the gen_fn runs on another thread and sees True.
[6] save validation: {"photo": {"Qwen*": true}} -> ""; {"photo": true}, an occasion "video" (not an image
    occasion), an unknown occasion and a non-bool value -> an error starting "Magic Prompt:".
    Pruning with chain photo = ["Qwen*", "Flux*"]: {"photo": {"Qwen*": true, "Gone*": false}, "event": {"X": true}}
    -> {"photo": {"Qwen*": true}} (event has no stored chain; its default chain does not hold "X").
    A table pruned to nothing removes the key.
[7] the Rules page's backend list (GET /admin/settings/image-routing/backends) carries magic_prompt (False for a
    supporting alias with default off); describe_backend itself never asks (it runs per render); explain_occasion's chain
    row carries {"supported": False, "value": True} for an entry stored true.
[8] dialog presets (location_gallery): chain of "photo" = ["Qwen*", "Flux*"], stored {"Qwen*": true}.
    _magic_option: "Qwen A" (hub default false) -> True (its entry is stored true); "Flux B" (hub default false,
    entry without a value) -> False (hub default); "Plain" (no param) -> None; occasion "" -> hub default False.
    magic_prompt.preset_of of an explain row resolved to "Qwen A" at position 1 whose chain row carries
    {"supported": False, "value": True} -> {"supported": True, "default": True}; value None -> default False
    (the hub default); supported None -> {"supported": False, "default": False}; nothing resolved -> the same.
[9] request parsing: parse_override(True/False) -> True/False; " False " -> False (form posts); "1"/None/"" -> None.
    stored_or(None, {"magic_prompt": True}) -> True; stored_or(False, {"magic_prompt": True}) -> False (the
    request wins); stored_or(None, {}) / stored_or(None, None) / stored_or(None, {"magic_prompt": "yes"}) -> None.
"""
import base64
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _smoke_image_routing import scratch  # noqa: E402

os.environ["ANIMATION_CLIPS_DIR"] = scratch("magic-prompt-clips-")
from app.core import paths  # noqa: E402
paths.init(scratch("magic-prompt-storage-"))

from _smoke_image_routing import FAILS, Fake, check  # noqa: E402
from app.imagegen import magic_prompt, prompt_limit, routing  # noqa: E402
from app.imagegen.backends.openai_diffusion import OpenAIDiffusionBackend  # noqa: E402
from app.imagegen.selection import BackendPool  # noqa: E402

SCHEMA_OFF = {"params": [{"name": "width", "type": "int"},
                         {"name": "use_magic_prompt", "type": "bool", "default": False}]}
SCHEMA_ON = {"params": [{"name": "use_magic_prompt", "type": "bool", "default": True}]}

print("[1] capability")
check("1 default false", magic_prompt.schema_default(SCHEMA_OFF), False)
check("1 default true", magic_prompt.schema_default(SCHEMA_ON), True)
check("1 not declared", magic_prompt.schema_default({"params": [{"name": "width"}]}), None)
check("1 no schema", magic_prompt.schema_default(None), None)
hub = OpenAIDiffusionBackend("Qwen A", "http://hub.invalid", 1.0, "FAKE_MP_A_", model="Qwen2.1-UC")
with patch.object(prompt_limit, "hub_schema", lambda *a, **k: SCHEMA_OFF):
    check("1 supported", magic_prompt.supported(hub), False)
def _boom(*a, **k):
    raise RuntimeError("hub down")
with patch.object(prompt_limit, "hub_schema", _boom):
    check("1 schema read raises", magic_prompt.supported(hub), None)
reads = []
with patch.object(prompt_limit, "hub_schema", lambda *a, **k: reads.append(a) or SCHEMA_OFF):
    check("1 other api_type", magic_prompt.supported(Fake("x")), None)
check("1 other api_type reads no schema", reads, [])

print("[2] entry switch")
from app.core import config  # noqa: E402
TABLE = {"photo": {"Qwen*": True, "Flux*": False}}
_real_get = config.get
def _get(key, default=None):
    if key == "image_generation.magic_prompt":
        return TABLE
    return _real_get(key, default)
with patch.object(config, "get", _get):
    check("2 Qwen*", magic_prompt.entry_value("photo", "Qwen*"), True)
    check("2 Flux*", magic_prompt.entry_value("photo", "Flux*"), False)
    check("2 unknown entry", magic_prompt.entry_value("photo", "Z*"), None)
    check("2 unknown occasion", magic_prompt.entry_value("event", "Qwen*"), None)
    TABLE = {"photo": True}
    check("2 malformed", magic_prompt.entry_value("photo", "Qwen*"), None)

print("[3] run_routed")
_REAL_RULES = routing._rules
def run(rules, stored, override=None):
    global TABLE
    TABLE = {"photo": stored}
    backends = [Fake(n, env_prefix="FAKE_MP_R_") for n in rules]
    pool = BackendPool(backends)
    routing._rules = lambda occasion: list(rules) if occasion == "photo" else []
    seen = []

    def op(b):
        if b.name.startswith("qdead"):
            raise RuntimeError("HTTP 500: gone")
        return [b"img"]

    def render(backend):
        seen.append(magic_prompt.CURRENT.get())
        result, _used = pool.run_on_backend(backend, op=op)
        return result

    sup = lambda b: False if str(getattr(b, "name", "")).startswith("q") else None
    with patch.object(config, "get", _get), patch.object(magic_prompt, "supported", sup):
        if override is None:
            _out, route = routing.run_routed("photo", render, pool=pool)
        else:
            with magic_prompt.override(override):
                _out, route = routing.run_routed("photo", render, pool=pool)
    return seen, route
try:
    seen, route = run(["qdead1", "qok2"], {"qdead1": True, "qok2": False})
    check("3 per entry", seen, [True, False])
    check("3 route value", route.magic_prompt, False)
    check("3 route_meta", routing.route_meta(route)["routing"].get("magic_prompt"), False)
    seen, _route = run(["qdead1", "qok2"], {"qdead1": True, "qok2": False}, override=True)
    check("3 override", seen, [True, True])
    seen, route = run(["plain1"], {"plain1": True})
    check("3 unsupported", seen, [None])
    check("3 unsupported meta", "magic_prompt" in routing.route_meta(route)["routing"], False)
    check("3 reset", magic_prompt.CURRENT.get(), None)
finally:
    routing._rules = _REAL_RULES

print("[4] request + revised prompt")
IMG = base64.b64encode(b"png-bytes").decode()
class Resp:
    status_code = 200
    def __init__(self, body):
        self._body = body
    def json(self):
        return self._body
def run_generate(value, schema, body):
    sent, rows = {}, []
    def post(self, endpoint, *, json=None, files=None, data=None):
        sent.update(json or data or {})
        return Resp(body)
    import app.utils.image_prompt_logger as ipl
    params = {"seed": 7}
    log_meta = {"agent_name": ""}
    with patch.object(prompt_limit, "hub_schema", lambda *a, **k: schema), \
            patch.object(OpenAIDiffusionBackend, "_post_gateway", post), \
            patch.object(ipl, "log_image_prompt", lambda **kw: rows.append(kw)):
        with magic_prompt.current(value):
            out = hub.generate("a cafe", "", params, log_meta=log_meta)
    return out, sent, log_meta, rows, params
out, sent, meta, rows, params = run_generate(True, SCHEMA_OFF,
                                             {"data": [{"b64_json": IMG, "revised_prompt": "X used"}]})
check("4 image", out, [b"png-bytes"])
check("4 key sent", sent.get("use_magic_prompt"), True)
check("4 meta flag", meta.get("magic_prompt"), True)
check("4 meta revised", meta.get("revised_prompt"), "X used")
check("4 log row", (rows[0].get("magic_prompt"), rows[0].get("revised_prompt")) if rows else None, (True, "X used"))
check("4 params clean", sorted(k for k in params if k.startswith("_")), [])
_out, sent, meta, _rows, _p = run_generate(None, SCHEMA_OFF, {"data": [{"b64_json": IMG}]})
check("4 none -> no key", "use_magic_prompt" in sent, False)
check("4 none -> no meta", "magic_prompt" in meta, False)
_out, sent, _meta, _rows, _p = run_generate(True, {"params": []}, {"data": [{"b64_json": IMG}]})
check("4 alias without param", "use_magic_prompt" in sent, False)
_out, _sent, meta, _rows, _p = run_generate(True, SCHEMA_OFF, {"data": [{"b64_json": IMG}]})
check("4 no revised", "revised_prompt" in meta, False)
ref = Path(tempfile.mkdtemp(prefix="magic-prompt-ref-")) / "r.png"
ref.write_bytes(b"ref")
form = {}
def post_edits(self, endpoint, *, json=None, files=None, data=None):
    form.update(data or {})
    return Resp({"data": [{"b64_json": IMG}]})
with patch.object(prompt_limit, "hub_schema", lambda *a, **k: SCHEMA_OFF), \
        patch.object(OpenAIDiffusionBackend, "_post_gateway", post_edits), magic_prompt.current(False):
    hub._generate_edits("edit it", "", {"reference_images": {"input_reference_image_1": str(ref)}})
check("4 edits form", form.get("use_magic_prompt"), "false")

print("[5] channel worker")
from app.imagegen import service as service_mod  # noqa: E402
class FakeQueue:
    def submit_gpu_task(self, *, callable_fn, **kw):
        box = {}
        t = threading.Thread(target=lambda: box.update(r=callable_fn()))
        t.start()
        t.join()
        return box["r"]
import app.core.llm_queue as llm_queue  # noqa: E402
with patch.object(llm_queue, "get_llm_queue", lambda: FakeQueue()), \
        patch.object(service_mod, "media_generation_enabled", lambda: True), \
        patch.object(prompt_limit, "resolve_limit", lambda b: None), magic_prompt.current(True):
    got = service_mod.ImageService.run_on_backend_channel(
        Fake("chan1"), lambda: magic_prompt.CURRENT.get(), task_type="image_gen")
check("5 worker sees the caller's value", got, True)

print("[6] save validation + pruning")
from app.routes import admin_settings as adm  # noqa: E402
check("6 ok", adm._validate_magic_prompt({"magic_prompt": {"photo": {"Qwen*": True}}}), "")
check("6 not nested", adm._validate_magic_prompt({"magic_prompt": {"photo": True}}).startswith("Magic Prompt:"), True)
check("6 video occasion", adm._validate_magic_prompt({"magic_prompt": {"video": {"x": True}}}).startswith("Magic Prompt:"), True)
check("6 unknown occasion", adm._validate_magic_prompt({"magic_prompt": {"nope": {"x": True}}}).startswith("Magic Prompt:"), True)
check("6 non-bool", adm._validate_magic_prompt({"magic_prompt": {"photo": {"x": 1}}}).startswith("Magic Prompt:"), True)
ig = {"routing": {"photo": ["Qwen*", "Flux*"]}, "magic_prompt": {"photo": {"Qwen*": True, "Gone*": False}, "event": {"X": True}}}
adm._prune_magic_prompt(ig)
check("6 prune stale entry and empty occasion", ig["magic_prompt"], {"photo": {"Qwen*": True}})
ig = {"routing": {"photo": ["Qwen*"]}, "magic_prompt": {"photo": {"Old*": True}}}
adm._prune_magic_prompt(ig)
check("6 prune to nothing drops the key", "magic_prompt" in ig, False)

print("[7] backend row + explain row")
class _Svc:
    backends = [Fake("rowq", env_prefix="FAKE_MP_S_")]
import app.imagegen.service as _svc_mod  # noqa: E402
with patch.object(_svc_mod, "get_image_service", lambda: _Svc()), patch.object(magic_prompt, "supported", lambda b: False):
    rows7 = adm.settings_image_routing_backends(user=None)
check("7 backends endpoint", rows7[0].get("magic_prompt") if rows7 else None, False)
reads7 = []
with patch.object(magic_prompt, "supported", lambda b: reads7.append(b) or False):
    routing.describe_backend(Fake("rowq2"))
check("7 describe_backend reads no schema (hot path)", reads7, [])
TABLE = {"photo": {"rowq": True}}
_rules_backup = routing._rules
try:
    routing._rules = lambda occasion: ["rowq"] if occasion == "photo" else []
    pool = BackendPool([Fake("rowq", env_prefix="FAKE_MP_X_")])
    with patch.object(config, "get", _get), patch.object(magic_prompt, "supported", lambda b: False):
        row = routing.explain_occasion("photo", pool=pool)
    check("7 explain row", row["chain"][0].get("magic_prompt"), {"supported": False, "value": True})
finally:
    routing._rules = _rules_backup

print("[8] dialog presets")
from app.core import location_gallery  # noqa: E402
q8 = Fake("Qwen A"); f8 = Fake("Flux B"); p8 = Fake("Plain")
_sup8 = {"Qwen A": False, "Flux B": False, "Plain": None}
with patch.object(magic_prompt, "supported", lambda b: _sup8[b.name]), \
        patch.object(routing, "chain_for", lambda occ, *a, **k: [("Qwen*", "rule", 1), ("Flux*", "rule", 2)]
                     if occ == "photo" else []), \
        patch.object(magic_prompt, "entry_value", lambda occ, spec: {"Qwen*": True}.get(spec) if occ == "photo" else None):
    check("8 option entry stored", location_gallery._magic_option(q8, "photo"), True)
    check("8 option hub default", location_gallery._magic_option(f8, "photo"), False)
    check("8 option unsupported", location_gallery._magic_option(p8, "photo"), None)
    check("8 option no occasion", location_gallery._magic_option(q8, ""), False)
row8 = {"resolved": "Qwen A", "position": 1,
        "chain": [{"position": 1, "backend": "Qwen A", "magic_prompt": {"supported": False, "value": True}}]}
check("8 resolved entry value", magic_prompt.preset_of(row8), {"supported": True, "default": True})
row8["chain"][0]["magic_prompt"] = {"supported": False, "value": None}
check("8 resolved hub default", magic_prompt.preset_of(row8), {"supported": True, "default": False})
row8["chain"][0]["magic_prompt"] = {"supported": None, "value": True}
check("8 resolved unsupported", magic_prompt.preset_of(row8), {"supported": False, "default": False})
check("8 nothing resolved", magic_prompt.preset_of({"resolved": None, "position": None, "chain": []}),
      {"supported": False, "default": False})

print("[9] request parsing")
check("9 parse true", magic_prompt.parse_override(True), True)
check("9 parse false", magic_prompt.parse_override(False), False)
check("9 parse strings", [magic_prompt.parse_override(v) for v in (" False ", "1", None, "")], [False, None, None, None])
check("9 stored", magic_prompt.stored_or(None, {"magic_prompt": True}), True)
check("9 request wins", magic_prompt.stored_or(False, {"magic_prompt": True}), False)
check("9 nothing", [magic_prompt.stored_or(None, m) for m in ({}, None, {"magic_prompt": "yes"})], [None] * 3)

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s): {', '.join(FAILS)}")
    sys.exit(1)
print("ALL OK")
