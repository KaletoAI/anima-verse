"""Usage: ./.venv/bin/python scripts/smoke_llm_raw_continuation.py

A server that refuses continue_final_message (2026-12-08: vLLM's Qwen4 day-0
image, Rust and Python frontend, no --chat-template) still continues a capped
thought: the client renders the ChatML prompt itself and sends it to
/v1/completions.

By hand from shared/test-vectors/chat_templates/sensenova_loop_9b.jinja
(Qwen3 layout, rendered like transformers): system S, user ping and an
assistant prefill '<think>\nR\n</think>\n\n' + answer render as
  '<|im_start|>system\nS<|im_end|>\n<|im_start|>user\nping<|im_end|>\n'
  '<|im_start|>assistant\n<think>\nR\n</think>\n\n' + answer + '<|im_end|>\n'
so the raw prompt is that text WITHOUT the closing '<|im_end|>\n'. An earlier
assistant turn '<think>\nold\n</think>\n\nprev' renders as 'prev' only.

Client 'qwen4-35b-a3b' (budget 40, max_tokens 900): cut thought 'R' (call 1),
refused continuation 400 naming continue_final_message (call 2), raw completion
'done' (call 3): content 'done', reasoning 'R', budget_hit, not unenforceable,
not continuation_failed, nothing remembered (_NO_CONTINUE empty), 3 calls. The
raw call carries prompt = expected, max_tokens 900, stop ['<|im_end|>',
'<|im_start|>'], and none of chat_template_kwargs / continue_final_message /
add_generation_prompt. A begun answer 'x' + completion 'done' = 'xdone'.
Same for the isolated test client. A refused raw completion (400) -> isolated:
continuation_failed, reason names both refusals. A non-ChatML model name
('budget-model') or a message with tool_calls: no raw call (2 calls, failed).

An image turn (content parts with image_url) cannot become a raw prompt. The
isolated client asks it again WITH thinking and only Max tokens: calls chat,
chat (refused), chat (max_tokens 900, no continue_final_message); content
'seen', unbudgeted, budget_unenforceable, not continuation_failed, not
budget_overrun even at finish 'length'. The play client keeps its old path
(thinking off, cool-off), never unbudgeted.
"""
import copy
import sys
from pathlib import Path
from types import SimpleNamespace as NS
from jinja2.sandbox import ImmutableSandboxedEnvironment
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core import llm_client as llm

TEMPLATE = (ROOT / 'shared/test-vectors/chat_templates/sensenova_loop_9b.jinja').read_text()
REFUSAL = '{"error": {"message": "continue_final_message is not supported"}}'


def raise_exception(message):
    raise ValueError(message)


def render(messages):
    env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True)
    env.globals['raise_exception'] = raise_exception
    return env.from_string(TEMPLATE).render(messages=messages, add_generation_prompt=False)


class Rejected(Exception):
    status_code = 400

    def __init__(self, body):
        super().__init__('Error code: 400')
        self.response = NS(text=body)


def chat(content='', reasoning=None, finish='stop'):
    return NS(usage=None, choices=[NS(finish_reason=finish,
              message=NS(content=content, reasoning_content=reasoning))])


def raw(text, finish='stop'):
    return NS(usage=None, choices=[NS(finish_reason=finish, text=text)])


def client_for(model, chat_responses, raw_responses):
    client = llm.LLMClient(model, 'k', 'http://fake/v1', max_tokens=900,
                           thinking=True, thinking_budget=40)
    calls = []

    def make(kind, queue):
        def create(**kwargs):
            calls.append((kind, copy.deepcopy(kwargs)))
            value = queue.pop(0)
            if isinstance(value, Exception):
                raise value
            return value
        return create
    client._sync = NS(chat=NS(completions=NS(create=make('chat', chat_responses))),
                      completions=NS(create=make('raw', raw_responses)))
    return client, calls


