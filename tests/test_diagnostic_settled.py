"""One failure, one report: expected outcomes are not faults, and a failure the
backend queued is marked on the response so the client does not report it again."""
import asyncio
import json

import pytest

from test_diagnostic_reports import records, reporter  # noqa: F401 — shared isolated fixture

HEADER = "X-OmniVoice-Failure-Handled"


def _expected_errors():
    from core import failure
    from omnivoice.models.omnivoice import _ReferenceAsrNotInstalled
    from omnivoice.utils.audio import ExpectedInputError
    from services.asr_backend import ASRModelMissingError
    from services.mlx_batch_broker import BrokerQueueFull
    from services.model_manager import GpuPoolBusyError
    from services.tts_backend import TTSInputError

    return [
        ExpectedInputError("[clone_ref_too_long] private"),
        _ReferenceAsrNotInstalled("private"),
        failure.ReferenceTranscriptRequiredError(),
        failure.SourceLanguageRequiredError(),
        failure.NoAudioTrackError("private"),
        failure.InvalidMediaFileError("private"),
        TTSInputError("private"),
        ASRModelMissingError({}),
        GpuPoolBusyError("private"),
        BrokerQueueFull("private"),
    ]


def test_expected_outcomes_are_not_reported_by_any_owner(reporter):  # noqa: F811
    from core import diagnostic_reports

    reporter.consent(True)
    for error in _expected_errors():
        assert not diagnostic_reports.capture_failure("engine", error=error), type(error)
        assert diagnostic_reports.report_settled(error), type(error)
    assert records(reporter) == []


def test_real_reference_checks_raise_expected_outcomes():
    import torch

    from omnivoice.utils.audio import ExpectedInputError, validate_clone_reference

    with pytest.raises(ExpectedInputError, match="clone_ref_unusable") as caught:
        validate_clone_reference(torch.zeros(1, 0), 0.0)
    assert isinstance(caught.value, ValueError) and caught.value.diagnostic_expected


def test_genuine_runtime_error_is_reported_exactly_once(reporter, monkeypatch, tmp_path):  # noqa: F811
    from core import diagnostic_reports, error_journal
    from services import gpu_gateway

    monkeypatch.setattr(error_journal, "JOURNAL_PATH", str(tmp_path / "j.jsonl"), raising=False)
    reporter.consent(True)
    error = RuntimeError("private")

    async def fail(*_a, **_kw):
        raise error

    monkeypatch.setattr(gpu_gateway, "_run_local", fail)

    async def run():
        with pytest.raises(RuntimeError):
            await gpu_gateway.run(local=gpu_gateway.LocalCall(lambda: None))

    asyncio.run(run())
    error_journal.record(error, route="/generate")
    assert diagnostic_reports.report_settled(error)
    assert len(records(reporter)) == 1


@pytest.fixture
def app():
    """The app's own two error handlers over minimal routes."""
    from fastapi import FastAPI, HTTPException
    from starlette.exceptions import HTTPException as StarletteHTTPException

    import main
    from core import diagnostic_reports

    assert main.app.exception_handlers[StarletteHTTPException] is main.diagnostic_http_exception_handler
    app = FastAPI()
    app.add_exception_handler(StarletteHTTPException, main.diagnostic_http_exception_handler)
    app.add_exception_handler(Exception, main.global_exception_handler)

    def captured(error):
        diagnostic_reports.capture_failure("engine", error=error)
        return error

    @app.get("/wrapped")
    def wrapped():
        try:
            raise captured(RuntimeError("private"))
        except RuntimeError as exc:
            raise HTTPException(500, "x") from exc

    @app.get("/expected")
    def expected():
        from omnivoice.utils.audio import ExpectedInputError

        try:
            raise ExpectedInputError("private")
        except ValueError:
            raise HTTPException(400, "x")  # implicit context, no ``from``

    @app.get("/uncaptured")
    def uncaptured():
        try:
            raise RuntimeError("private")
        except RuntimeError as exc:
            raise HTTPException(500, "x") from exc

    @app.get("/plain")
    def plain():
        raise HTTPException(503, "x")

    return app


