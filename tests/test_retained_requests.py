"""A long request's answer survives the client that asked for it reloading."""
import asyncio
import importlib

import pytest

RID = 'abcdef0123456789abcdef'
# Resolved per test: other suites purge and re-import ``core.*``.
retained = None


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    global retained
    retained = importlib.import_module('core.retained_requests')
    monkeypatch.setattr(retained, '_entries', {})


def scope(rid=RID, method='POST', path='/transcribe'):
    headers = [] if rid is None else [(b'x-voicestudio-request-id', rid.encode())]
    return {'type': 'http', 'method': method, 'path': path, 'headers': headers}


async def receive():
    return {'type': 'http.request', 'body': b''}


def json_endpoint(body=b'{"text":"hello"}', status=200, delay=0.0):
    async def endpoint(_scope, _receive, send):
        if delay:
            await asyncio.sleep(delay)
        await send({'type': 'http.response.start', 'status': status,
                    'headers': [(b'content-type', b'application/json')]})
        await send({'type': 'http.response.body', 'body': body})
    return endpoint


def test_keeps_the_answer_when_the_client_has_gone():
    # The window reloaded mid-transcription: every send now fails.
    async def gone(_message):
        raise OSError('client disconnected')

    middleware = retained.RetainedRequestMiddleware(json_endpoint())
    asyncio.run(middleware(scope(), receive, gone))
    entry = retained.get(RID)
    assert entry['state'] == 'done'
    assert entry['status'] == 200
    assert entry['body'] == {'text': 'hello'}


def test_keeps_error_answers_for_the_client_to_explain():
    middleware = retained.RetainedRequestMiddleware(
        json_endpoint(b'{"detail":"model missing"}', status=409))

    async def send(_message):
        pass

    asyncio.run(middleware(scope(), receive, send))
    assert retained.get(RID)['status'] == 409
    assert retained.get(RID)['body'] == {'detail': 'model missing'}


@pytest.mark.parametrize('root', ['/studio', '/studio/'])
def test_keeps_the_answer_behind_a_reverse_proxy_prefix(root):
    async def send(_message):
        pass

    middleware = retained.RetainedRequestMiddleware(json_endpoint())
    prefixed = {**scope(path='/studio/transcribe'), 'root_path': root}
    asyncio.run(middleware(prefixed, receive, send))
    assert retained.get(RID)['body'] == {'text': 'hello'}


def test_only_opted_in_posts_with_a_valid_id_are_kept():
    sent = []

    async def send(message):
        sent.append(message['type'])

    middleware = retained.RetainedRequestMiddleware(json_endpoint())
    asyncio.run(middleware(scope(rid=None), receive, send))
    asyncio.run(middleware(scope(method='GET'), receive, send))
    asyncio.run(middleware(scope(rid='short'), receive, send))
    asyncio.run(middleware(scope(rid='x' * 20 + '/../'), receive, send))
    assert retained._entries == {}
    assert sent.count('http.response.start') == 4


def test_reports_running_until_the_handler_finishes_then_cancel_stops_it():
    cancelled = []

    async def slow(_scope, _receive, _send):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    sent = []

    async def send(message):
        sent.append(message)

    async def main():
        middleware = retained.RetainedRequestMiddleware(slow)
        request = asyncio.create_task(middleware(scope(), receive, send))
        await asyncio.sleep(0.01)
        assert retained.get(RID)['state'] == 'running'
        assert retained.running_count() == 1
        assert retained.forget(RID) is True
        await asyncio.wait_for(request, 1)

    asyncio.run(main())
    assert cancelled == [True]
    assert retained.get(RID) is None
    assert sent[0]['status'] == retained.CANCELLED_STATUS


def test_a_repeated_id_never_replaces_the_first_request():
    async def send(_message):
        pass

    asyncio.run(retained.RetainedRequestMiddleware(json_endpoint(b'{"n":1}'))(scope(), receive, send))
    asyncio.run(retained.RetainedRequestMiddleware(json_endpoint(b'{"n":2}'))(scope(), receive, send))
    assert retained.get(RID)['body'] == {'n': 1}


def test_large_or_binary_answers_finish_without_their_body(monkeypatch):
    monkeypatch.setattr(retained, 'MAX_BODY_BYTES', 8)

    async def send(_message):
        pass

    asyncio.run(retained.RetainedRequestMiddleware(
        json_endpoint(b'{"text":"far too long"}'))(scope(), receive, send))
    entry = retained.get(RID)
    assert entry['state'] == 'done' and entry['body_retained'] is False and entry['body'] is None


