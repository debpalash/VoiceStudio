"""A loaded MLX model may not hoard freed memory between requests."""

import ast
import importlib
import pathlib
import sys
import types

import pytest

BACKEND = pathlib.Path(__file__).resolve().parent.parent / "backend"


def _fake_mlx(monkeypatch, **attrs):
    core = types.ModuleType("mlx.core")
    for name, value in attrs.items():
        setattr(core, name, value)
    package = types.ModuleType("mlx")
    package.core = core
    monkeypatch.setitem(sys.modules, "mlx", package)
    monkeypatch.setitem(sys.modules, "mlx.core", core)


def test_idle_buffers_are_limited_to_a_quarter_of_memory(monkeypatch):
    limits = []
    _fake_mlx(monkeypatch, set_cache_limit=limits.append, device_info=lambda: {"memory_size": 32 << 30})
    importlib.import_module("services.model_manager").bound_mlx_cache()
    assert limits == [8 << 30]


@pytest.mark.parametrize("attrs", [
    {},
    {"device_info": lambda: {}, "set_cache_limit": lambda limit: None},
])
def test_an_mlx_without_the_setting_still_loads(monkeypatch, attrs):
    _fake_mlx(monkeypatch, **attrs)
    importlib.import_module("services.model_manager").bound_mlx_cache()


# The calls that bring an MLX model into this process.
LOADERS = {"load_model", "from_pretrained", "get_model", "transcribe", "MetalWorker"}


@pytest.mark.parametrize("path,function,loader", [
    ("services/tts_backend.py", "MLXAudioBackend._ensure_loaded", "load_model"),
    ("services/tts_backend.py", "Caramel2Backend._load_locked", "MetalWorker"),
    ("services/asr_backend.py", "MLXWhisperBackend.transcribe", "transcribe"),
    ("services/asr_backend.py", "MLXWhisperBackend.warmup", "get_model"),
    ("services/asr_backend.py", "ParakeetMLXBackend._ensure_model", "from_pretrained"),
    ("engines/omnivoice_mlx/backend.py", "OmniVoiceMLXBackend._ensure_loaded", "load_model"),
])
def test_every_loader_sets_the_limit_first(path, function, loader):
    owner, name = function.split(".")
    tree = ast.parse((BACKEND / path).read_text(encoding="utf-8"))
    body = next(item for node in tree.body if isinstance(node, ast.ClassDef) and node.name == owner
                for item in node.body if isinstance(item, ast.FunctionDef) and item.name == name)
    calls = {}
    for node in ast.walk(body):
        if isinstance(node, ast.Call):
            called = getattr(node.func, "attr", getattr(node.func, "id", None))
            calls[called] = min(calls.get(called, node.lineno), node.lineno)
    assert loader in LOADERS and calls["bound_mlx_cache"] < calls[loader]