@pytest.mark.parametrize(
    "path,enabled,marked",
    [
        ("/wrapped", True, True),
        ("/wrapped", False, False),  # nothing queued, so the client still reports
        ("/expected", True, True),
        ("/uncaptured", True, False),
        ("/plain", True, False),
    ],
)
def test_response_marks_only_settled_failures(reporter, app, path, enabled, marked):  # noqa: F811
    from fastapi.testclient import TestClient

    reporter.consent(enabled)
    response = TestClient(app, raise_server_exceptions=False).get(path)
    assert (response.headers.get(HEADER) == "1") is marked
    assert response.json() == {"detail": "x"}
    assert len(records(reporter)) == (1 if path == "/wrapped" and enabled else 0)


def test_unhandled_500_is_marked_and_reported_once(reporter, monkeypatch, tmp_path):  # noqa: F811
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import main
    from core import error_journal

    monkeypatch.setattr(main, "CRASH_LOG_PATH", str(tmp_path / "crash.log"))
    monkeypatch.setattr(error_journal, "JOURNAL_PATH", str(tmp_path / "j.jsonl"), raising=False)
    reporter.consent(True)
    app = FastAPI()
    app.add_exception_handler(Exception, main.global_exception_handler)
    app.add_middleware(main.DiagnosticRequestAuthorityMiddleware)

    @app.get("/boom")
    def boom():
        raise RuntimeError("private")

    response = TestClient(app, raise_server_exceptions=False).get("/boom")
    assert response.status_code == 500 and response.headers[HEADER] == "1"
    assert len(records(reporter)) == 1


@pytest.mark.parametrize("error,reported", [("expected", 0), ("runtime", 1)])
def test_dub_stream_dispatcher_does_not_recount_expected_outcomes(
    reporter, monkeypatch, error, reported  # noqa: F811
):
    from core import diagnostic_reports
    from core.tasks import TaskManager
    from omnivoice.utils.audio import ExpectedInputError

    globals_ = TaskManager.worker.__globals__
    for name in ["create", "mark_running", "append_event", "mark_failed", "mark_done"]:
        monkeypatch.setattr(globals_["job_store"], name, lambda *a, **kw: None)
    monkeypatch.setattr(globals_["run_sentinel"], "touch_activity", lambda *a: None)
    reporter.consent(True)

    async def run():
        manager = TaskManager()

        async def stream():
            exc = ExpectedInputError("p") if error == "expected" else RuntimeError("p")
            queued = diagnostic_reports.capture_failure("dub", error=exc)
            yield diagnostic_reports.preserve_failure_identity(
                f"data: {json.dumps({'type': 'error', 'error': 'x'})}\n\n", exc, reported=queued
            )

        await manager.add_task("id", "dub_generate", stream)
        worker = asyncio.create_task(manager.worker())
        try:
            await asyncio.wait_for(manager.queue.join(), 2)
        finally:
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass

    asyncio.run(run())
    assert len(records(reporter)) == reported


@pytest.mark.parametrize(
    "cause,expected",
    [(FileNotFoundError(), True), (ValueError(), True), (OSError(5, "io"), False), (PermissionError(), False)],
)
def test_reference_io_faults_stay_reportable(reporter, cause, expected):  # noqa: F811
    from core import diagnostic_reports
    from services.tts_backend import TTSInputError, reference_error

    reporter.consent(True)
    error = reference_error("x", cause)
    assert isinstance(error, TTSInputError)
    assert diagnostic_reports.capture_failure("engine", error=error) is not expected
    assert len(records(reporter)) == (0 if expected else 1)


def test_unhandled_500_lets_a_cross_origin_page_read_the_marker():
    from types import SimpleNamespace

    import main

    origin = next(iter(main._allowed))
    headers = main._cors_headers_for(SimpleNamespace(headers={"origin": origin}))
    assert HEADER in headers["Access-Control-Expose-Headers"]


def test_every_hand_built_5xx_in_an_except_block_carries_the_marker():
    """Routes that answer for themselves bypass the app's error handlers."""
    import ast
    from pathlib import Path

    routers = Path(__file__).resolve().parents[1] / "backend" / "api"
    unmarked = []
    for path in routers.rglob("*.py"):
        for handler in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(handler, ast.ExceptHandler):
                continue
            for call in ast.walk(handler):
                if not (isinstance(call, ast.Call) and getattr(call.func, "id", "") == "JSONResponse"):
                    continue
                kwargs = {k.arg: ast.unparse(k.value) for k in call.keywords}
                if kwargs.get("status_code", "").startswith("5") and "handled_headers(" not in kwargs.get("headers", ""):
                    unmarked.append(f"{path.name}:{call.lineno}")
    assert unmarked == []