def test_an_unhandled_error_is_recorded_and_still_raised():
    async def broken(_scope, _receive, _send):
        raise RuntimeError('boom')

    async def send(_message):
        pass

    with pytest.raises(RuntimeError):
        asyncio.run(retained.RetainedRequestMiddleware(broken)(scope(), receive, send))
    assert retained.get(RID)['status'] == 500


def test_finished_entries_expire(monkeypatch):
    async def send(_message):
        pass

    asyncio.run(retained.RetainedRequestMiddleware(json_endpoint())(scope(), receive, send))
    later = retained._entries[RID].finished_at + retained.RETENTION_SECONDS + 1
    monkeypatch.setattr(retained.time, 'time', lambda: later)
    assert retained.get(RID) is None


def test_routes_read_and_forget_a_retained_request():
    from fastapi.testclient import TestClient
    import main

    client = TestClient(main.app, client=('127.0.0.1', 50000))
    assert client.get(f'/system/requests/{RID}').status_code == 404
    retained._entries[RID] = retained.RetainedRequest(id=RID, path='/transcribe', finished_at=1.0,
                                                       status=200, json_body=True, chunks=[b'{"a":1}'])
    retained._entries[RID].finished_at = retained.time.time()
    assert client.get(f'/system/requests/{RID}').json()['body'] == {'a': 1}
    assert client.delete(f'/system/requests/{RID}').json() == {
        'forgotten': True, 'work_may_continue': False,
    }
    assert client.get(f'/system/requests/{RID}').status_code == 404


def test_the_app_retains_an_opted_in_post():
    # Wiring: the middleware is installed on the real app, inside its gates.
    from fastapi.testclient import TestClient
    import main

    client = TestClient(main.app, client=('127.0.0.1', 50000))
    client.post('/transcribe', headers={'X-VoiceStudio-Request-Id': RID})
    assert client.get(f'/system/requests/{RID}').json()['status'] == 422


async def _ignore(_message):
    pass


def _run(endpoint, rid=RID, path='/transcribe'):
    asyncio.run(retained.RetainedRequestMiddleware(endpoint)(scope(rid=rid, path=path), receive, _ignore))


def test_only_transcriptions_are_retained():
    _run(json_endpoint(b'{"api_key":"secret"}'), path='/settings/api-keys')
    assert retained._entries == {}


@pytest.mark.parametrize('status', [401, 403])
def test_a_refused_request_leaves_nothing_behind(status):
    _run(json_endpoint(b'{"detail":"no"}', status=status))
    assert retained._entries == {}


def test_kept_bodies_are_bounded_in_total(monkeypatch):
    monkeypatch.setattr(retained, 'MAX_TOTAL_BYTES', 40)
    ids = [f'{n:032d}' for n in range(4)]
    for rid in ids:
        _run(json_endpoint(b'{"text":"0123456789"}'), rid=rid)
    assert list(retained._entries) == ids[-1:]


def test_running_requests_count_towards_the_entry_cap(monkeypatch):
    monkeypatch.setattr(retained, 'MAX_ENTRIES', 2)

    async def main():
        release = asyncio.Event()
        served = []

        async def slow(_scope, _receive, _send):
            served.append(1)
            await release.wait()

        middleware = retained.RetainedRequestMiddleware(slow)
        tasks = [asyncio.create_task(middleware(scope(rid=f'{n:032d}'), receive, _ignore))
                 for n in range(3)]
        await asyncio.sleep(0.02)
        # The third still runs; it is only not retained.
        assert (len(served), len(retained._entries)) == (3, 2)
        release.set()
        await asyncio.gather(*tasks)

    asyncio.run(main())


def test_an_idle_backend_drops_the_answer_on_time(monkeypatch):
    scheduled = []

    async def main():
        monkeypatch.setattr(asyncio.get_running_loop(), 'call_later',
                            lambda delay, callback, *args: scheduled.append((delay, callback)))
        await retained.RetainedRequestMiddleware(json_endpoint())(scope(), receive, _ignore)

    asyncio.run(main())
    assert RID in retained._entries
    (delay, callback), = scheduled
    later = retained._entries[RID].finished_at + delay
    monkeypatch.setattr(retained.time, 'time', lambda: later)
    callback()
    assert retained._entries == {}


