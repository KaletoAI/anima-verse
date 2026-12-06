#!/usr/bin/env python3
"""Sampler presets storage, HTTP routes, RP settings and omit_temperature checks.

Usage: ./.venv/bin/python scripts/smoke_sampler_presets.py

Hand-derived expectations:
- Preset storage (sampler_presets section in model_capabilities.json):
  - Saving for "DX10-01::Qwen3.5-9B" stores key "dx10-01::qwen3.5-9b" (lowercased),
    preserves "model": "DX10-01::Qwen3.5-9B" (original casing), adds an aware UTC
    ISO "updated_at" stamp, and leaves existing "models" / "rp_results" untouched.
  - get_sampler_preset looks up case-insensitively ("dx10-01::QWEN3.5-9b" finds it,
    unknown model returns None); delete_sampler_preset removes it case-insensitively
    and returns True first, False when already absent.
  - Known keys only: temperature (None or 0..2), top_p (None or 0.01..1),
    repetition_penalty (None or 0..1.5), thinking_budget (int 0..3000),
    extra_params (dict with finite numbers via parse_extra_params),
    source in {"card", "generation_config", "provider_docs", "none", "own"},
    note (str of length <= 500). Out-of-range numbers, booleans, non-finite floats,
    unknown keys, invalid/missing source, note length 501, and malformed model_full
    all raise ValueError.
  - temperature=None persists as JSON null on disk and reads back as None.
- HTTP routes (/admin/settings/llm-sampler-presets and .../delete):
  - Declare require_admin, reject anonymous with 401 and non-admin user with 403,
    allow admin with 200.
  - Reject malformed JSON, non-dict bodies, missing/extra keys, blank/non-string
    provider or model, "::" in provider, and invalid presets with 400.
- RP settings & clients:
  - validate_rp_settings({... "temperature": None ...}) keeps None; omitting
    "temperature" keeps the default 0.8.
  - LLMClient(..., temperature=None)._build_kwargs() omits "temperature" (and sends
    no "temperature" key over the wire); temperature=0.5 sends 0.5, 0.0 sends 0.0.
  - AnthropicLLMClient(..., temperature=None) omits "temperature" from extra_body
    and wire JSON (both sync invoke and async stream); temperature=0.5 sends 0.5.
  - LLMInstance.create_llm(omit_temperature=True) yields client.temperature is None
    for both OpenAI and Anthropic providers, while create_llm() and
    create_llm(temperature=None) retain instance.temperature (0.7) for other callers.
  - iter_rp_results with temperature=None passes omit_temperature=True so the model
    client runs with temperature=None; _sampler_info omits "temperature" and
    anti_repetition_overrides(base_temperature=None) skips temperature arithmetic.
All storage is isolated in a TemporaryDirectory.
"""
import asyncio
import inspect
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import paths


def check(label: str, condition: bool, detail: object = "") -> None:
    if not condition:
        print(f"FAIL: {label}" + (f" ({detail!r})" if detail != "" else ""))
        sys.exit(1)
    print(f"PASS: {label}")


