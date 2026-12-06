#!/usr/bin/env python3
"""Usage: ./.venv/bin/python scripts/smoke_suitability_queue_pause.py

Hand-derived expectations:
- Provider names are stripped; empty or whitespace-only names raise ValueError.
  pause_provider('A') returns True first, False when already paused;
  resume_provider('A') returns True when lifting a pause, False otherwise.
- With A paused, enqueueing A::one and A::two leaves both 'queued' at positions
  1 and 2 with no active worker for A and 0 A runs started; B::one runs and
  finishes 'done' (started == ['B::one']). An 'rp_judge' job for B::rp with
  judge J::jm waits in J's queue when J is paused (provider == 'J', 'queued').
- After resume_provider('A') starts A::one, calling pause_provider('A') while
  A::one is blocked in flight does not cancel A::one: releasing A::one finishes
  it 'done', leaves A::two 'queued' at position 1, and exits A's worker.
- Enqueueing A::three while A is paused places it at position 2; resume_provider
  ('A') runs A::two before A::three, giving A execution order
  ['A::one', 'A::two', 'A::three'].
- Persistence: disk JSON carries "paused": ["A"]. After _reset_for_tests(),
  paused_providers() is still ['A'] and unfinished A::wait + B::run load as 2
  'interrupted' jobs. resume_interrupted() returns 2, runs B::run to 'done',
  and keeps A::wait 'queued' with no worker for A until resume_provider('A').
  A file without 'paused' loads paused == [] with 0 warnings; "paused": [5, ""]
  loads paused == [] and logs 2 warnings.
- HTTP: pause, unpause and jobs declare require_admin, deny anonymous/player
  with 401/403 and allow admin with 200. Invalid bodies (malformed JSON, non-
  dict, missing key, extra key, empty/whitespace/non-string provider) fail with
  400. Valid pause/unpause return {'provider': name, 'paused': True/False}
  (post-state), and jobs includes 'paused'. All storage is temporary.
"""
import asyncio
import inspect
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import paths


def wait_for(predicate):
    deadline = time.monotonic() + 5
    while not predicate():
        assert time.monotonic() < deadline, 'Timed out'
        time.sleep(.005)


