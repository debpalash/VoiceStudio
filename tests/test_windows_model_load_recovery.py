"""Windows OmniVoice load failures that recover or name their own fix."""
from __future__ import annotations

from types import SimpleNamespace

import pytest


def _winerror(number: int, text: str) -> OSError:
    error = OSError(f"[WinError {number}] {text}")
    error.winerror = number  # POSIX OSError has no winerror of its own
    return error


def _drive(monkeypatch, failures, platform="win32"):
    """Run ``_load_model_sync`` with a loader that raises ``failures`` in turn."""
    import services.model_manager as mm

    calls = {"load": 0, "sleeps": [], "released": []}
    pending = list(failures)

    class _Model:
        @staticmethod
        def from_pretrained(*args, **kwargs):
            calls["load"] += 1
            if pending:
                raise pending.pop(0)
            return SimpleNamespace()

    monkeypatch.setattr(mm, "_set_loading", lambda *a, **kw: None)
    monkeypatch.setattr(mm, "_lazy_omnivoice", lambda: _Model)
    monkeypatch.setattr(mm, "_lazy_torch", lambda: SimpleNamespace(float16="f16", float32="f32"))
    monkeypatch.setattr(mm, "get_best_device", lambda: "cpu")
    monkeypatch.setattr(mm, "resolve_omnivoice_checkpoint", lambda: "org/model")
    monkeypatch.setattr(mm, "should_preload_tts_asr", lambda: False)
    monkeypatch.setattr(mm, "release_after_oom", lambda exc: calls["released"].append("oom"))
    monkeypatch.setattr(mm, "_release_idle_tts_memory", lambda stage, keep=None: calls["released"].append(stage))
    retry = getattr(mm, "windows_load_retry", None)
    if retry is not None:
        monkeypatch.setattr(retry, "sys", SimpleNamespace(platform=platform))
        real = retry.load_with_retry
        monkeypatch.setattr(
            retry, "load_with_retry",
            lambda load, **kw: real(load, sleep=calls["sleeps"].append, **kw),
        )
    return mm, calls


@pytest.mark.parametrize("failure", [
    _winerror(32, "The process cannot access the file because it is being used by another process"),
    PermissionError(13, "Permission denied"),
    Exception("Access is denied. (os error 5)"),
])
def test_a_briefly_locked_model_file_is_loaded_again(monkeypatch, caplog, failure):
    mm, calls = _drive(monkeypatch, [failure])
    mm._load_model_sync()
    assert calls["load"] == 2 and calls["sleeps"] == [1.0]
    assert calls["released"] == []
    assert "locked or access was denied" in caplog.text


def test_a_lock_under_a_wrapper_error_is_found(monkeypatch):
    wrapper = OSError("Can't load the configuration")
    wrapper.__context__ = _winerror(5, "Access is denied")
    mm, calls = _drive(monkeypatch, [wrapper])
    mm._load_model_sync()
    assert calls["load"] == 2


def test_a_retry_does_not_start_a_load_during_shutdown(monkeypatch):
    mm, calls = _drive(monkeypatch, [_winerror(32, "in use")])

    class _ShutdownDuringWait(list):
        def append(self, delay):
            super().append(delay)
            mm.begin_shutdown()

    calls["sleeps"] = _ShutdownDuringWait()
    try:
        with pytest.raises(mm.ModelLoadInterruptedByShutdown):
            mm._load_model_sync()
    finally:
        mm.reset_shutdown_flag()
    assert calls["load"] == 1 and calls["sleeps"] == [1.0]


def test_a_permanently_locked_file_stops_after_two_retries(monkeypatch):
    failures = [_winerror(5, "Access is denied") for _ in range(3)]
    mm, calls = _drive(monkeypatch, failures)
    with pytest.raises(OSError, match="Access is denied"):
        mm._load_model_sync()
    assert calls["load"] == 3 and calls["sleeps"] == [1.0, 3.0]


@pytest.mark.parametrize("message", [
    "CUDA out of memory. Tried to allocate 2.00 GiB",
    "The paging file is too small for this operation to complete. (os error 1455)",
    "DefaultCPUAllocator: not enough memory: you tried to allocate 100 bytes",
])
def test_a_memory_failure_releases_idle_models_and_loads_once_more(monkeypatch, caplog, message):
    mm, calls = _drive(monkeypatch, [RuntimeError(message)])
    mm._load_model_sync()
    assert calls["load"] == 2 and calls["released"] == ["oom", "load"]
    assert "ran out of memory" in caplog.text


def test_a_second_memory_failure_is_raised(monkeypatch):
    mm, calls = _drive(monkeypatch, [RuntimeError("CUDA out of memory")] * 2)
    with pytest.raises(RuntimeError, match="out of memory"):
        mm._load_model_sync()
    assert calls["load"] == 2


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_other_platforms_do_not_retry(monkeypatch, platform):
    mm, calls = _drive(monkeypatch, [PermissionError(13, "Permission denied")], platform)
    with pytest.raises(PermissionError):
        mm._load_model_sync()
    assert calls["load"] == 1


DLL_FAILURES = [
    '[WinError 1114] A dynamic link library (DLL) initialization routine failed. '
    'Error loading "C:\\app\\torch\\lib\\c10.dll" or one of its dependencies.',
    "[WinError 126] Das angegebene Modul wurde nicht gefunden. Error loading "
    "C:\\app\\torch\\lib\\torch_cpu.dll or one of its dependencies.",
    "Could not find module 'C:\\app\\torchaudio\\lib\\libtorchaudio.pyd' (or one of its dependencies).",
]


@pytest.mark.parametrize("message", DLL_FAILURES)
def test_a_torch_library_that_will_not_load_is_named(message):
    from core.public_errors import public_exception_response

    body = public_exception_response(OSError(message), fallback="Failed.")
    assert body.get("docs_topic") == "TORCH_DLL_LOAD_FAILED"
    assert "Visual C++" in body["detail"] and "app\\torch" not in body["detail"]


def test_the_dll_failure_is_found_under_a_transformers_wrapper():
    from core.failure import build_failure, classify

    wrapper = RuntimeError("Could not import module 'AutoFeatureExtractor'.")
    wrapper.__cause__ = ImportError(
        "DLL load failed while importing _C: Le module est introuvable.", name="torch._C",
    )
    assert classify(wrapper) == "TORCH_DLL_LOAD_FAILED"
    assert build_failure(wrapper, stage="model-load")["docs_topic"] == "TORCH_DLL_LOAD_FAILED"


@pytest.mark.parametrize("message, topic", [
    ("DLL load failed while importing _C: An Application Control policy has blocked this file. torch",
     "WINDOWS_APP_CONTROL_BLOCKED"),
    ("DLL load failed while importing _C: The paging file is too small for this operation. torch",
     "WINDOWS_PAGING_FILE_TOO_SMALL"),
    ("DLL load failed while importing _soxr: The specified module could not be found.", ""),
    # Missing FFmpeg, not a broken PyTorch: the redistributable would not help.
    ("Could not load libtorchcodec. FFmpeg is not properly installed. Could not find module "
     "'C:\\app\\torchcodec\\libtorchcodec_core7.dll' (or one of its dependencies).", ""),
])
def test_other_dll_failures_keep_their_own_class(message, topic):
    from core.failure import classify

    assert classify(ImportError(message)) == topic