def expect_value_error(label: str, fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
    except ValueError:
        print(f"PASS: {label}")
        return
    print(f"FAIL: {label} (accepted without ValueError)")
    sys.exit(1)


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    os.environ["STORAGE_DIR"] = str(root / "world")
    os.environ["INSTANCE_DIR"] = str(root / "instance")
    paths.init(root / "world")
    paths.init_instance(root / "instance")

    import anthropic
    import httpx
    import httpx2
    import openai
    from fastapi import HTTPException, Request
    from fastapi.responses import JSONResponse

    from app.core import auth_dependency as auth
    from app.core import config, llm_client, llm_router, model_capabilities as caps, rp_test
    from app.core.auth_dependency import require_admin
    from app.core.provider import Provider
    from app.core.timeutils import parse_iso
    from app.routes import admin_settings as routes
    from app.utils.history_manager import anti_repetition_overrides
    from app.utils.llm_logger import _sampler_info

    (root / "world").mkdir(parents=True, exist_ok=True)
    (root / "world" / "config.json").write_text("{}")
    config.load(root / "world" / "config.json", instance_path=root / "instance" / "config.json")

    caps_file = root / "model_capabilities.json"
    out_file = root / "model_capabilities_outputs.json"
    seed = {
        "_comment": "Test file.",
        "models": {"demo": {"vision": True}},
        "rp_results": {"p::m": {"scorer_version": "rp-1", "overall": 80.0}},
    }
    caps_file.write_text(json.dumps(seed), encoding="utf-8")

    with patch.object(caps, "_caps_path", return_value=caps_file), patch.object(
            caps, "_outputs_path", return_value=out_file):
        caps.invalidate_cache()

        # 1. Save, case-insensitive read, list and delete.
        check("initially empty presets", caps.get_all_sampler_presets() == {})
        check("missing preset is None", caps.get_sampler_preset("DX10-01::Qwen3.5-9B") is None)

        saved = caps.save_sampler_preset("DX10-01::Qwen3.5-9B", {
            "temperature": 0.1,
            "top_p": 0.95,
            "repetition_penalty": 1.05,
            "thinking_budget": 600,
            "extra_params": {"presence_penalty": 1.5},
            "source": "card",
            "note": "https://huggingface.co/example/model",
        })
        check("saved preserves original model casing", saved["model"] == "DX10-01::Qwen3.5-9B", saved)
        check("saved updated_at is aware UTC ISO", parse_iso(saved["updated_at"]).tzinfo is not None, saved["updated_at"])
        check("saved fields match", (
            saved["temperature"], saved["top_p"], saved["repetition_penalty"],
            saved["thinking_budget"], saved["extra_params"], saved["source"], saved["note"]
        ) == (0.1, 0.95, 1.05, 600, {"presence_penalty": 1.5}, "card", "https://huggingface.co/example/model"))

        all_presets = caps.get_all_sampler_presets()
        check("lowercased key in get_all_sampler_presets", list(all_presets) == ["dx10-01::qwen3.5-9b"], all_presets)
        check("case-insensitive get_sampler_preset",
              caps.get_sampler_preset("dx10-01::QWEN3.5-9b") == saved)
        check("whitespace-trimmed get_sampler_preset",
              caps.get_sampler_preset("  DX10-01 :: qwen3.5-9b  ") == saved)

        disk = json.loads(caps_file.read_text(encoding="utf-8"))
        check("other sections preserved on disk",
              disk["models"] == seed["models"] and disk["rp_results"] == seed["rp_results"])

        # 2. temperature: null stored and read back across all 5 sources + boundary values.
        for src in ("card", "generation_config", "provider_docs", "none", "own"):
            null_saved = caps.save_sampler_preset("vLLM::AutoTemp", {
                "temperature": None,
                "top_p": None,
                "repetition_penalty": None,
                "thinking_budget": 0,
                "extra_params": {},
                "source": src,
                "note": "x" * 500,
            })
            check(f"temperature None + source={src}", null_saved["temperature"] is None and null_saved["source"] == src)
        raw_entry = json.loads(caps_file.read_text(encoding="utf-8"))["sampler_presets"]["vllm::autotemp"]
        check("temperature persisted as JSON null", raw_entry["temperature"] is None and "temperature" in raw_entry)
        check("get_sampler_preset returns temperature None",
              caps.get_sampler_preset("VLLM::autotemp")["temperature"] is None)

        bounds = caps.save_sampler_preset("P::Bounds", {
            "temperature": 0,
            "top_p": 0.01,
            "repetition_penalty": 0,
            "thinking_budget": 3000,
            "extra_params": {"top_k": 20},
            "source": "own",
            "note": "",
        })
        check("lower/upper boundary values accepted",
              (bounds["temperature"], bounds["top_p"], bounds["repetition_penalty"], bounds["thinking_budget"])
              == (0, 0.01, 0, 3000))
        upper_bounds = caps.save_sampler_preset("P::Bounds", {
            "temperature": 2,
            "top_p": 1,
            "repetition_penalty": 1.5,
            "thinking_budget": 0,
            "extra_params": {},
            "source": "own",
            "note": "",
        })
        check("upper temperature/top_p/penalty accepted",
              (upper_bounds["temperature"], upper_bounds["top_p"], upper_bounds["repetition_penalty"]) == (2, 1, 1.5))

        check("delete_sampler_preset case-insensitive True", caps.delete_sampler_preset("dx10-01::QWEN3.5-9B") is True)
        check("deleted preset is gone", caps.get_sampler_preset("DX10-01::Qwen3.5-9B") is None)
        check("delete_sampler_preset second time False", caps.delete_sampler_preset("DX10-01::Qwen3.5-9B") is False)

        # 3. Validation rejections.
        valid_base = {
            "temperature": 0.7,
            "top_p": 0.9,
            "repetition_penalty": 1.1,
            "thinking_budget": 300,
            "extra_params": {},
            "source": "card",
            "note": "ok",
        }
        invalid_presets = [
            ("non-dict None", None),
            ("non-dict list", []),
            ("empty dict missing source", {}),
            ("unknown key", {**valid_base, "unknown": 1}),
            ("max_tokens not a preset key", {**valid_base, "max_tokens": 100}),
            ("model metadata key rejected", {**valid_base, "model": "P::M"}),
            ("updated_at metadata key rejected", {**valid_base, "updated_at": "2026-01-01T00:00:00+00:00"}),
            ("temperature < 0", {**valid_base, "temperature": -0.01}),
            ("temperature > 2", {**valid_base, "temperature": 2.01}),
            ("temperature bool", {**valid_base, "temperature": True}),
            ("temperature str", {**valid_base, "temperature": "0.5"}),
            ("temperature nan", {**valid_base, "temperature": float("nan")}),
            ("temperature inf", {**valid_base, "temperature": float("inf")}),
            ("top_p 0", {**valid_base, "top_p": 0}),
            ("top_p < 0.01", {**valid_base, "top_p": 0.009}),
            ("top_p > 1", {**valid_base, "top_p": 1.01}),
            ("top_p bool", {**valid_base, "top_p": False}),
            ("repetition_penalty < 0", {**valid_base, "repetition_penalty": -0.01}),
            ("repetition_penalty > 1.5", {**valid_base, "repetition_penalty": 1.51}),
            ("repetition_penalty bool", {**valid_base, "repetition_penalty": True}),
            ("thinking_budget < 0", {**valid_base, "thinking_budget": -1}),
            ("thinking_budget > 3000", {**valid_base, "thinking_budget": 3001}),
            ("thinking_budget float", {**valid_base, "thinking_budget": 300.0}),
            ("thinking_budget bool", {**valid_base, "thinking_budget": True}),
            ("thinking_budget None", {**valid_base, "thinking_budget": None}),
            ("extra_params string", {**valid_base, "extra_params": "{}"}),
            ("extra_params list", {**valid_base, "extra_params": []}),
            ("extra_params nan", {**valid_base, "extra_params": {"x": float("nan")}}),
            ("source empty", {**valid_base, "source": ""}),
            ("source unknown", {**valid_base, "source": "blog"}),
            ("source None", {**valid_base, "source": None}),
            ("source int", {**valid_base, "source": 5}),
            ("note > 500", {**valid_base, "note": "a" * 501}),
            ("note None", {**valid_base, "note": None}),
            ("note int", {**valid_base, "note": 123}),
        ]
        for label, bad in invalid_presets:
            expect_value_error(f"reject preset ({label})", caps.save_sampler_preset, "P::M", bad)

        for bad_model in ("", "   ", "noseparator", "P::", "::M", "  ::  ", None, 42):
            expect_value_error(f"reject model_full {bad_model!r}", caps.save_sampler_preset, bad_model, valid_base)

        # 4. HTTP auth gate (401/403/200), require_admin signature, 400 on bad bodies, and CRUD round-trip.
        for endpoint in (routes.llm_sampler_presets_get, routes.llm_sampler_presets_save,
                         routes.llm_sampler_presets_delete):
            check(f"{endpoint.__name__} declares require_admin",
                  inspect.signature(endpoint).parameters["user"].default.dependency is require_admin)

        def make_request(method: str, path: str, body: bytes = b"") -> Request:
            delivered = False

            async def receive():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.request", "body": b"", "more_body": False}

            return Request({
                "type": "http", "method": method, "scheme": "http", "path": path,
                "headers": [(b"content-type", b"application/json")],
                "query_string": b"", "server": ("test", 80),
            }, receive)

        async def check_http():
            async def reached(_request):
                return JSONResponse({"reached": True})

            for method, path in (
                ("GET", "/admin/settings/llm-sampler-presets"),
                ("POST", "/admin/settings/llm-sampler-presets"),
                ("POST", "/admin/settings/llm-sampler-presets/delete"),
            ):
                for user, expected in ((None, 401), ({"role": "user"}, 403), ({"role": "admin"}, 200)):
                    req = make_request(method, path)
                    token = auth.current_user_ctx.set(user)
                    try:
                        resp = await auth.auth_gate_middleware(req, reached)
                        check(f"auth_gate {method} {path} user={user} -> {expected}", resp.status_code == expected, resp.status_code)
                    finally:
                        auth.current_user_ctx.reset(token)
                    with patch.object(auth, "_get_session_user", return_value=user):
                        try:
                            require_admin(req)
                        except HTTPException as exc:
                            check(f"require_admin {method} {path} -> {expected}", exc.status_code == expected, exc.status_code)
                        else:
                            check(f"require_admin {method} {path} -> 200", expected == 200)

            bad_save_bodies = [
                b"",
                b"{broken",
                b"[]",
                b"{}",
                b'{"provider": "P", "model": "M"}',
                b'{"provider": "P", "model": "M", "preset": {"source": "card"}, "extra": 1}',
                b'{"provider": "", "model": "M", "preset": {"source": "card"}}',
                b'{"provider": "   ", "model": "M", "preset": {"source": "card"}}',
                b'{"provider": "A::B", "model": "M", "preset": {"source": "card"}}',
                b'{"provider": "P", "model": " ", "preset": {"source": "card"}}',
                b'{"provider": 5, "model": "M", "preset": {"source": "card"}}',
                b'{"provider": "P", "model": null, "preset": {"source": "card"}}',
                b'{"provider": "P", "model": "M", "preset": {"temperature": 5, "source": "card"}}',
                b'{"provider": "P", "model": "M", "preset": {"source": "invalid"}}',
                b'{"provider": "P", "model": "M", "preset": {"source": "card", "bogus": 1}}',
            ]
            for raw in bad_save_bodies:
                try:
                    await routes.llm_sampler_presets_save(
                        make_request("POST", "/admin/settings/llm-sampler-presets", raw), user={})
                    check(f"save rejects {raw!r}", False)
                except HTTPException as exc:
                    check(f"save 400 on {raw[:40]!r}", exc.status_code == 400, exc.status_code)

            bad_delete_bodies = [
                b"",
                b"{broken",
                b"[]",
                b"{}",
                b'{"provider": "P"}',
                b'{"provider": "P", "model": "M", "extra": 1}',
                b'{"provider": "", "model": "M"}',
                b'{"provider": "A::B", "model": "M"}',
                b'{"provider": "P", "model": "   "}',
                b'{"provider": 5, "model": "M"}',
            ]
            for raw in bad_delete_bodies:
                try:
                    await routes.llm_sampler_presets_delete(
                        make_request("POST", "/admin/settings/llm-sampler-presets/delete", raw), user={})
                    check(f"delete rejects {raw!r}", False)
                except HTTPException as exc:
                    check(f"delete 400 on {raw!r}", exc.status_code == 400, exc.status_code)

            payload = json.dumps({
                "provider": " DX10-02 ",
                "model": " Gemma-4-26B ",
                "preset": {
                    "temperature": None,
                    "top_p": 0.95,
                    "repetition_penalty": None,
                    "thinking_budget": 300,
                    "extra_params": {"min_p": 0.05},
                    "source": "generation_config",
                    "note": "vendor config",
                },
            }).encode()
            post_res = await routes.llm_sampler_presets_save(
                make_request("POST", "/admin/settings/llm-sampler-presets", payload), user={})
            check("HTTP POST save returns preset with canonical model and null temp",
                  post_res["preset"]["model"] == "DX10-02::Gemma-4-26B"
                  and post_res["preset"]["temperature"] is None)
            get_res = routes.llm_sampler_presets_get(user={})
            check("HTTP GET contains lowercased key",
                  get_res["presets"]["dx10-02::gemma-4-26b"] == post_res["preset"])
            del_res = await routes.llm_sampler_presets_delete(
                make_request("POST", "/admin/settings/llm-sampler-presets/delete",
                             b'{"provider": "dx10-02", "model": "GEMMA-4-26B"}'),
                user={},
            )
            check("HTTP delete returns deleted=True", del_res == {"deleted": True}, del_res)
            del_again = await routes.llm_sampler_presets_delete(
                make_request("POST", "/admin/settings/llm-sampler-presets/delete",
                             b'{"provider": "dx10-02", "model": "GEMMA-4-26B"}'),
                user={},
            )
            check("HTTP delete again returns deleted=False", del_again == {"deleted": False}, del_again)

        asyncio.run(check_http())

    # 5. validate_rp_settings with temperature=None and default 0.8.
    judge = {"provider": "J", "model": "jm"}
    rp_none = rp_test.validate_rp_settings({"temperature": None, "judge": judge})
    check("validate_rp_settings accepts temperature=None", rp_none["temperature"] is None, rp_none)
    rp_default = rp_test.validate_rp_settings({"judge": judge})
    check("validate_rp_settings default temperature stays 0.8", rp_default["temperature"] == 0.8, rp_default)
    expect_value_error("validate_rp_settings rejects temperature > 2",
                       rp_test.validate_rp_settings, {"temperature": 2.5, "judge": judge})

    # 6 & 7. LLMClient and AnthropicLLMClient temperature=None vs numeric (kwargs + real SDK wire JSON).
    kw_none = llm_client.LLMClient("m", "k", "https://mock.test/v1", temperature=None)._build_kwargs()
    kw_05 = llm_client.LLMClient("m", "k", "https://mock.test/v1", temperature=0.5)._build_kwargs()
    kw_0 = llm_client.LLMClient("m", "k", "https://mock.test/v1", temperature=0.0)._build_kwargs()
    check("LLMClient(temperature=None)._build_kwargs() omits temperature", "temperature" not in kw_none, kw_none)
    check("LLMClient(temperature=0.5)._build_kwargs() has temperature=0.5", kw_05.get("temperature") == 0.5, kw_05)
    check("LLMClient(temperature=0.0)._build_kwargs() has temperature=0.0", kw_0.get("temperature") == 0.0, kw_0)

    anth_kw_none = llm_client.AnthropicLLMClient(
        "claude-test", "k", "https://mock.test/v1", temperature=None
    )._build_kwargs("sys", [{"role": "user", "content": "hi"}])
    anth_kw_05 = llm_client.AnthropicLLMClient(
        "claude-test", "k", "https://mock.test/v1", temperature=0.5
    )._build_kwargs("sys", [{"role": "user", "content": "hi"}])
    check("AnthropicLLMClient(temperature=None)._build_kwargs() omits temperature",
          "temperature" not in anth_kw_none and "temperature" not in anth_kw_none.get("extra_body", {}), anth_kw_none)
    check("AnthropicLLMClient(temperature=0.5)._build_kwargs() sends temperature=0.5",
          anth_kw_05.get("extra_body", {}).get("temperature") == 0.5, anth_kw_05)

    wire_bodies = []

    def oai_transport(request):
        body = json.loads(request.content)
        wire_bodies.append(body)
        if body.get("stream"):
            return httpx.Response(200, text='data: {"id":"t","choices":[{"index":0,"delta":{"content":"ok"},"finish_reason":null}]}\n\ndata: [DONE]\n\n',
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={"id": "t", "object": "chat.completion", "created": 1, "model": "m",
                                         "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]})

    def anth_transport(request):
        body = json.loads(request.content)
        wire_bodies.append(body)
        if body.get("stream"):
            payload = (
                'event: message_start\ndata: {"type":"message_start","message":{"id":"m1","type":"message","role":"assistant","content":[],"model":"m","stop_reason":null,"stop_sequence":null,"usage":{"input_tokens":1,"output_tokens":0}}}\n\n'
                'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n'
                'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"ok"}}\n\n'
                'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n'
                'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn","stop_sequence":null},"usage":{"output_tokens":1}}\n\n'
                'event: message_stop\ndata: {"type":"message_stop"}\n\n'
            )
            return httpx2.Response(200, text=payload, headers={"content-type": "text/event-stream"})
        return httpx2.Response(200, json={"id": "m1", "type": "message", "role": "assistant", "model": "m",
                                          "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
                                          "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})

    real_oai, real_aoai = openai.OpenAI, openai.AsyncOpenAI
    real_anth, real_aanth = anthropic.Anthropic, anthropic.AsyncAnthropic
    oai_wire = httpx.MockTransport(oai_transport)
    anth_wire = httpx2.MockTransport(anth_transport)

    async def drain_stream(client):
        async for _ in client.astream([{"role": "user", "content": "ping"}]):
            pass

    with patch.object(openai, "OpenAI", side_effect=lambda **kw: real_oai(**kw, http_client=httpx.Client(transport=oai_wire))), \
         patch.object(openai, "AsyncOpenAI", side_effect=lambda **kw: real_aoai(**kw, http_client=httpx.AsyncClient(transport=oai_wire))), \
         patch.object(anthropic, "Anthropic", side_effect=lambda **kw: real_anth(**kw, http_client=httpx2.Client(transport=anth_wire))), \
         patch.object(anthropic, "AsyncAnthropic", side_effect=lambda **kw: real_aanth(**kw, http_client=httpx2.AsyncClient(transport=anth_wire))):
        c_oai_none = llm_client.LLMClient("m", "k", "https://mock.test/v1", temperature=None)
        c_oai_none.invoke([{"role": "user", "content": "ping"}])
        check("OpenAI wire sync omits temperature", "temperature" not in wire_bodies[-1], wire_bodies[-1])
        asyncio.run(drain_stream(c_oai_none))
        check("OpenAI wire stream omits temperature", "temperature" not in wire_bodies[-1], wire_bodies[-1])

        c_anth_none = llm_client.AnthropicLLMClient(
            "claude", "k", "https://mock.test/v1", temperature=None, extra_params={"metadata": {"user_id": "demo"}})
        c_anth_none.invoke([{"role": "user", "content": "ping"}])
        check("Anthropic wire sync omits temperature",
              "temperature" not in wire_bodies[-1] and wire_bodies[-1]["metadata"] == {"user_id": "demo"},
              wire_bodies[-1])
        asyncio.run(drain_stream(c_anth_none))
        check("Anthropic wire stream omits temperature", "temperature" not in wire_bodies[-1], wire_bodies[-1])

        c_anth_05 = llm_client.AnthropicLLMClient("claude", "k", "https://mock.test/v1", temperature=0.5)
        c_anth_05.invoke([{"role": "user", "content": "ping"}])
        check("Anthropic wire sync sends temperature=0.5", wire_bodies[-1].get("temperature") == 0.5, wire_bodies[-1])

        # 8. create_llm(omit_temperature=True) + existing caller compatibility + iter_rp_results + logger + history_manager.
        oai_prov = Provider(name="P", type="openai", api_base="https://mock.test/v1", api_key="k", available=True)
        anth_prov = Provider(name="A", type="anthropic", api_base="https://mock.test/v1", api_key="k", available=True)
        oai_inst = llm_router.LLMInstance(provider_name="P", model="m", temperature=0.7, _provider=oai_prov)
        anth_inst = llm_router.LLMInstance(provider_name="A", model="m", temperature=0.7, _provider=anth_prov)

        check("create_llm(omit_temperature=True) OpenAI -> None",
              oai_inst.create_llm(omit_temperature=True).temperature is None)
        check("create_llm(omit_temperature=True) Anthropic -> None",
              anth_inst.create_llm(omit_temperature=True).temperature is None)
        check("create_llm() keeps default 0.7", oai_inst.create_llm().temperature == 0.7)
        check("create_llm(temperature=None) still falls back to instance 0.7",
              oai_inst.create_llm(temperature=None).temperature == 0.7)
        check("create_llm(omit_temperature=False) keeps 0.7",
              oai_inst.create_llm(omit_temperature=False).temperature == 0.7)

        check("_sampler_info omits temperature when None",
              "temperature" not in _sampler_info(oai_inst.create_llm(omit_temperature=True)))
        check("_sampler_info keeps temperature when numeric",
              _sampler_info(oai_inst.create_llm(temperature=0.4))["temperature"] == 0.4)

        repeated = [
            {"role": "assistant", "content": "Ich schaue ruhig aus dem alten Fenster hinaus."},
            {"role": "assistant", "content": "Ich schaue ruhig aus dem alten Fenster hinaus."},
        ]
        real_cfg_get = config.get
        with patch.object(config, "get", side_effect=lambda k, d=None: 0.1 if k == "chat.anti_rep_step" else real_cfg_get(k, d)):
            over_none = anti_repetition_overrides(repeated, None, agent_name="demo")
            over_num = anti_repetition_overrides(repeated, 0.7, agent_name="demo")
        check("anti_repetition_overrides(base_temperature=None) skips temperature bump",
              "temperature" not in over_none and over_none.get("frequency_penalty", 0) > 0, over_none)
        check("anti_repetition_overrides(base_temperature=0.7) bumps to 0.8",
              round(over_num["temperature"], 2) == 0.8, over_num)

        # Verify iter_rp_results passes omit_temperature=True when settings["temperature"] is None.
        seen_create_kwargs = []

        def fake_create_instance(task, model, use_routing=True, **_):
            if task == "rp_judge":
                j_inst = SimpleNamespace(available=True, provider_name="J", _provider=None)
                j_inst.create_llm = lambda **kw: SimpleNamespace(
                    invoke=lambda msgs: SimpleNamespace(
                        content=json.dumps({"answers": {"q1": {"answer": "no", "why": "ok"}}}),
                        usage={}, finish_reason="stop"))
                return j_inst
            real_inst = llm_router.LLMInstance(provider_name="P", model="m", temperature=0.7, _provider=oai_prov)
            orig_create = real_inst.create_llm

            def tracked_create(**kw):
                seen_create_kwargs.append(dict(kw))
                created = orig_create(**kw)
                created.invoke = lambda msgs: SimpleNamespace(
                    content="Hallo.\n\n**I feel ruhig**", usage={"completion_tokens": 5}, finish_reason="stop")
                return created

            real_inst.create_llm = tracked_create
            return real_inst

        mini_fixture = root / "mini_rp_cases.json"
        mini_fixture.write_text(json.dumps({
            "common_checks": [],
            "cliches": [],
            "anchors": [{
                "id": "a1", "character": "C", "player": "T", "facts": ["f"],
                "player_line": "hi", "reply": "ok", "answers": {"q1": "no"},
            }],
            "cases": [{
                "id": "c1", "label": "One", "focus": ["discipline"], "character": "C", "player": "T",
                "lang": "de", "length": "brief", "repeats": 1, "mood_marker": True, "cat_voice": False,
                "facts": ["f"], "incoming": "Hi.", "moment": "[SCENE]",
                "messages": [{"role": "system", "content": "S"}, {"role": "user", "content": "Hi.\n\n[SCENE]"}],
                "checks": [{"id": "q1", "dimension": "discipline", "expect": "no", "question": "Q?"}],
            }],
        }), encoding="utf-8")

        with patch.object(rp_test, "CASES_PATH", mini_fixture), \
             patch.object(caps, "_caps_path", return_value=caps_file), \
             patch.object(caps, "_outputs_path", return_value=out_file), \
             patch("app.core.llm_router.create_llm_instance", side_effect=fake_create_instance), \
             patch("app.core.model_suitability.model_slots", return_value=None), \
             patch("app.core.rp_test._skill_names", return_value=[]):
            events = list(rp_test.iter_rp_results("P::m", settings={"temperature": None, "judge": {"provider": "J", "model": "jm"}}))
        check("iter_rp_results finishes done with temperature=None",
              events[-1]["type"] == "done" and events[-1]["summary"]["settings"]["temperature"] is None, events[-1])
        check("iter_rp_results passed omit_temperature=True",
              len(seen_create_kwargs) == 1 and seen_create_kwargs[0].get("omit_temperature") is True,
              seen_create_kwargs)

print("ALL SAMPLER PRESET & OMIT_TEMPERATURE CHECKS PASSED")
