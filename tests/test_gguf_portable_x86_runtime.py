"""The GGUF runtime must run on every x86-64 CPU (#2780).

A plain ggml configure compiles for the build host (GGML_NATIVE=ON), so a
runtime built on an AVX-512 CI runner dies with an illegal instruction on an
AVX2-only CPU. Every x86-64 CPU build uses runtime-dispatched CPU variants
instead. If an incompatible runtime is still on disk, the engine reports a
typed, actionable error and stays unavailable until the file changes.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from build_script_stubs import run_build
from gguf_cache_fixtures import gguf_binary, gguf_cache, gguf_engine

__all__ = ["gguf_binary", "gguf_cache", "gguf_engine"]

PORTABLE = ("-DGGML_NATIVE=OFF", "-DGGML_CPU_ALL_VARIANTS=ON", "-DGGML_BACKEND_DL=ON",
            "-DBUILD_SHARED_LIBS=ON")


@pytest.mark.parametrize("platform", ["linux-x86_64", "windows-x86_64", "darwin-x86_64"])
def test_x86_cpu_build_is_portable(tmp_path, platform):
    tools = {
        # Clone target is the last argument; buildcpu.sh would be a native build.
        "git": 'if [[ "$1" == clone ]]; then for d in "$@"; do :; done; mkdir -p "$d";'
               ' printf "#!/bin/sh\\necho native >> \\"$CMAKE_LOG\\"\\nexit 1\\n" > "$d/buildcpu.sh";'
               ' chmod +x "$d/buildcpu.sh"; fi',
        "cmake": 'printf "%s\\n" "$*" >> "$CMAKE_LOG"\n'
                 'if [[ "$1" == --build ]]; then mkdir -p build/Release;'
                 ' printf rt > build/omnivoice-tts; printf rt > build/Release/omnivoice-tts.exe;'
                 ' printf rt > build/tts-server; printf rt > build/Release/tts-server.exe;'
                 ' printf lib > build/libggml-cpu-haswell.so; fi',
    }
    log = tmp_path / "cmake.log"
    msvc = tmp_path / "msvc"
    msvc.mkdir()
    for dll in ("msvcp140.dll", "vcruntime140.dll"):
        (msvc / dll).write_text("crt")
    result = run_build(tmp_path, platform, tools=tools, env={
        "CMAKE_LOG": log.as_posix(), "OMNIVOICE_MSVC_RUNTIME_DIR": msvc.as_posix()})
    assert result.returncode == 0, result.stdout + result.stderr
    configure = [line for line in log.read_text(encoding="utf-8").splitlines() if line.startswith("-B build")]
    assert configure, log.read_text(encoding="utf-8")
    assert "native" not in log.read_text(encoding="utf-8")
    for line in configure:
        for flag in PORTABLE:
            assert flag in line, line


@pytest.mark.parametrize("code", [-4, 132, 0xC000001D, -1073741795])
def test_illegal_instruction_is_typed_and_sticky(gguf_binary, gguf_engine, monkeypatch, code):
    from services.binary_preflight import InvalidBinaryError

    monkeypatch.setattr(gguf_engine, "_CPU_INCOMPATIBLE", {})
    monkeypatch.setattr("services.binary_preflight.validate_executable", lambda *a, **k: None)
    monkeypatch.setattr(
        gguf_engine.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=code, stdout="", stderr=""),
    )
    assert gguf_engine.OmniVoiceGGUFBackend.is_available()[0] is True
    with pytest.raises(InvalidBinaryError, match="illegal instruction"):
        gguf_engine.OmniVoiceGGUFBackend()._run_subprocess([str(gguf_binary)], stdin_text="hi")
    ok, reason = gguf_engine.OmniVoiceGGUFBackend.is_available()
    assert ok is False and "illegal instruction" in reason

    # A rebuilt/reinstalled runtime is checked afresh.
    gguf_binary.write_bytes(b"\x7fELF-rebuilt-portable")
    assert gguf_engine.OmniVoiceGGUFBackend.is_available()[0] is True


def test_probe_reports_illegal_instruction(gguf_binary, gguf_engine, monkeypatch):
    from services.binary_preflight import InvalidBinaryError

    monkeypatch.setattr(gguf_engine, "_CPU_INCOMPATIBLE", {})
    monkeypatch.setattr(
        gguf_engine.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=-4, stdout=b"", stderr=b""),
    )
    with pytest.raises(InvalidBinaryError, match="illegal instruction"):
        gguf_engine.OmniVoiceGGUFBackend.probe_load(timeout=1)


def test_ordinary_failure_is_not_misreported(gguf_binary, gguf_engine, monkeypatch):
    monkeypatch.setattr(gguf_engine, "_CPU_INCOMPATIBLE", {})
    monkeypatch.setattr("services.binary_preflight.validate_executable", lambda *a, **k: None)
    monkeypatch.setattr(
        gguf_engine.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="bad prompt"),
    )
    with pytest.raises(RuntimeError, match="exited 1"):
        gguf_engine.OmniVoiceGGUFBackend()._run_subprocess([str(gguf_binary)], stdin_text="hi")
    assert gguf_engine.OmniVoiceGGUFBackend.is_available()[0] is True


@pytest.mark.parametrize(("code", "stderr"), [
    (-6, "dyld[533]: Library not loaded: @rpath/libggml.0.dylib\n  Reason: tried: '/x' (no such file)"),
    (127, "omnivoice-tts: error while loading shared libraries: libggml.so.0: cannot open"),
    (0xC0000135, ""),
])
def test_missing_libraries_are_not_healthy_nor_a_gpu_crash(
    gguf_binary, gguf_engine, monkeypatch, code, stderr,
):
    """The signed Mac app shipped a runtime that could not start; the probe called it fine (#5122)."""
    import os

    from services.binary_preflight import InvalidBinaryError

    runs = []

    def run(*_args, **kwargs):
        runs.append(kwargs)
        return SimpleNamespace(returncode=code, stdout="", stderr=stderr)

    monkeypatch.setattr(gguf_engine, "_LIBRARIES_MISSING", {})
    monkeypatch.setattr(gguf_engine, "_GPU_CRASHED", False)
    monkeypatch.setattr("services.binary_preflight.validate_executable", lambda *a, **k: None)
    monkeypatch.setattr(gguf_engine.subprocess, "run", run)
    backend = gguf_engine.OmniVoiceGGUFBackend

    with pytest.raises(InvalidBinaryError, match="could not load the libraries") as shown:
        backend.probe_load(timeout=1)
    assert "@rpath" not in str(shown.value)
    ok, reason = backend.is_available()
    assert ok is False and "could not load the libraries" in reason

    runs.clear()
    with pytest.raises(InvalidBinaryError, match="could not load the libraries"):
        backend()._run_subprocess([str(gguf_binary)], stdin_text="hi")
    assert len(runs) == 1 and gguf_engine._GPU_CRASHED is False

    # Polling the status does not start a runtime that nothing repaired.
    runs.clear()
    assert backend.is_available()[0] is False and not runs

    # Rebuilt over the same names, but still broken: started once, still unavailable.
    os.utime(gguf_binary, ns=(1, gguf_binary.stat().st_mtime_ns + 1_000_000_000))
    assert backend.is_available()[0] is False and len(runs) == 1
    monkeypatch.setattr(gguf_engine.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=0, stdout=b"", stderr=b""))
    os.utime(gguf_binary, ns=(1, gguf_binary.stat().st_mtime_ns + 1_000_000_000))
    assert backend.is_available()[0] is True