def main():
    head = '<|im_start|>system\nS<|im_end|>\n<|im_start|>user\nping<|im_end|>\n<|im_start|>assistant\n'
    base = '<think>\nR\n</think>\n\n'
    msgs = [dict(role='system', content='S'), dict(role='user', content='ping')]
    # The renderer against the template, by hand and by rendering.
    for answer in ('', 'x'):
        prompt = llm.chatml_prompt(msgs, base + answer)
        assert prompt == head + base + answer, prompt
        assert render(msgs + [dict(role='assistant', content=base + answer)]) == prompt + '<|im_end|>\n'
    history = [dict(role='system', content=' S '), dict(role='user', content='hi'),
               dict(role='assistant', content='<think>\nold\n</think>\n\nprev'),
               dict(role='user', content='ping')]
    prompt = llm.chatml_prompt(history, base)
    assert '<|im_start|>assistant\nprev<|im_end|>\n' in prompt and 'old' not in prompt
    assert render(history + [dict(role='assistant', content=base)]) == prompt + '<|im_end|>\n'
    assert llm.chatml_prompt([dict(role='user', content=[dict(type='text', text='a')])], base) is None
    assert llm.chatml_prompt([dict(role='user', content='a'), dict(role='tool', content='b')], base) is None

    for isolated in (False, True):
        for partial, text, expected in (('', 'done', 'done'), ('x', 'done', 'xdone')):
            llm._NO_CONTINUE.clear()
            llm._NO_CONTINUE_STRIKES.clear()
            client, calls = client_for('qwen4-35b-a3b', [chat(partial, 'R', 'length'), Rejected(REFUSAL)],
                                       [raw(text)])
            if isolated:
                client.isolate_server_state(set())
            result = client.invoke(msgs)
            assert [kind for kind, _ in calls] == ['chat', 'chat', 'raw'], calls
            body = calls[2][1]
            assert body['prompt'] == head + base + partial, body['prompt']
            assert body['max_tokens'] == 900 and body['stop'] == ['<|im_end|>', '<|im_start|>']
            extra = body.get('extra_body', {})
            assert not any(k in extra for k in ('chat_template_kwargs', 'continue_final_message',
                                                'add_generation_prompt')), extra
            assert result.content == expected and result.reasoning == 'R' and result.budget_hit
            assert not result.budget_unenforceable and not result.continuation_failed
            assert not llm._NO_CONTINUE and not llm._NO_CONTINUE_STRIKES

    client, calls = client_for('qwen4-35b-a3b', [chat('', 'R', 'length'), Rejected(REFUSAL)],
                               [Rejected('{"error": "bad prompt"}')])
    client.isolate_server_state(set())
    failed = client.invoke(msgs)
    assert failed.continuation_failed and len(calls) == 3
    assert 'continue_final_message' in failed.continuation_reason
    assert 'raw prompt: HTTP 400' in failed.continuation_reason, failed.continuation_reason

    tool_msgs = msgs + [dict(role='assistant', content='', tool_calls=[{}]), dict(role='user', content='go')]
    for model, messages in (('budget-model', msgs), ('qwen4-35b-a3b', tool_msgs)):
        client, calls = client_for(model, [chat('', 'R', 'length'), Rejected(REFUSAL)], [raw('never')])
        client.isolate_server_state(set())
        failed = client.invoke(messages)
        assert failed.continuation_failed and [k for k, _ in calls] == ['chat', 'chat'], calls
    image = [dict(role='user', content=[dict(type='text', text='what?'),
                                        dict(type='image_url', image_url=dict(url='data:image/png;base64,AA'))])]
    for finish in ('stop', 'length'):
        client, calls = client_for('qwen4-35b-a3b', [chat('', 'R', 'length'), Rejected(REFUSAL),
                                                     chat('seen', 'R2', finish)], [raw('never')])
        client.isolate_server_state(set())
        result = client.invoke(image)
        assert [k for k, _ in calls] == ['chat', 'chat', 'chat'], calls
        assert calls[2][1]['max_tokens'] == 900 and 'continue_final_message' not in calls[2][1].get('extra_body', {})
        assert result.content == 'seen' and result.unbudgeted and result.budget_unenforceable
        assert not result.continuation_failed and not result.budget_overrun
    llm._NO_CONTINUE.clear()
    client, calls = client_for('qwen4-35b-a3b', [chat('', 'R', 'length'), Rejected(REFUSAL), chat('plain')], [])
    result = client.invoke(image)
    assert result.content == 'plain' and not result.unbudgeted and result.budget_unenforceable
    assert calls[2][1]['extra_body']['chat_template_kwargs']['enable_thinking'] is False
    llm._NO_CONTINUE.clear()
    llm._NO_CONTINUE_STRIKES.clear()
    print('Refused continuation continues through a ChatML raw prompt on /v1/completions OK')


if __name__ == '__main__':
    main()