def test_running_answers_share_the_total_byte_limit(monkeypatch):
    monkeypatch.setattr(retained, 'MAX_TOTAL_BYTES', 40)
    delivered = []

    async def main():
        release = asyncio.Event()

        async def waits_in_send(message):
            if message['type'] == 'http.response.body':
                delivered.append(message['body'])
                await release.wait()

        middleware = retained.RetainedRequestMiddleware(json_endpoint(b'{"text":"0123456789"}'))
        tasks = [asyncio.create_task(middleware(scope(rid=f'{n:032d}'), receive, waits_in_send))
                 for n in range(4)]
        while len(delivered) < 4:
            await asyncio.sleep(0.001)
        assert sum(len(c) for e in retained._entries.values() for c in e.chunks) <= 40
        release.set()
        await asyncio.gather(*tasks)

    asyncio.run(main())
    assert delivered == [b'{"text":"0123456789"}'] * 4


def test_cancel_of_a_running_request_does_not_claim_the_engine_stopped():
    from fastapi.testclient import TestClient
    import main

    retained._entries[RID] = retained.RetainedRequest(id=RID, path='/transcribe')
    client = TestClient(main.app, client=('127.0.0.1', 50000))
    assert client.delete(f'/system/requests/{RID}').json() == {
        'forgotten': True, 'work_may_continue': True,
    }


@pytest.mark.parametrize('prefix', ['', '/studio'])
def test_the_access_log_never_carries_the_id(caplog, prefix):
    import logging

    from core.logging_filter import install_access_log_filter

    log = logging.getLogger('test.retained.access')
    install_access_log_filter(log)
    with caplog.at_level(logging.INFO, logger=log.name):
        log.info('%s - "%s %s HTTP/%s" %d', '127.0.0.1:1', 'GET', f'{prefix}/system/requests/{RID}', '1.1', 200)
    assert RID not in caplog.text and f'{prefix}/system/requests/[id]' in caplog.text


@pytest.mark.parametrize('route', ['get', 'delete'])
def test_a_remote_client_without_a_credential_is_refused(route, monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.delenv('OMNIVOICE_SERVER_MODE', raising=False)
    retained._entries[RID] = retained.RetainedRequest(id=RID, path='/transcribe')
    client = TestClient(main.app, client=('203.0.113.9', 50000), base_url='http://127.0.0.1:3900')
    assert getattr(client, route)(f'/system/requests/{RID}').status_code == 403
    assert RID in retained._entries


def test_delete_cancels_the_inference_scope_of_the_guarded_decode():
    # End to end: forget() -> task cancel -> run_transcribe_guarded -> the
    # worker thread's cancellation scope, which the decode loops check.
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from services.asr_backend import run_transcribe_guarded
    from services.inference_cancellation import current_cancellation

    started, stopped = threading.Event(), threading.Event()

    def decode():
        scope_ = current_cancellation()
        started.set()
        if scope_.cancelled.wait(5):
            stopped.set()

    async def main():
        with ThreadPoolExecutor(1) as pool:
            async def endpoint(_scope, _receive, _send):
                await run_transcribe_guarded(pool, decode, timeout=30)

            request = asyncio.create_task(
                retained.RetainedRequestMiddleware(endpoint)(scope(), receive, _ignore))
            await asyncio.to_thread(started.wait, 5)
            assert retained.forget(RID)
            await asyncio.wait_for(request, 5)

    asyncio.run(main())
    assert stopped.is_set()


def test_a_caller_who_cannot_read_the_answer_back_is_not_retained():
    """A credential-free Docker client keeps only its live answer."""
    sent = []

    async def send(message):
        sent.append(message)

    middleware = retained.RetainedRequestMiddleware(json_endpoint(), can_collect=lambda _scope: False)
    asyncio.run(middleware(scope(), receive, send))
    assert sent[0]['status'] == 200
    assert retained.get(RID) is None


def test_the_app_retains_only_for_callers_with_the_read_tier(monkeypatch):
    """The real app asks the same tier GET /system/requests/{id} requires."""
    import main
    from api import dependencies

    (wired,) = [m for m in main.app.user_middleware if m.cls.__name__ == 'RetainedRequestMiddleware']
    assert wired.kwargs['can_collect'].__name__ == 'holds_consumer_credential'
    caller = {**scope(), 'client': ('127.0.0.1', 50000)}
    assert dependencies.holds_consumer_credential(caller) is True
    monkeypatch.setenv('OMNIVOICE_SERVER_MODE', '1')
    monkeypatch.delenv('OMNIVOICE_API_KEY', raising=False)
    remote = {**scope(), 'app': main.app, 'query_string': b'', 'client': ('172.17.0.1', 50000)}
    assert dependencies.holds_consumer_credential(remote) is False