def test_a_failed_start_is_forgotten_after_a_repair_elsewhere(gguf_binary, gguf_engine, monkeypatch):
    """The missing library can be the system's: nothing in the engine's folder changes then."""
    from engines.omnivoice_gguf import compute
    from services.binary_preflight import InvalidBinaryError

    result = SimpleNamespace(
        returncode=127, stdout="",
        stderr="error while loading shared libraries: libgomp.so.1: cannot open")
    clock = [1000.0]
    monkeypatch.setattr(gguf_engine, "_LIBRARIES_MISSING", {})
    monkeypatch.setattr(compute, "_RUNTIME_CACHE", {})
    monkeypatch.setattr(gguf_engine.subprocess, "run", lambda *a, **k: result)
    monkeypatch.setattr(gguf_engine, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    backend = gguf_engine.OmniVoiceGGUFBackend

    assert compute.runtime_status()["ready"] is True
    with pytest.raises(InvalidBinaryError):
        backend.probe_load(timeout=1)
    assert compute.runtime_status()["ready"] is False  # not the earlier, cached yes
    assert backend.is_available()[0] is False

    # Time alone does not make a broken engine ready.
    clock[0] += gguf_engine._LIBRARIES_RECHECK_S
    assert backend.is_available()[0] is False
    assert compute.runtime_status()["ready"] is False

    result.returncode, repaired = 0, result.stderr
    assert backend.is_available()[0] is False  # tried a moment ago
    clock[0] += gguf_engine._LIBRARIES_RECHECK_S
    assert compute.runtime_status()["ready"] is True

    result.returncode, result.stderr = 127, repaired
    with pytest.raises(InvalidBinaryError):
        backend.probe_load(timeout=1)

    def hang(*_args, **_kwargs):
        raise gguf_engine.subprocess.TimeoutExpired("omnivoice-tts", 1)

    with monkeypatch.context() as patch:
        patch.setattr(gguf_engine.subprocess, "run", hang)
        with pytest.raises(gguf_engine.subprocess.TimeoutExpired):
            backend.probe_load(timeout=1)
    assert backend.is_available()[0] is False  # a test that hung repaired nothing
    result.returncode, result.stderr = 0, ""
    backend.probe_load(timeout=1)  # a new test is never answered from memory
    assert backend.is_available()[0] is True


def test_loader_message_is_logged_without_the_home_folder(gguf_binary, gguf_engine, monkeypatch, caplog):
    from services.binary_preflight import InvalidBinaryError

    monkeypatch.setattr(gguf_engine, "_LIBRARIES_MISSING", {})
    with pytest.raises(InvalidBinaryError):
        gguf_engine._raise_if_libraries_missing(
            gguf_binary, -6,
            b"dyld[1]: Library not loaded: @rpath/libggml.0.dylib\n tried: '/Users/somebody/app/x'")
    assert "libggml.0.dylib" in caplog.text and "somebody" not in caplog.text


def test_probe_rejects_a_crash_that_left_a_message(gguf_binary, gguf_engine, monkeypatch):
    monkeypatch.setattr(
        gguf_engine.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=-11, stdout=b"", stderr=b"ggml: loading backends"),
    )
    with pytest.raises(RuntimeError, match="exited -11"):
        gguf_engine.OmniVoiceGGUFBackend.probe_load(timeout=1)
