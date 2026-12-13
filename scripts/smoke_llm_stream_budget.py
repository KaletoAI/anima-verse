"""Usage: ./.venv/bin/python -m scripts.smoke_llm_stream_budget

Hand-derived expectations for streamed thinking-budget enforcement in
LLMClient.astream (model max_tokens=900, thinking_budget=40):

(a) No budget (thinking=False with budget=40, or thinking=True with budget=None):
    1 chat stream request, max_tokens=900 (no override), chunks ["Hel", "lo"]
    pass through as ["Hel", "lo"], 1 terminal chunk (finish_reason="stop",
    usage={prompt_tokens: 10, completion_tokens: 2}).

(b) Thought ends within budget:
    1 chat stream request with max_tokens=40 (and extra_body.max_tokens=40 when
    extra_params sets max_tokens). Parser reasoning deltas ["R1", "R2"] or raw
    in-content "<think>\\nR\\n</think>\\n\\n" are never yielded; answer deltas
    ["{\\"a\\"", ":1}"] yield "{\\"a\\":1}", 1 terminal chunk (finish="stop").

(c) Thought cut at budget (reasoning="R", finish="length", no content):
    2 chat stream requests. Call 0: max_tokens=40. Call 1: max_tokens=900,
    extra_body.continue_final_message=True, add_generation_prompt=False,
    messages[-1] = {role: "assistant", content: "<think>\\nR\\n</think>\\n\\n"}.
    Joined yielded text == "{\\"a\\":1}" (for direct deltas, echoed tags, and
    vLLM reasoning-field continuation). Usage summed by key:
    prompt 10+20=30, completion 40+5=45, cached 2+3=5, reasoning 40 (absent on
    call 1 -> stays 40).

(d) Answer begun before cut ('{"a"' then finish="length"):
    '{"a"' is yielded live while still on request 1 (before call 1 opens).
    Call 1 prefill is '<think>\\nR\\n</think>\\n\\n{"a"'.
    - Non-echo continuation [':1', '}'] -> joined text '{"a":1}'.
    - Echo continuation ['{"', 'a"', ':1', '}'] -> echoed '{"a"' skipped,
      ':1' and '}' streamed live -> joined text '{"a":1}'.
    - Tag+prefix echo ['<think>\\nR\\n</think>\\n\\n{"a"', ':1}'] -> '{"a":1}'.

(e) Thought in content without reasoning parser (["<th", "ink>\\n", "R"],
    finish="length"):
    0 content chunks yielded on call 0; call 1 prefill is
    "<think>\\nR\\n</think>\\n\\n"; continuation yields '{"a":1}'.

(f) Refused / failed continuations:
    - HTTP 400 naming continue_final_message on ChatML model "qwen4-35b-a3b":
      3 opens = chat (40) -> chat (refused) -> raw /v1/completions (stream=True,
      max_tokens=900, stop=["<|im_end|>", "<|im_start|>"], chat-only fields
      omitted, prompt="<|im_start|>user\\nping<|im_end|>\\n<|im_start|>assistant\\n"
      "<think>\\nR\\n</think>\\n\\n"). Raw text deltas ["do", "ne"] yield "done",
      _NO_CONTINUE stays empty, info logged once.
    - Same 400 on non-ChatML "budget-model" with nothing yielded yet:
      3 chat opens = capped (40) -> continuation (400) -> plain (max_tokens=900,
      enable_thinking=False). Yields "ok", enters cool-off (_NO_CONTINUE set,
      strikes=1); next call during cool-off is 1 plain stream. A subsequent
      working continuation clears _NO_CONTINUE_STRIKES.
    - Same failure (400 or empty continuation) AFTER partial '{"a"' was yielded:
      2 chat opens only (no 3rd plain request that would duplicate output),
      joined text stays '{"a"', terminal finish_reason="length", logs warning
      "budget-model @ http://fake/v1: capped streamed thought could not be
      continued after the answer had begun — answer ends here".
    - Nested marker in thought ("a</think>b", nothing yielded): continuation
      not sent, 2 chat opens (capped + plain), _NO_CONTINUE stays empty.
    - Isolated client: ignores _NO_CONTINUE, makes 2 chat opens on failure (no
      plain fallback), leaves _NO_CONTINUE untouched, terminal finish_reason=None.
    - 503 busy retry and 400 stream_options fallback work on continuation opens.

(g) Gemma ("Gemma-4-26B"):
    Parser reasoning "R" and raw content "<|channel>thought\\nR" both produce
    prefill "<|channel>thought\\nR<channel|>", and echoed
    "<|channel>thought\\nR<channel|>{\\"a\\":1}" yields '{"a":1}'.

(h) Chunk contract on every stream:
    Every non-terminal chunk has non-empty content and finish_reason=None,
    usage=None; the final chunk is the single contentless terminal chunk
    (content == "").
"""
import asyncio
import copy
import sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import llm_client as llm