with tempfile.TemporaryDirectory() as directory:
    paths.init(directory)
    paths.init_instance(Path(directory) / 'instance')
    from app.core import model_suitability as suit
    from app.core import rp_test

    target = paths.get_instance_dir() / 'suitability_queue.json'
    default_gate = threading.Event()
    default_gate.set()
    gates = {}
    started = []

    def runner(model, **kwargs):
        started.append(model)
        assert gates.get(model, default_gate).wait(5)
        yield {'type': 'done', 'summary': {}}

    def clear_all_jobs():
        for job in suit.list_jobs():
            if job['status'] in ('queued', 'running', 'interrupted'):
                suit.cancel_test(job['job_id'])
        wait_for(lambda: not suit._ACTIVE_PROVIDERS)
        for job in suit.list_jobs():
            if job['status'] in ('done', 'error', 'cancelled'):
                suit.dismiss_job(job['job_id'])

    for bad_name in ('', '   ', None, 5):
        for fn in (suit.pause_provider, suit.resume_provider):
            try:
                fn(bad_name)
                raise AssertionError(f'Accepted invalid provider {bad_name!r}')
            except ValueError:
                pass

    assert suit.paused_providers() == []
    assert suit.pause_provider('  A  ') is True
    assert suit.pause_provider('A') is False
    assert suit.paused_providers() == ['A']
    assert json.loads(target.read_text())['paused'] == ['A']
    assert suit.resume_provider('  A  ') is True
    assert suit.resume_provider('A') is False
    assert suit.paused_providers() == []

    with patch.object(suit, 'iter_suitability_results', runner), patch.object(rp_test, 'iter_rp_judge', runner):
        # 1. Paused A queues jobs without starting a worker; B runs normally.
        assert suit.pause_provider('A') is True
        a1 = suit.enqueue_test('A::one', settings={})
        a2 = suit.enqueue_test('A::two', settings={})
        assert a1['status'] == 'queued' and a1['position'] == 1
        assert a2['status'] == 'queued' and a2['position'] == 2
        assert 'A' not in suit._ACTIVE_PROVIDERS and started == []

        b1 = suit.enqueue_test('B::one', settings={})
        wait_for(lambda: suit.get_job(b1['job_id'])['status'] == 'done')
        assert started == ['B::one']
        assert 'A' not in suit._ACTIVE_PROVIDERS
        assert [suit.get_job(j['job_id'])['status'] for j in (a1, a2)] == ['queued', 'queued']

        # Re-judge follows the judge provider's pause.
        assert suit.pause_provider('J') is True
        rj = suit.enqueue_test('B::rp', settings={'judge': {'provider': 'J', 'model': 'jm'}}, kind='rp_judge')
        assert rj['provider'] == 'J' and rj['status'] == 'queued'
        assert 'J' not in suit._ACTIVE_PROVIDERS and 'B::rp' not in started
        assert suit.resume_provider('J') is True
        wait_for(lambda: suit.get_job(rj['job_id'])['status'] == 'done')
        assert 'B::rp' in started
        assert suit.dismiss_job(rj['job_id'])

        # 2. Resume starts A::one; pausing while A::one runs finishes A::one and holds A::two.
        gates['A::one'] = threading.Event()
        gates['A::two'] = threading.Event()
        assert suit.resume_provider('A') is True
        wait_for(lambda: 'A::one' in started)
        assert suit.get_job(a1['job_id'])['status'] == 'running'
        assert suit.get_job(a2['job_id'])['status'] == 'queued' and suit.get_job(a2['job_id'])['position'] == 1

        assert suit.pause_provider('A') is True
        assert suit.get_job(a1['job_id'])['status'] == 'running'
        gates['A::one'].set()
        wait_for(lambda: 'A' not in suit._ACTIVE_PROVIDERS)
        assert suit.get_job(a1['job_id'])['status'] == 'done'
        assert suit.get_job(a2['job_id'])['status'] == 'queued' and suit.get_job(a2['job_id'])['position'] == 1
        assert 'A::two' not in started

        # 3. FIFO order when resuming multiple queued jobs on A.
        a3 = suit.enqueue_test('A::three', settings={})
        assert a3['status'] == 'queued' and a3['position'] == 2
        gates['A::three'] = threading.Event()
        gates['A::three'].set()
        assert suit.resume_provider('A') is True
        wait_for(lambda: 'A::two' in started)
        assert 'A::three' not in started
        gates['A::two'].set()
        wait_for(lambda: not suit._ACTIVE_PROVIDERS)
        assert [m for m in started if m.startswith('A::')] == ['A::one', 'A::two', 'A::three']
        assert [suit.get_job(j['job_id'])['status'] for j in (a1, a2, a3)] == ['done', 'done', 'done']
        clear_all_jobs()

        # 4. Persistence across restart and resume_interrupted() interaction.
        started.clear()
        gates.clear()
        gates['B::run'] = threading.Event()
        assert suit.pause_provider('A') is True
        a_wait = suit.enqueue_test('A::wait', settings={})
        b_run = suit.enqueue_test('B::run', settings={})
        wait_for(lambda: 'B::run' in started)
        snapshot_on_disk = target.read_text()
        assert json.loads(snapshot_on_disk)['paused'] == ['A']
        gates['B::run'].set()
        wait_for(lambda: not suit._ACTIVE_PROVIDERS)

        target.write_text(snapshot_on_disk)
        suit._reset_for_tests()
        with patch.object(suit.threading, 'Thread') as thread:
            assert suit.paused_providers() == ['A']
            restored = suit.list_jobs()
            thread.assert_not_called()
        assert len(restored) == 2 and all(j['status'] == 'interrupted' for j in restored)

        started.clear()
        assert suit.resume_interrupted() == 2
        wait_for(lambda: not suit._ACTIVE_PROVIDERS)
        assert started == ['B::run']
        assert suit.get_job(b_run['job_id'])['status'] == 'done'
        assert suit.get_job(a_wait['job_id'])['status'] == 'queued'
        assert 'A' not in suit._ACTIVE_PROVIDERS

        assert suit.resume_provider('A') is True
        wait_for(lambda: not suit._ACTIVE_PROVIDERS)
        assert started == ['B::run', 'A::wait']
        assert suit.get_job(a_wait['job_id'])['status'] == 'done'
        clear_all_jobs()

        # Legacy file without 'paused' loads cleanly with zero warnings.
        target.write_text(json.dumps({'jobs': []}))
        suit._reset_for_tests()
        with patch.object(suit.logger, 'warning') as warning:
            assert suit.paused_providers() == []
            assert not warning.called

        # Invalid entries in 'paused' are skipped with a warning per bad entry.
        target.write_text(json.dumps({'jobs': [], 'paused': [5, '']}))
        suit._reset_for_tests()
        with patch.object(suit.logger, 'warning') as warning:
            assert suit.paused_providers() == []
            assert warning.call_count == 2

    # 5. HTTP auth gate, require_admin dependency, body validation, and jobs payload.
    from fastapi import HTTPException, Request
    from fastapi.responses import JSONResponse
    from app.core import auth_dependency as auth
    from app.core.auth_dependency import require_admin
    from app.routes import admin_settings as routes

    for endpoint in (routes.llm_suitability_pause, routes.llm_suitability_unpause,
                     routes.llm_suitability_test_jobs):
        assert inspect.signature(endpoint).parameters['user'].default.dependency is require_admin

    def make_request(method: str, path: str, body: bytes = b'') -> Request:
        delivered = False

        async def receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {'type': 'http.request', 'body': body, 'more_body': False}
            return {'type': 'http.request', 'body': b'', 'more_body': False}

        return Request({'type': 'http', 'method': method, 'scheme': 'http',
                        'path': path, 'headers': [(b'content-type', b'application/json')],
                        'query_string': b'', 'server': ('test', 80)}, receive)

    async def check_http():
        async def reached(request):
            return JSONResponse({'reached': True})

        for method, action in (('POST', 'pause'), ('POST', 'unpause'), ('GET', 'jobs')):
            path = '/admin/settings/llm-suitability-test/' + action
            for user, expected in ((None, 401), ({'role': 'user'}, 403), ({'role': 'admin'}, 200)):
                request = make_request(method, path)
                token = auth.current_user_ctx.set(user)
                try:
                    response = await auth.auth_gate_middleware(request, reached)
                    assert response.status_code == expected
                finally:
                    auth.current_user_ctx.reset(token)
                with patch.object(auth, '_get_session_user', return_value=user):
                    try:
                        require_admin(request)
                    except HTTPException as exc:
                        assert exc.status_code == expected
                    else:
                        assert expected == 200

        for raw in (
            b'',
            b'{broken',
            b'[]',
            b'{}',
            b'{"provider": ""}',
            b'{"provider": "   "}',
            b'{"provider": 5}',
            b'{"provider": true}',
            b'{"provider": null}',
            b'{"provider": "A", "extra": 1}',
        ):
            for handler in (routes.llm_suitability_pause, routes.llm_suitability_unpause):
                try:
                    await handler(make_request('POST', '/admin/settings/llm-suitability-test/pause', raw), user={})
                    raise AssertionError(f'Accepted invalid body {raw!r}')
                except HTTPException as exc:
                    assert exc.status_code == 400

        res = await routes.llm_suitability_pause(
            make_request('POST', '/admin/settings/llm-suitability-test/pause', b'{"provider": " DX10-01 "}'),
            user={},
        )
        assert res == {'provider': 'DX10-01', 'paused': True}
        res_again = await routes.llm_suitability_pause(
            make_request('POST', '/admin/settings/llm-suitability-test/pause', b'{"provider": "DX10-01"}'),
            user={},
        )
        assert res_again == {'provider': 'DX10-01', 'paused': True}
        assert routes.llm_suitability_test_jobs(user={}) == {'jobs': [], 'paused': ['DX10-01']}

        res_unpause = await routes.llm_suitability_unpause(
            make_request('POST', '/admin/settings/llm-suitability-test/unpause', b'{"provider": " DX10-01 "}'),
            user={},
        )
        assert res_unpause == {'provider': 'DX10-01', 'paused': False}
        res_unpause_again = await routes.llm_suitability_unpause(
            make_request('POST', '/admin/settings/llm-suitability-test/unpause', b'{"provider": "DX10-01"}'),
            user={},
        )
        assert res_unpause_again == {'provider': 'DX10-01', 'paused': False}
        assert routes.llm_suitability_test_jobs(user={}) == {'jobs': [], 'paused': []}

    asyncio.run(check_http())

print('PASS: suitability queue per-provider pause, drain, FIFO resume, persistence and HTTP routes')
