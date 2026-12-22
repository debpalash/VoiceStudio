"""The isolated ASR sidecar never loads CTranslate2 on CUDA without cuDNN 8 (#4901).

Setup now finishes without the libraries, and an explicit engine selection
reaches the sidecar without the parent's availability gate.
"""
import importlib
import sys
import types

import pytest


@pytest.fixture
def load(monkeypatch):
    """Load the sidecar model on a fake CUDA host; return the CT2 constructor calls."""
    runtime = importlib.import_module("engines._asr_sidecar.runtime")
    cudnn8 = importlib.import_module("core.cudnn8")
    execstack = importlib.import_module("core.execstack")
    ct2 = importlib.import_module("core.windows_rocm.ct2")
    isolation = importlib.import_module("core.windows_rocm.asr_isolation")
    monkeypatch.setattr(execstack, "ensure_ctranslate2_loadable", lambda: (True, "ok"))
    monkeypatch.setattr(ct2, "prepare_import", lambda: None)
    monkeypatch.setattr(ct2, "gpu_device_available", lambda: True)
    monkeypatch.setattr(isolation, "isolation_required", lambda: False)
    calls = []

    class Model:
        def __init__(self, name, device, compute_type):
            calls.append((device, compute_type))

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr(runtime, "_model", None)

    def run(usable):
        monkeypatch.setattr(cudnn8, "ctranslate2_cudnn_status", lambda: (usable, "cuDNN 8"))
        runtime.get_model()
        return calls

    yield run
    runtime._model = None


@pytest.mark.parametrize("override", [None, "float16"])
def test_without_cudnn_the_sidecar_transcribes_on_cpu(load, monkeypatch, override):
    if override:
        monkeypatch.setenv("ASR_COMPUTE_TYPE", override)
    else:
        monkeypatch.delenv("ASR_COMPUTE_TYPE", raising=False)

    assert load(False) == [("cpu", "int8")]


def test_with_cudnn_the_sidecar_keeps_the_gpu(load, monkeypatch):
    monkeypatch.delenv("ASR_COMPUTE_TYPE", raising=False)

    assert load(True) == [("cuda", "float16")]


def test_a_windows_rocm_worker_never_imports_torch(monkeypatch):
    """Torch's OpenMP beside CTranslate2's froze transcription there (#4706)."""
    import builtins

    from core import cudnn8
    from core.windows_rocm import isolation_policy

    real, attempts = builtins.__import__, []

    def guarded(name, *args, **kwargs):
        if name.split(".")[0] == "torch":  # recorded: the caller swallows errors
            attempts.append(name)
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(cudnn8, "_status", None)
    monkeypatch.setattr(isolation_policy.sys, "platform", "win32")
    monkeypatch.setattr(isolation_policy.metadata, "version", lambda _name: "2.10.0+rocm7.2.1")
    monkeypatch.setattr(builtins, "__import__", guarded)
    usable, _reason = cudnn8.ctranslate2_cudnn_status()
    assert usable and attempts == []