REFUSAL_BODY = '{"error": {"message": "continue_final_message is not supported"}}'


class Rejected(Exception):
    def __init__(self, message="Error code: 400", *, status=400, body=None):
        super().__init__(message)
        self.status_code = status
        if body is not None:
            self.response = NS(text=body)


def chat_stream(deltas, *, finish="stop", usage=None):
    """Spec for one fake chat stream: [(content, reasoning), ...] + finish + usage."""
    items = []
    for idx, entry in enumerate(deltas):
        content, reasoning = entry if isinstance(entry, tuple) else (entry, None)
        is_last = idx == len(deltas) - 1
        items.append(NS(
            choices=[NS(
                delta=NS(content=content, reasoning_content=reasoning),
                finish_reason=finish if is_last else None,
            )],
            usage=None,
        ))
    if not items and finish is not None:
        items.append(NS(
            choices=[NS(delta=NS(content=None, reasoning_content=None), finish_reason=finish)],
            usage=None,
        ))
    if usage is not None:
        items.append(NS(choices=[], usage=usage))
    return items


def raw_stream(pieces, *, finish="stop", usage=None):
    """Spec for one fake /v1/completions stream: [text, ...] + finish + usage."""
    items = []
    for idx, text in enumerate(pieces):
        is_last = idx == len(pieces) - 1
        items.append(NS(
            choices=[NS(text=text, finish_reason=finish if is_last else None)],
            usage=None,
        ))
    if not items and finish is not None:
        items.append(NS(choices=[NS(text="", finish_reason=finish)], usage=None))
    if usage is not None:
        items.append(NS(choices=[], usage=usage))
    return items


def client_for(chat_queue, raw_queue=None, *, model="budget-model", **kw):
    client = llm.LLMClient(
        model, "k", "http://fake/v1",
        max_tokens=kw.pop("max_tokens", 900),
        thinking=kw.pop("thinking", True),
        thinking_budget=kw.pop("thinking_budget", 40),
        **kw,
    )
    calls = []
    raw_items = list(raw_queue or [])
    chat_items = list(chat_queue)

    def make(kind, queue):
        async def create(**kwargs):
            calls.append((kind, copy.deepcopy(kwargs)))
            nxt = queue.pop(0)
            if callable(nxt):
                nxt = nxt(kwargs)
            if isinstance(nxt, Exception):
                raise nxt

            async def gen():
                for chunk in nxt:
                    yield chunk

            return gen()

        return create

    client._async = NS(
        chat=NS(completions=NS(create=make("chat", chat_items))),
        completions=NS(create=make("raw", raw_items)),
    )
    return client, calls


def assert_chunk_contract(chunks, *, allow_none_terminal=False):
    """(h) Every text chunk has only content; exactly one contentless terminal chunk."""
    assert chunks, "expected at least one terminal chunk"
    for c in chunks[:-1]:
        assert isinstance(c.content, str) and len(c.content) > 0, f"empty non-terminal chunk: {c!r}"
        assert c.finish_reason is None and c.usage is None, f"markers on text chunk: {c!r}"
    term = chunks[-1]
    assert term.content == "", f"expected contentless terminal chunk, got: {term!r}"
    if not allow_none_terminal:
        assert term.finish_reason is not None or term.usage is not None, f"bare terminal chunk: {term!r}"
    return "".join(c.content for c in chunks[:-1]), term


async def collect(client, messages="ping", *, allow_none_terminal=False):
    chunks = [c async for c in client.astream(messages)]
    text, term = assert_chunk_contract(chunks, allow_none_terminal=allow_none_terminal)
    return text, term, chunks


def reset_globals():
    llm._NO_CONTINUE.clear()
    llm._NO_CONTINUE_STRIKES.clear()
    llm._NO_STREAM_USAGE.clear()
    llm._NO_CHAT_TEMPLATE_KWARGS.clear()
    llm._RAW_CONTINUATION_LOGGED.clear()


