"""A long request's answer survives the client that asked for it reloading."""
import asyncio
import time

import pytest
from core import retained_requests as retained

RID = 'abcdef0123456789abcdef'


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(retained, '_entries', {})


def scope(rid=RID, method='POST', path='/transcribe'):
    headers = [] if rid is None else [(b'x-voicestudio-request-id', rid.encode())]
    return {'type': 'http', 'method': method, 'path': path, 'headers': headers}


async def receive():
    return {'type': 'http.request', 'body': b''}


async def noop_send(_message):
    pass


def json_endpoint(body=b'{"text":"hello"}', status=200):
    async def endpoint(_scope, _receive, send):
        await send({'type': 'http.response.start', 'status': status,
                    'headers': [(b'content-type', b'application/json')]})
        await send({'type': 'http.response.body', 'body': body})
    return endpoint


def waiting_endpoint(started, release=None):
    """Signals `started`, then answers once `release` is set (never, if None)."""
    async def endpoint(_scope, _receive, send):
        started.set()
        await (release or asyncio.Event()).wait()
        await send({'type': 'http.response.start', 'status': 200,
                    'headers': [(b'content-type', b'application/json')]})
        await send({'type': 'http.response.body', 'body': b'{"text":"late"}'})
    return endpoint


def finished_entry(rid, age=5.0):
    return retained.RetainedRequest(id=rid, path='/transcribe', finished_at=time.time() - age,
                                    status=200, json_body=True, chunks=[b'{}'])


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
    started = None

    async def slow(_scope, _receive, _send):
        started.set()
        try:
            await asyncio.Event().wait()  # never set: only Cancel ends it
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    sent = []

    async def send(message):
        sent.append(message)

    async def main():
        nonlocal started
        started = asyncio.Event()
        middleware = retained.RetainedRequestMiddleware(slow)
        request = asyncio.create_task(middleware(scope(), receive, send))
        await started.wait()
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
    assert client.delete(f'/system/requests/{RID}').json() == {'forgotten': True}
    assert client.get(f'/system/requests/{RID}').status_code == 404


def test_the_app_retains_an_opted_in_post():
    # Wiring: the middleware is installed on the real app, inside its gates.
    from fastapi.testclient import TestClient
    import main

    client = TestClient(main.app, client=('127.0.0.1', 50000))
    # No file: the route's own validation answers, and that answer is kept.
    client.post('/transcribe', headers={'X-VoiceStudio-Request-Id': RID})
    assert client.get(f'/system/requests/{RID}').json()['status'] == 422


def test_past_the_cap_running_work_stays_cancellable_and_old_answers_go(monkeypatch):
    monkeypatch.setattr(retained, 'MAX_ENTRIES', 1)
    retained._entries['r' * 20] = finished_entry('r' * 20, age=5)
    retained._entries['s' * 20] = finished_entry('s' * 20, age=1)

    async def scenario():
        started = asyncio.Event()
        task = asyncio.ensure_future(
            retained.RetainedRequestMiddleware(waiting_endpoint(started))(scope(), receive, noop_send))
        await started.wait()
        assert retained.get(RID)['state'] == 'running'  # registered past the cap
        assert retained.forget(RID) is True
        await task

    asyncio.run(scenario())
    assert retained.get('r' * 20) is None  # the oldest finished answer went
    assert retained.get('s' * 20)['state'] == 'done'


def test_other_routes_are_never_retained_or_cancellable():
    """A request id must not let a caller stop another route's work (an admin import)."""
    asyncio.run(retained.RetainedRequestMiddleware(json_endpoint())(scope(path='/projects/import'), receive, noop_send))
    assert retained.get(RID) is None
    assert retained.forget(RID) is False


def test_running_requests_never_push_out_an_answer_still_to_be_read(monkeypatch):
    """Review #4900: 64 running jobs must not evict the one finished answer."""
    monkeypatch.setattr(retained, 'MAX_ENTRIES', 1)
    for n in range(3):
        retained._entries[f'{n}' * 20] = retained.RetainedRequest(id=f'{n}' * 20, path='/transcribe')
    asyncio.run(retained.RetainedRequestMiddleware(json_endpoint())(scope(), receive, noop_send))
    assert retained.get(RID)['state'] == 'done'
    assert retained.running_count() == 3


def test_finishing_trims_old_answers_without_another_request(monkeypatch):
    """Review #4900: answers past the cap go when a request finishes, not on the next lookup."""
    monkeypatch.setattr(retained, 'MAX_ENTRIES', 2)
    retained._entries['o' * 20] = finished_entry('o' * 20, age=10)

    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()
        task = asyncio.ensure_future(
            retained.RetainedRequestMiddleware(waiting_endpoint(started, release))(scope(), receive, noop_send))
        await started.wait()
        # Registered while the old answer is still within the cap.
        retained._entries['p' * 20] = finished_entry('p' * 20, age=1)
        release.set()
        await task

    asyncio.run(scenario())
    assert set(retained._entries) == {'p' * 20, RID}


def test_a_finished_answer_expires_on_a_timer(monkeypatch):
    """Review #4900: the hour holds even when no later request runs the purge."""
    timers = []

    async def scenario():
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(loop, 'call_later', lambda delay, callback, *args: timers.append((delay, callback)))
        await retained.RetainedRequestMiddleware(json_endpoint())(scope(), receive, noop_send)

    asyncio.run(scenario())
    (delay, callback), = timers
    assert delay > retained.RETENTION_SECONDS
    finished = retained._entries[RID].finished_at
    monkeypatch.setattr(retained.time, 'time', lambda: finished + delay)
    callback()
    assert RID not in retained._entries


def test_a_caller_who_cannot_read_the_answer_back_is_not_retained():
    """Review #4900: a credential-free Docker client keeps only its live answer."""
    sent = []

    async def send(message):
        sent.append(message)

    middleware = retained.RetainedRequestMiddleware(json_endpoint(), can_collect=lambda _scope: False)
    asyncio.run(middleware(scope(), receive, send))
    assert sent[0]['status'] == 200
    assert retained.get(RID) is None


def test_the_app_retains_only_for_callers_with_the_read_tier():
    """Wiring: the real app asks the same tier GET /system/requests/{id} requires."""
    import main
    from api import dependencies

    (wired,) = [m for m in main.app.user_middleware if m.cls is retained.RetainedRequestMiddleware]
    assert wired.kwargs['can_collect'] is dependencies.holds_consumer_credential
    loopback = {'type': 'http', 'method': 'POST', 'path': '/transcribe', 'headers': [],
                'client': ('127.0.0.1', 50000)}
    assert dependencies.holds_consumer_credential(loopback) is True