async def run_checks():
    reset_globals()

    # --- (a) No budget (thinking=False or thinking_budget=None) --------------
    for kw in (dict(thinking=False, thinking_budget=40), dict(thinking=True, thinking_budget=None)):
        u = dict(prompt_tokens=10, completion_tokens=2)
        client, calls = client_for([chat_stream(["Hel", "lo"], usage=u)], **kw)
        text, term, chunks = await collect(client)
        assert text == "Hello" and [c.content for c in chunks[:-1]] == ["Hel", "lo"]
        assert len(calls) == 1 and calls[0][0] == "chat"
        assert calls[0][1]["max_tokens"] == 900
        assert calls[0][1]["stream_options"] == {"include_usage": True}
        if not kw["thinking"]:
            assert calls[0][1]["extra_body"]["chat_template_kwargs"] == {"enable_thinking": False}
        else:
            assert "extra_body" not in calls[0][1]
        assert term.finish_reason == "stop"
        assert term.usage == {"prompt_tokens": 10, "completion_tokens": 2}

    # --- (b) Thought ends within budget (parser and raw content) -------------
    client, calls = client_for(
        [chat_stream([(None, "R1"), (None, "R2"), ('{"a"', None), (":1}", None)],
                     usage=dict(prompt_tokens=12, completion_tokens=15))],
        extra_params={"max_tokens": 500},
    )
    text, term, _ = await collect(client)
    assert text == '{"a":1}' and len(calls) == 1
    assert calls[0][1]["max_tokens"] == 40 and calls[0][1]["extra_body"]["max_tokens"] == 40
    assert term.finish_reason == "stop"

    client, calls = client_for([chat_stream(["<think>\nR1", " R2\n</think>\n\n", '{"a"', ":1}"])])
    text, term, _ = await collect(client)
    assert text == '{"a":1}' and len(calls) == 1 and term.finish_reason == "stop"

    # --- (c) Thought cut (reasoning parser, finish "length", no content) -----
    usage1 = dict(
        prompt_tokens=10, completion_tokens=40,
        prompt_tokens_details=dict(cached_tokens=2),
        completion_tokens_details=dict(reasoning_tokens=40),
    )
    usage2 = dict(
        prompt_tokens=20, completion_tokens=5,
        prompt_tokens_details=dict(cached_tokens=3),
    )
    for cont_deltas in (
        ['{"a"', ":1}"],
        ["\n\n", '{"a":1}'],
        ["<think>\nR\n</think>\n\n", '{"a":1}'],
        [(None, '\n\n{"a":1}')],
    ):
        client, calls = client_for([
            chat_stream([(None, "R")], finish="length", usage=usage1),
            chat_stream(cont_deltas, finish="stop", usage=usage2),
        ])
        text, term, _ = await collect(client)
        assert text == '{"a":1}', (cont_deltas, text)
        assert len(calls) == 2 and calls[0][1]["max_tokens"] == 40 and calls[1][1]["max_tokens"] == 900
        assert calls[1][1]["extra_body"]["continue_final_message"] is True
        assert calls[1][1]["extra_body"]["add_generation_prompt"] is False
        assert calls[1][1]["messages"][-1] == {"role": "assistant", "content": "<think>\nR\n</think>\n\n"}
        assert term.finish_reason == "stop"
        assert term.usage == dict(prompt_tokens=30, completion_tokens=45, cached_tokens=5, reasoning_tokens=40)

    # --- (d) Answer begun before cut ('{"a"' then length) + echo variants ----
    # First verify partial is yielded LIVE before the second request opens.
    client, calls = client_for([
        chat_stream([(None, "R"), ('{"a"', None)], finish="length"),
        chat_stream([":1", "}"]),
    ])
    aiter = client.astream("ping").__aiter__()
    first_chunk = await aiter.__anext__()
    assert first_chunk.content == '{"a"' and len(calls) == 1, "partial was not yielded live"
    rest = [first_chunk] + [c async for c in aiter]
    text, term = assert_chunk_contract(rest)
    assert text == '{"a":1}' and len(calls) == 2 and term.finish_reason == "stop"
    assert calls[1][1]["messages"][-1] == {"role": "assistant", "content": '<think>\nR\n</think>\n\n{"a"'}

    # Echo variants: direct prefix echo and full thought+prefix echo, split across chunks.
    for cont_deltas in (
        ['{"a":1}'],
        ['{"', 'a"', ":1", "}"],
        ["<th", "ink>\nR\n</th", 'ink>\n\n{"', 'a":1}'],
    ):
        client, calls = client_for([
            chat_stream([(None, "R"), ('{"a"', None)], finish="length"),
            chat_stream(cont_deltas),
        ])
        text, term, chunks = await collect(client)
        assert text == '{"a":1}', (cont_deltas, text)
        assert term.finish_reason == "stop"
        if cont_deltas == ['{"', 'a"', ":1", "}"]:
            # Only '{"a"' was buffered to decide; ':1' and '}' streamed as their own chunks.
            assert [c.content for c in chunks[:-1]] == ['{"a"', ":1", "}"], chunks

    # --- (e) Thought in content without parser ("<think>\nR" ... length) -----
    client, calls = client_for([
        chat_stream(["<th", "ink>\n", "  R  "], finish="length"),
        chat_stream(['{"a"', ":1}"]),
    ])
    text, term, _ = await collect(client)
    assert text == '{"a":1}' and term.finish_reason == "stop"
    assert calls[1][1]["messages"][-1] == {"role": "assistant", "content": "<think>\nR\n</think>\n\n"}

    # --- (f1) Continuation refused 400 on ChatML model -> raw completions ----
    reset_globals()
    client, calls = client_for(
        [
            chat_stream([(None, "R")], finish="length", usage=dict(prompt_tokens=10, completion_tokens=40)),
            Rejected(body=REFUSAL_BODY),
        ],
        [raw_stream(["do", "ne"], usage=dict(prompt_tokens=18, completion_tokens=2))],
        model="qwen4-35b-a3b",
    )
    with patch.object(llm.logger, "info") as info_log:
        text, term, _ = await collect(client)
        assert info_log.call_count == 1
    assert text == "done" and term.finish_reason == "stop"
    assert term.usage == dict(prompt_tokens=28, completion_tokens=42)
    assert [kind for kind, _ in calls] == ["chat", "chat", "raw"]
    raw_body = calls[2][1]
    assert raw_body["prompt"] == (
        "<|im_start|>user\nping<|im_end|>\n<|im_start|>assistant\n<think>\nR\n</think>\n\n"
    )
    assert raw_body["max_tokens"] == 900 and raw_body["stop"] == ["<|im_end|>", "<|im_start|>"]
    assert not any(
        k in raw_body.get("extra_body", {})
        for k in ("chat_template_kwargs", "continue_final_message", "add_generation_prompt")
    )
    assert not llm._NO_CONTINUE and not llm._NO_CONTINUE_STRIKES

    # --- (f2) Refused 400 on non-ChatML model, nothing yielded -> plain ------
    reset_globals()
    key = ("http://fake/v1", "budget-model")
    client, calls = client_for([
        chat_stream([(None, "R")], finish="length", usage=dict(prompt_tokens=5, completion_tokens=40)),
        Rejected(body=REFUSAL_BODY),
        chat_stream(["o", "k"], usage=dict(prompt_tokens=5, completion_tokens=2)),
        chat_stream(["next"]),
        chat_stream([(None, "R")], finish="length"),
        chat_stream(["recovered"]),
    ])
    with patch.object(llm.logger, "warning") as warn_log:
        text1, term1, _ = await collect(client)
        text2, term2, _ = await collect(client)
        assert warn_log.call_count == 1
    assert text1 == "ok" and term1.finish_reason == "stop"
    assert term1.usage == dict(prompt_tokens=10, completion_tokens=42)
    assert text2 == "next" and term2.finish_reason == "stop"
    assert len(calls) == 4 and key in llm._NO_CONTINUE and llm._NO_CONTINUE_STRIKES[key] == 1
    assert calls[2][1]["max_tokens"] == 900
    assert calls[2][1]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False
    assert calls[3][1]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False
    # Once cool-off expires, a successful continuation resets _NO_CONTINUE_STRIKES.
    llm._NO_CONTINUE.clear()
    text3, _, _ = await collect(client)
    assert text3 == "recovered" and len(calls) == 6 and key not in llm._NO_CONTINUE_STRIKES

    # --- (f3) Failure AFTER partial was already yielded -> no 3rd call -------
    for second in (Rejected(body=REFUSAL_BODY), chat_stream([], finish="stop")):
        reset_globals()
        client, calls = client_for([
            chat_stream([(None, "R"), ('{"a"', None)], finish="length",
                        usage=dict(prompt_tokens=8, completion_tokens=40)),
            second,
            chat_stream(["MUST_NOT_RUN"]),
        ])
        with patch.object(llm.logger, "warning") as warn_log:
            text, term, _ = await collect(client)
            warnings = [call.args[0] % call.args[1:] for call in warn_log.call_args_list]
        assert text == '{"a"' and len(calls) == 2
        assert term.finish_reason == "length"
        assert term.usage == dict(prompt_tokens=8, completion_tokens=40)
        assert key in llm._NO_CONTINUE
        assert any(
            w == ("budget-model @ http://fake/v1: capped streamed thought could not be "
                  "continued after the answer had begun — answer ends here")
            for w in warnings
        ), warnings

    # --- (f4) Nested marker in thought -> plain fallback, no cool-off --------
    reset_globals()
    client, calls = client_for([
        chat_stream([(None, "a</think>b")], finish="length"),
        chat_stream(["plain"]),
    ])
    text, term, _ = await collect(client)
    assert text == "plain" and len(calls) == 2 and term.finish_reason == "stop"
    assert calls[1][1]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False
    assert not llm._NO_CONTINUE and not llm._NO_CONTINUE_STRIKES

    # --- (f5) Isolated client: no plain fallback, terminal finish_reason None -
    reset_globals()
    from datetime import timedelta
    from app.core import timeutils
    poison = timeutils.utc_now() + timedelta(seconds=10 ** 6)
    llm._NO_CONTINUE[key] = poison
    client, calls = client_for([
        chat_stream([(None, "R")], finish="length", usage=dict(prompt_tokens=7, completion_tokens=40)),
        Rejected(body=REFUSAL_BODY),
        chat_stream([(None, "R")], finish="length"),
        chat_stream(["fine"]),
    ])
    client.isolate_server_state(set())
    with patch.object(llm.logger, "warning") as warn_log:
        text, term, _ = await collect(client, allow_none_terminal=True)
        assert warn_log.call_count == 1
        assert "isolated test client" in (warn_log.call_args.args[0] % warn_log.call_args.args[1:])
    assert text == "" and len(calls) == 2
    assert term.finish_reason is None and term.usage == dict(prompt_tokens=7, completion_tokens=40)
    assert llm._NO_CONTINUE == {key: poison} and not llm._NO_CONTINUE_STRIKES
    text2, term2, _ = await collect(client)
    assert text2 == "fine" and term2.finish_reason == "stop" and len(calls) == 4
    assert calls[2][1]["max_tokens"] == 40

    # --- (f6) Busy 503 + stream_options 400 retry on continuation open -------
    reset_globals()
    busy = RuntimeError("503 Service Unavailable")
    bad_opts = Rejected("Unrecognized request argument: stream_options", status=400)
    seen_cont_attempts = [0]

    def flaky_continuation(kwargs):
        seen_cont_attempts[0] += 1
        if "stream_options" in kwargs:
            return bad_opts
        if seen_cont_attempts[0] == 2:
            return busy
        return chat_stream(["ok"])

    client, calls = client_for([
        chat_stream([(None, "R")], finish="length"),
        flaky_continuation,
        flaky_continuation,
        flaky_continuation,
    ])
    with patch.object(llm.asyncio, "sleep") as fake_sleep:
        text, term, _ = await collect(client)
        assert fake_sleep.call_count == 1
    assert text == "ok" and term.finish_reason == "stop" and len(calls) == 4
    assert key in llm._NO_STREAM_USAGE

    # --- (g) Gemma prefill ("<|channel>thought\nR<channel|>") ----------------
    for raw_thought in (False, True):
        for echoed in (False, True):
            reset_globals()
            first_deltas = ["<|channel>thought\n", "R"] if raw_thought else [(None, "R")]
            second_deltas = (
                ["<|channel>thought\nR<channel|>", '{"a":1}'] if echoed else ['{"a"', ":1}"]
            )
            client, calls = client_for(
                [chat_stream(first_deltas, finish="length"), chat_stream(second_deltas)],
                model="Gemma-4-26B",
            )
            text, term, _ = await collect(client)
            assert text == '{"a":1}' and term.finish_reason == "stop"
            assert calls[1][1]["messages"][-1] == {
                "role": "assistant",
                "content": "<|channel>thought\nR<channel|>",
            }

    reset_globals()
    print("Streamed thinking budget: passthrough, under-budget, continuation, live partial/echo, "
          "raw thought, ChatML/plain/partial-cutoff fallbacks, isolated, retries, Gemma, terminal contract OK")


def main():
    asyncio.run(run_checks())


if __name__ == "__main__":
    main()
