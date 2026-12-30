"""omnivoice-subprocess engine: registry wiring, recv-timeout override, and the
hard-kill-on-timeout recovery that is the whole point of the engine (#730/#1190).

The in-process engine's abandoned worker thread cannot be killed and holds the
MPS device; a subprocess engine's child CAN be hard-killed (proc.kill() in
SubprocessBackend._timeout_kill), reclaiming VRAM/device, and the next request
respawns a fresh sidecar. The hard-kill test below is the deterministic proof,
the direct counterpart to the in-process ThreadPoolExecutor reproducer where
the zombie outlives the reset.

CI stays model-free: the roundtrip/hard-kill tests spawn a stub sidecar that
speaks the wire protocol and either returns a sine wave or wedges forever
(text == "HANG"), instead of loading the multi-GB VoiceStudio model.
"""
import struct
import json
import math
import array
import base64
import io
import os
import subprocess
import sys
import time
import asyncio
from pathlib import Path

import pytest

from services.subprocess_backend import RECV_TIMEOUT_S, SubprocessBackend
from services.tts_backend import OmniVoiceBackend, get_backend_class, list_backends
from engines.omnivoice_subprocess import (
    OmniVoiceMPSSubprocessBackend,
    OmniVoiceSubprocessBackend,
)


# ── stub sidecar (model-free) ──────────────────────────────────────────────

STUB_SIDECAR = r'''
import sys, os, json, struct, time, math, array, base64, subprocess

def _send(o):
    b = json.dumps(o, separators=(",", ":")).encode()
    sys.stdout.buffer.write(struct.pack("!I", len(b)) + b)
    sys.stdout.buffer.flush()

def _recv():
    h = sys.stdin.buffer.read(4)
    if len(h) < 4:
        return None
    (n,) = struct.unpack("!I", h)
    body = bytearray()
    while len(body) < n:
        c = sys.stdin.buffer.read(n - len(body))
        if not c:
            return None
        body.extend(c)
    return json.loads(bytes(body).decode())

_send({"op": "ready", "engine": "omnivoice-subprocess", "sample_rate": 24000})
while True:
    m = _recv()
    if m is None:
        sys.exit(0)
    op = m.get("op")
    if op == "ping":
        _send({"op": "pong", "vram_mb": 0.0})
    elif op == "shutdown":
        sys.exit(0)
    elif op == "synthesize":
        t = m.get("text", "")
        if t == "ERROR":
            _send({"op": "error", "stage": "synthesize", "message": "bad model",
                   "traceback": "Traceback: useful child frame"})
            continue
        if t == "CRASH":
            os._exit(137)
        if t == "HANG":
            while True:  # wedge forever; the parent must hard-kill us
                time.sleep(1)
        if t == "HANG_CHILD":
            subprocess.Popen([
                sys.executable,
                "-c",
                "import os,time; time.sleep(1); "
                "open(os.environ['OMNIVOICE_TIMEOUT_MARKER'], 'w').write('bad')",
            ])
            while True:
                time.sleep(1)
        # Emit progress frames before the audio when asked, to exercise the
        # parent's progress-consuming recv loop (the cold-load fix).
        if t.startswith("PROG:"):
            for p in (10, 50, 90):
                _send({"op": "progress", "stage": "loading_model", "percent": p})
        sr = 24000
        pcm = array.array("h", (int(32767 * math.sin(2 * math.pi * 440 * i / sr)) for i in range(sr)))
        _send({"op": "audio", "audio_pcm_b64": base64.b64encode(pcm.tobytes()).decode(),
               "sample_rate": sr, "n_samples": sr,
               **({"model_proof": {"folder": "/m", "digest": "d"}} if t.startswith("PROOF") else {})})
    else:
        _send({"op": "error", "stage": "dispatch", "message": "unknown op %r" % op})
'''


@pytest.fixture
def stub_sidecar(tmp_path):
    p = tmp_path / "stub_sidecar.py"
    p.write_text(STUB_SIDECAR)
    return p


def _use_stub(monkeypatch, stub_path):
    monkeypatch.setattr(
        OmniVoiceSubprocessBackend, "sidecar_script",
        classmethod(lambda cls: stub_path),
    )


def test_reference_asr_hang_is_killed_and_next_request_recovers(monkeypatch, tmp_path):
    """Run the actual child dispatcher with a wedged native-ASR stand-in."""
    from engines.omnivoice_subprocess import main as sidecar
    from services import asr_backend, tts_backend

    marker = tmp_path / "entered-asr"
    script = tmp_path / "reference_child.py"
    script.write_text(
        "import importlib.util, sys, time, types\n"
        f"spec = importlib.util.spec_from_file_location('child', {str(Path(sidecar.__file__).resolve())!r})\n"
        "child = importlib.util.module_from_spec(spec); spec.loader.exec_module(child)\n"
        "def transcribe(path, *, release_after=False):\n"
        "    if path == 'hang.wav':\n"
        f"        open({str(marker)!r}, 'w').write('entered')\n"
        "        while True: time.sleep(0.1)\n"
        "    return 'Reference words.'\n"
        "sys.modules['omnivoice.utils.audio'] = types.SimpleNamespace(CLONE_REF_TEXT_MAX_SECONDS=20)\n"
        "sys.modules['services.tts_backend'] = types.SimpleNamespace(reference_duration_s=lambda _: 1, has_unresolved_clone_prompt=lambda *a, **k: False, generate_with_cached_ref=lambda model, **kw: model.generate(**kw))\n"
        "sys.modules['services.asr_backend'] = types.SimpleNamespace(transcribe_reference=transcribe)\n"
        "child._load_model = lambda _: types.SimpleNamespace(generate=lambda **kw: [None], sampling_rate=24000)\n"
        "child._tensor_to_pcm_b64 = lambda *args: ('AAAAAA==' if args[-1] == 'f32le' else 'AAA=', 24000, 1)\n"
        "sys.exit(child.main())\n"
    )
    _use_stub(monkeypatch, script)
    monkeypatch.setattr(tts_backend, "reference_duration_s", lambda _: 1)
    def forbidden_parent_asr(_path):
        pytest.fail("ASR ran in the API process outside the killable child")
    monkeypatch.setattr(asr_backend, "transcribe_reference", forbidden_parent_asr)
    monkeypatch.setattr(OmniVoiceSubprocessBackend, "recv_timeout_s", property(lambda _: 1.0))
    backend = OmniVoiceSubprocessBackend()
    try:
        with pytest.raises(RuntimeError, match="sidecar sent nothing"):
            backend.generate("hello", ref_audio="hang.wav")
        assert marker.exists(), "test must reach ASR before timing out"
        assert backend._proc is None or backend._proc.poll() is not None
        assert backend.generate("hello", ref_audio="okay.wav").shape[-1] == 1
    finally:
        backend.shutdown()


def test_sidecar_synthesis_encodes_a_reference_once_per_sidecar(monkeypatch, tmp_path):
    """Repeat requests reuse the cached clone prompt instead of re-selecting.

    Without it a long reference reloads the passage-selection Whisper on
    every line, and that phase alone can outlast the recv deadline.
    """
    from engines.omnivoice_subprocess import main as sidecar
    from services import tts_backend

    ref = tmp_path / "voice.wav"
    ref.write_bytes(b"RIFF")
    encodes, generated = [], []

    class Model:
        sampling_rate = 24_000

        def create_voice_clone_prompt(self, ref_audio, ref_text=None, preprocess_prompt=True):
            encodes.append(ref_audio)
            return object()

        def generate(self, **kw):
            generated.append(kw)
            return [None]

    model = Model()
    monkeypatch.setattr(sidecar, "_load_model", lambda _stdout: model)
    monkeypatch.setattr(sidecar, "_tensor_to_pcm_b64", lambda *a, **k: ("AAA=", 24_000, 1))
    monkeypatch.setattr(sidecar, "_send", lambda *_a, **_k: None)
    monkeypatch.setattr(tts_backend, "reference_duration_s", lambda _p: 73.0)
    # A disk hit would skip create_voice_clone_prompt and falsify the count.
    monkeypatch.setenv("OMNIVOICE_PROMPT_DISK_CACHE", "0")
    tts_backend.clear_clone_prompt_cache()
    try:
        for line in ("one", "two", "three"):
            sidecar._handle_synthesize({"text": line, "ref_audio": str(ref)}, None)
    finally:
        tts_backend.clear_clone_prompt_cache()

    assert len(encodes) == 1
    assert all("voice_clone_prompt" in kw and "ref_audio" not in kw for kw in generated)


def test_sidecar_asks_for_the_reference_recognizer_to_be_released(monkeypatch, tmp_path):
    """Ranking a long reference loads a recognizer beside the TTS model; the
    sidecar must have it unloaded before synthesis (8 GB unified memory)."""
    from engines.omnivoice_subprocess import main as sidecar
    from services import tts_backend

    ref = tmp_path / "long.wav"
    ref.write_bytes(b"RIFF")
    seen = {}

    def fake_generate(_model, **kw):
        seen.update(kw)
        return [None]

    monkeypatch.setattr(sidecar, "_load_model", lambda _stdout: type("M", (), {"sampling_rate": 24_000})())
    monkeypatch.setattr(sidecar, "_tensor_to_pcm_b64", lambda *a, **k: ("AAA=", 24_000, 1))
    monkeypatch.setattr(sidecar, "_send", lambda *_a, **_k: None)
    monkeypatch.setattr(tts_backend, "reference_duration_s", lambda _p: 73.0)
    monkeypatch.setattr(tts_backend, "generate_with_cached_ref", fake_generate)

    sidecar._handle_synthesize({"text": "hi", "ref_audio": str(ref)}, None)

    assert seen["release_reference_asr"] is True


def test_sidecar_short_reference_without_transcript_is_encoded_once(monkeypatch, tmp_path):
    """A short reference whose transcript cannot be resolved must not reload
    the model's own ASR on every line: it takes the cached-prompt path too."""
    from engines.omnivoice_subprocess import main as sidecar
    from services import asr_backend, tts_backend

    ref = tmp_path / "short.wav"
    ref.write_bytes(b"RIFF")
    encodes, generated = [], []

    class Model:
        sampling_rate = 24_000

        def create_voice_clone_prompt(self, ref_audio, ref_text=None, preprocess_prompt=True):
            encodes.append(ref_audio)
            return object()

        def generate(self, **kw):
            generated.append(kw)
            return [None]

    model = Model()
    monkeypatch.setattr(sidecar, "_load_model", lambda _stdout: model)
    monkeypatch.setattr(sidecar, "_tensor_to_pcm_b64", lambda *a, **k: ("AAA=", 24_000, 1))
    monkeypatch.setattr(sidecar, "_send", lambda *_a, **_k: None)
    monkeypatch.setattr(tts_backend, "reference_duration_s", lambda _p: 5.0)
    asr_calls = []
    monkeypatch.setattr(
        asr_backend, "transcribe_reference",
        lambda *_a, **_k: asr_calls.append(1),  # returns None: no words found
    )
    recognizers = ["installed-none"]
    monkeypatch.setattr(tts_backend, "_reference_asr_identity", lambda: recognizers[0])
    # A disk hit would skip create_voice_clone_prompt and falsify the count.
    monkeypatch.setenv("OMNIVOICE_PROMPT_DISK_CACHE", "0")
    tts_backend.clear_clone_prompt_cache()

    def speak(line):
        sidecar._handle_synthesize({"text": line, "ref_audio": str(ref)}, None)

    try:
        for line in ("one", "two", "three"):
            speak(line)
        assert len(encodes) == 1
        assert all("voice_clone_prompt" in kw and "ref_audio" not in kw for kw in generated)
        # Only the first request tries the recognizer, and only once: the
        # prompt build must not repeat the sidecar's unsuccessful pre-pass.
        # Once the prompt is cached, later lines never load it again.
        assert len(asr_calls) == 1

        # The user installs or selects another recognizer: it gets its turn
        # (the stale prompt is not trusted), and when it also finds no words
        # the cached prompt is reused and trusted again for the new chain.
        # Its single empty attempt runs before the prompt-cache hit and is not
        # repeated on the way to that hit.
        recognizers[0] = "newly-selected"
        speak("four")
        assert len(asr_calls) == 2
        assert len(encodes) == 1
        speak("five")
        assert len(asr_calls) == 2
    finally:
        tts_backend.clear_clone_prompt_cache()


def test_sidecar_keeps_retrying_a_recognizer_that_errors(monkeypatch, tmp_path):
    """Only a recognition that completed without words may be remembered: an
    error is transient, so the recognizer is tried again on the next line."""
    from engines.omnivoice_subprocess import main as sidecar
    from services import asr_backend, tts_backend

    ref = tmp_path / "flaky.wav"
    ref.write_bytes(b"RIFF")
    encodes, asr_calls = [], []

    class Model:
        sampling_rate = 24_000

        def create_voice_clone_prompt(self, ref_audio, ref_text=None, preprocess_prompt=True):
            encodes.append(ref_audio)
            return object()

        def generate(self, **kw):
            return [None]

    def failing_transcribe(*_a, **_k):
        asr_calls.append(1)
        raise RuntimeError("recognizer crashed")

    model = Model()
    monkeypatch.setattr(sidecar, "_load_model", lambda _stdout: model)
    monkeypatch.setattr(sidecar, "_tensor_to_pcm_b64", lambda *a, **k: ("AAA=", 24_000, 1))
    monkeypatch.setattr(sidecar, "_send", lambda *_a, **_k: None)
    monkeypatch.setattr(tts_backend, "reference_duration_s", lambda _p: 5.0)
    monkeypatch.setattr(tts_backend, "_reference_asr_identity", lambda: "installed-none")
    monkeypatch.setattr(asr_backend, "transcribe_reference", failing_transcribe)
    monkeypatch.setenv("OMNIVOICE_PROMPT_DISK_CACHE", "0")
    tts_backend.clear_clone_prompt_cache()
    try:
        for line in ("one", "two", "three"):
            sidecar._handle_synthesize({"text": line, "ref_audio": str(ref)}, None)
    finally:
        tts_backend.clear_clone_prompt_cache()

    assert len(asr_calls) == 3  # the sidecar pre-pass, once on every line
    assert len(encodes) == 1    # the prompt itself is still reused


# ── registry + isolation ───────────────────────────────────────────────────


def test_registry_resolves_to_subprocess_backend():
    assert get_backend_class("omnivoice-subprocess") is OmniVoiceSubprocessBackend


@pytest.mark.parametrize(
    ("family", "expected_name"),
    [("mps", "OmniVoiceMPSSubprocessBackend"), ("cuda", "OmniVoiceBackend"),
     ("cpu", "OmniVoiceBackend")],
)
def test_omnivoice_is_crash_isolated_only_on_mps(monkeypatch, family, expected_name):
    from core.device_caps import HostCaps

    available = (family, "cpu") if family != "cpu" else ("cpu",)
    monkeypatch.setattr(
        "core.device_caps.detect_host_caps",
        lambda: HostCaps(family=family, available_families=available),
    )

    resolved = get_backend_class("omnivoice")
    assert resolved.__name__ == expected_name
    if family != "mps":
        assert resolved is OmniVoiceBackend


def test_engine_catalogue_reports_effective_mps_isolation(monkeypatch):
    from core.device_caps import HostCaps
    from services import tts_backend

    monkeypatch.setattr(tts_backend, "_REGISTRY", {"omnivoice": OmniVoiceBackend})
    monkeypatch.setattr(
        "core.device_caps.detect_host_caps",
        lambda: HostCaps(family="mps", available_families=("mps", "cpu")),
    )
    monkeypatch.setattr(
        "engines.omnivoice_subprocess.OmniVoiceSubprocessBackend.is_available",
        classmethod(lambda cls: (True, "ready")),
    )

    row = next(item for item in list_backends() if item["id"] == "omnivoice")
    assert row["isolation_mode"] == "subprocess"


def _catalogue_host(monkeypatch, family, registry):
    from core.device_caps import HostCaps
    from services import tts_backend

    families = (family,) if family == "cpu" else (family, "cpu")
    monkeypatch.setattr(tts_backend, "_REGISTRY", registry)
    monkeypatch.setattr(
        "core.device_caps.detect_host_caps",
        lambda: HostCaps(family=family, available_families=families),
    )
    monkeypatch.setattr(
        OmniVoiceSubprocessBackend,
        "is_available",
        classmethod(lambda cls: (True, "sidecar healthy")),
    )


def test_mps_public_inventory_has_one_omnivoice_identity(monkeypatch):
    registry = {
        "omnivoice": OmniVoiceBackend,
        "omnivoice-subprocess": OmniVoiceSubprocessBackend,
    }
    _catalogue_host(monkeypatch, "mps", registry)

    public_ids = tuple(item["id"] for item in list_backends())
    internal_ids = tuple(item["id"] for item in list_backends(include_hidden=True))

    assert public_ids == ("omnivoice",)
    assert internal_ids == tuple(registry)
    assert get_backend_class("omnivoice") is OmniVoiceMPSSubprocessBackend
    assert get_backend_class("omnivoice-subprocess") is OmniVoiceSubprocessBackend


def test_active_routing_preserves_hidden_mps_compatibility_id(monkeypatch):
    from services import tts_backend

    _catalogue_host(
        monkeypatch,
        "mps",
        {"omnivoice-subprocess": OmniVoiceSubprocessBackend},
    )
    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "omnivoice-subprocess")
    route = tts_backend.active_routing()
    assert route is not None
    assert route["engine"] == "omnivoice-subprocess"
    assert (route["available"], route["effective_device"]) == (True, "mps")
    assert (route["routing_status"], route["routing_reason"]) == ("accelerated", None)


@pytest.mark.parametrize(
    "family",
    [pytest.param("cuda", id="nvidia"), pytest.param("cpu", id="software")],
)
def test_non_mps_inventory_does_not_suppress_compatibility_choice(monkeypatch, family):
    entries = {
        "omnivoice": OmniVoiceBackend,
        "omnivoice-subprocess": OmniVoiceSubprocessBackend,
    }
    _catalogue_host(monkeypatch, family, entries)
    visible = {row["id"]: row for row in list_backends()}
    assert visible.keys() == entries.keys()


def test_mps_startup_does_not_preload_native_model(monkeypatch):
    from core.device_caps import HostCaps
    from services import model_manager

    monkeypatch.setattr(
        "core.device_caps.detect_host_caps",
        lambda: HostCaps(family="mps", available_families=("mps", "cpu")),
    )
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "omnivoice")
    monkeypatch.setattr(model_manager, "model", None)

    async def fail_load():
        raise AssertionError("native OmniVoice must not load in the API process on MPS")

    monkeypatch.setattr(model_manager, "_load_model_with_timeout", fail_load)
    asyncio.run(model_manager.preload_model())


def test_streaming_mps_path_does_not_load_native_model(monkeypatch):
    from api.routers.tts_stream import _resolve_stream_backend
    from services import model_manager, tts_backend

    sentinel = object()
    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "omnivoice")
    monkeypatch.setattr(
        tts_backend, "get_backend_class", lambda _id: OmniVoiceMPSSubprocessBackend,
    )
    monkeypatch.setattr(tts_backend, "get_active_tts_backend", lambda: sentinel)

    async def fail_load():
        raise AssertionError("streaming must not load native OmniVoice on MPS")

    monkeypatch.setattr(model_manager, "get_model", fail_load)
    assert asyncio.run(_resolve_stream_backend(None)) is sentinel


def test_is_marked_subprocess_isolated():
    # list_backends() detects isolation via this duck-typed marker, not issubclass.
    assert getattr(OmniVoiceSubprocessBackend, "_is_subprocess_isolated", False) is True


def test_is_available_returns_tuple():
    ok, msg = OmniVoiceSubprocessBackend.is_available()
    assert isinstance(ok, bool)
    assert isinstance(msg, str)


# ── recv-timeout override (the F1-1 base-class hook) ───────────────────────


class _PlainBackend(SubprocessBackend):
    """Minimal concrete subclass that does NOT override recv_timeout_s."""
    id = "plain"

    @classmethod
    def is_available(cls):
        return True, "ok"

    @property
    def sample_rate(self):
        return 24000

    @property
    def supported_languages(self):
        return ["multi"]


def test_base_generate_deadline_is_the_generate_constant_not_the_ping_budget():
    from services.subprocess_backend import GENERATE_RECV_TIMEOUT_S

    assert GENERATE_RECV_TIMEOUT_S == 600.0
    assert _PlainBackend.recv_timeout_s == GENERATE_RECV_TIMEOUT_S
    assert _PlainBackend().recv_timeout_s == GENERATE_RECV_TIMEOUT_S
    assert SubprocessBackend.recv_timeout_s == GENERATE_RECV_TIMEOUT_S
    assert RECV_TIMEOUT_S == 60.0

def test_sidecar_spawn_delegates_all_containment_to_nested_owner(monkeypatch, tmp_path):
    from services import subprocess_backend as backend_module

    captured = {}

    class StubProcess:
        stderr = io.BytesIO()

        @staticmethod
        def poll():
            return None

    def fake_spawn(argv, **kwargs):
        captured.update(kwargs)
        return StubProcess()

    monkeypatch.setattr(_PlainBackend, "venv_python", classmethod(lambda cls: Path(sys.executable)))
    monkeypatch.setattr(
        _PlainBackend,
        "sidecar_script",
        classmethod(lambda cls: tmp_path / "stub.py"),
    )
    monkeypatch.setattr(backend_module, "spawn_owned", fake_spawn)
    monkeypatch.setattr(backend_module, "_ensure_reaper_running", lambda: None)
    backend = _PlainBackend()
    monkeypatch.setattr(backend, "_recv_with_timeout", lambda _timeout: {"op": "ready"})

    try:
        backend._spawn()
        assert not ({"start_new_session", "creationflags", "preexec_fn"} & captured.keys())
    finally:
        backend._proc = None


def test_omnivoice_subprocess_recv_timeout_overrides_default():
    b = OmniVoiceSubprocessBackend()
    assert b.recv_timeout_s == 300.0  # aligns with the generate budget


def test_omnivoice_subprocess_has_longer_spawn_budget_than_other_sidecars():
    assert _PlainBackend.spawn_ready_timeout_s == 30.0
    assert OmniVoiceSubprocessBackend.spawn_ready_timeout_s == 120.0


def test_spawn_uses_backend_specific_ready_timeout(monkeypatch, tmp_path):
    _use_stub(monkeypatch, tmp_path / "unused.py")
    backend = OmniVoiceSubprocessBackend()
    observed = []

    class StubProcess:
        stderr = io.BytesIO()

        @staticmethod
        def poll():
            return None

    monkeypatch.setattr(
        "services.subprocess_backend.spawn_owned",
        lambda *_args, **_kwargs: StubProcess(),
    )
    monkeypatch.setattr(
        backend,
        "_recv_with_timeout",
        lambda timeout: observed.append(timeout) or {"op": "ready"},
    )
    monkeypatch.setattr("services.subprocess_backend._ensure_reaper_running", lambda: None)

    try:
        backend._spawn()
    finally:
        backend._proc = None

    assert observed == [120.0]


def test_omnivoice_subprocess_recv_timeout_env_override(monkeypatch):
    monkeypatch.setenv("OMNIVOICE_SIDECAR_RECV_TIMEOUT_S", "120")
    assert OmniVoiceSubprocessBackend().recv_timeout_s == 120.0


def test_omnivoice_subprocess_recv_timeout_floors_at_30s(monkeypatch):
    # A misconfigured tiny value must still leave time for a real handshake.
    monkeypatch.setenv("OMNIVOICE_SIDECAR_RECV_TIMEOUT_S", "1")
    assert OmniVoiceSubprocessBackend().recv_timeout_s == 30.0


def test_subprocess_sidecar_timeout_error_message(monkeypatch):
    """When a sidecar hits its receive timeout, generate() must report the
    timeout and deadline rather than describing a generic pipe-closed crash (#2103)."""
    b = _PlainBackend()

    class _FakeProc:
        def poll(self):
            return None

    b._proc = _FakeProc()
    monkeypatch.setattr(b, "_send", lambda msg: None)

    def fake_recv_timeout(timeout_s):
        b._last_recv_timed_out = True
        return None

    monkeypatch.setattr(b, "_recv_with_timeout", fake_recv_timeout)
    monkeypatch.setattr(b, "_reap_unusable_process", lambda proc: None)

    with pytest.raises(RuntimeError) as exc:
        b.generate("hello")
    assert "600s" in str(exc.value)
    assert "stopped it" in str(exc.value)
    b._proc = None


def test_subprocess_sidecar_initial_empty_crash_reports_pipe_closed(monkeypatch):
    """When a sidecar process terminates without timing out, generate() reports pipe closure (#2103)."""
    b = _PlainBackend()

    class _FakeProc:
        def poll(self):
            return None

    b._proc = _FakeProc()
    monkeypatch.setattr(b, "_send", lambda msg: None)

    def fake_recv_crash(timeout_s):
        b._last_recv_timed_out = False
        return None

    monkeypatch.setattr(b, "_recv_with_timeout", fake_recv_crash)
    monkeypatch.setattr(b, "_reap_unusable_process", lambda proc: None)

    with pytest.raises(RuntimeError) as exc:
        b.generate("hello")
    assert "sidecar closed pipe mid-generate" in str(exc.value)
    b._proc = None


def test_subprocess_engine_timeouts_raised():
    """All large subprocess TTS engines must declare generous timeouts rather
    than inheriting the 60s class default (#2103)."""
    from engines.confucius4 import Confucius4Backend
    from engines.dots_tts import DotsTTSBackend
    from engines.moss_tts_v15 import MossTTSV15Backend
    from engines.supertonic3.backend import Supertonic3Backend

    assert Confucius4Backend().recv_timeout_s >= 300.0
    assert DotsTTSBackend().recv_timeout_s >= 300.0
    assert MossTTSV15Backend().recv_timeout_s >= 300.0
    assert Supertonic3Backend().recv_timeout_s >= 300.0


def test_subprocess_engine_timeout_env_overrides(monkeypatch):
    """Subprocess TTS engines honor their engine-specific receive timeout env overrides (#2103)."""
    from engines.confucius4 import Confucius4Backend
    from engines.dots_tts import DotsTTSBackend
    from engines.moss_tts_v15 import MossTTSV15Backend
    from engines.supertonic3.backend import Supertonic3Backend

    monkeypatch.setenv("OMNIVOICE_CONFUCIUS4_RECV_TIMEOUT_S", "1200")
    monkeypatch.setenv("OMNIVOICE_DOTS_TTS_RECV_TIMEOUT_S", "1000")
    monkeypatch.setenv("OMNIVOICE_MOSS_TTS_V15_RECV_TIMEOUT_S", "1100")
    monkeypatch.setenv("OMNIVOICE_SUPERTONIC3_RECV_TIMEOUT_S", "500")

    assert Confucius4Backend().recv_timeout_s == 1200.0
    assert DotsTTSBackend().recv_timeout_s == 1000.0
    assert MossTTSV15Backend().recv_timeout_s == 1100.0
    assert Supertonic3Backend().recv_timeout_s == 500.0


def test_subprocess_asr_recv_timeout_env_override(monkeypatch):
    """SubprocessASRBackend.recv_timeout_s honors OMNIVOICE_ASR_RECV_TIMEOUT_S
    and safely rejects non-finite, malformed, zero, or negative inputs (#2103)."""
    from pathlib import Path
    from services.subprocess_asr import SubprocessASRBackend

    class _FakeASR(SubprocessASRBackend):
        id = "fake-asr"
        display_name = "fake-asr"
        gpu_compat = ("cuda", "mps", "cpu")

        @classmethod
        def is_available(cls): return True, "ok"
        @classmethod
        def venv_python(cls): return Path(sys.executable)
        @classmethod
        def sidecar_script(cls): return Path("fake")

    b = _FakeASR()
    assert b.recv_timeout_s == 600.0

    # Valid override
    monkeypatch.setenv("OMNIVOICE_ASR_RECV_TIMEOUT_S", "750")
    assert b.recv_timeout_s == 750.0

    # Malformed value falls back to default
    monkeypatch.setenv("OMNIVOICE_ASR_RECV_TIMEOUT_S", "not-a-number")
    assert b.recv_timeout_s == 600.0

    # Non-finite values fall back to default
    for invalid in ("nan", "inf", "-inf"):
        monkeypatch.setenv("OMNIVOICE_ASR_RECV_TIMEOUT_S", invalid)
        assert b.recv_timeout_s == 600.0

    # Zero or negative values clamped to 30.0 minimum
    for low in ("0", "-10", "15"):
        monkeypatch.setenv("OMNIVOICE_ASR_RECV_TIMEOUT_S", low)
        assert b.recv_timeout_s == 30.0


def test_subprocess_asr_timeout_error_message(monkeypatch):
    """SubprocessASRBackend.transcribe() raises actionable timeout guidance when watchdog fires (#2103)."""
    from pathlib import Path
    from services.subprocess_asr import SubprocessASRBackend

    class _FakeASR(SubprocessASRBackend):
        id = "fake-asr"
        display_name = "fake-asr"
        gpu_compat = ("cuda", "mps", "cpu")

        @classmethod
        def is_available(cls): return True, "ok"
        @classmethod
        def venv_python(cls): return Path(sys.executable)
        @classmethod
        def sidecar_script(cls): return Path("fake")

    class _FakeProc:
        def poll(self): return None
        def wait(self, timeout=None): return 0
        def kill(self): pass
        def terminate(self): pass

    b = _FakeASR()
    b._proc = _FakeProc()
    monkeypatch.setattr(b, "_spawn", lambda: None)
    monkeypatch.setattr(b, "_send", lambda msg: None)

    def fake_recv_timeout(timeout_s):
        b._last_recv_timed_out = True
        return None

    monkeypatch.setattr(b, "_recv_with_timeout", fake_recv_timeout)
    monkeypatch.setattr(b, "shutdown", lambda: None)
    monkeypatch.setattr("services.model_manager.running_on_gpu_pool", lambda: True)

    with pytest.raises(RuntimeError) as exc:
        b.transcribe("test.wav")
    assert "fake-asr ASR sidecar exceeded receive timeout" in str(exc.value)
    assert "OMNIVOICE_ASR_RECV_TIMEOUT_S" in str(exc.value)


def test_generate_timeout_s_coordinates_with_engine_recv_timeout():
    """Outer generation timeout must coordinate with engine sidecar timeout with bounded grace (#2103)."""
    from services.model_manager import generate_timeout_s

    class _SlowEngine:
        recv_timeout_s = 900.0

    # With 900s sidecar timeout, outer budget must include at least 5s grace (>= 905s).
    budget = generate_timeout_s("short text", engine=_SlowEngine())
    assert budget >= 905.0

    class _FastEngine:
        recv_timeout_s = 60.0

    # For fast engines, the default GPU/CPU budget still applies as the floor.
    budget_fast = generate_timeout_s("short text", engine=_FastEngine(), execution_device="cuda")
    assert budget_fast >= 300.0


# ── roundtrip via the stub sidecar ─────────────────────────────────────────


def test_roundtrip_synthesize_returns_audio_tensor(stub_sidecar, monkeypatch):
    _use_stub(monkeypatch, stub_sidecar)
    b = OmniVoiceSubprocessBackend()
    try:
        tensor = b.generate("hello")
        assert tensor.shape[0] == 1              # (1, n_samples)
        assert tensor.shape[1] == 24000          # 1s of 24 kHz from the stub
        assert tensor.abs().max() > 0.0          # non-silent sine
    finally:
        b.shutdown()


def test_generate_consumes_progress_frames_before_audio(stub_sidecar, monkeypatch):
    # Regression for the cold-load bug: a sidecar that emits {"op": "progress"}
    # frames (as the real one does during a model load) before the audio frame
    # must NOT make generate() raise "unexpected op". The base loops on progress.
    _use_stub(monkeypatch, stub_sidecar)
    b = OmniVoiceSubprocessBackend()
    try:
        tensor = b.generate("PROG:hello")  # stub emits 3 progress frames first
        assert tensor.shape[1] == 24000    # got the audio despite the progress
    finally:
        b.shutdown()


# ── hard-kill on timeout + recovery (the load-bearing regression) ──────────


def test_wedged_sidecar_is_hard_killed_and_recovers(stub_sidecar, monkeypatch):
    _use_stub(monkeypatch, stub_sidecar)
    # Short effective timeout so the test is fast. The property floors env at
    # 30s, so drive the watchdog directly via the class attribute the base reads.
    monkeypatch.setattr(OmniVoiceSubprocessBackend, "recv_timeout_s",
                        property(lambda self: 2.0))
    b = OmniVoiceSubprocessBackend()
    try:
        # 1. A wedged generate raises (the watchdog kills the child at 2s, the
        #    pipe closes, _recv returns None -> "closed pipe").
        with pytest.raises(RuntimeError):
            b.generate("HANG")
        # 2. The child is actually dead, the thing the in-process engine cannot do.
        assert b._proc is not None
        assert b._proc.poll() is not None
        # 3. Recovery: the next generate respawns a fresh sidecar and succeeds.
        tensor = b.generate("ok")
        assert tensor.shape[1] == 24000
    finally:
        b.shutdown()


def test_mps_proxy_survives_fatal_child_exit_and_recovers(stub_sidecar, monkeypatch):
    _use_stub(monkeypatch, stub_sidecar)
    monkeypatch.setattr(
        "services.model_manager.make_room_before_generate", lambda: None,
    )
    b = OmniVoiceMPSSubprocessBackend()
    try:
        with pytest.raises(RuntimeError, match="backend is still running"):
            b.generate("CRASH")
        assert b._proc is not None
        # The child called os._exit; the parent raised the moment its pipe hit
        # EOF, which is BEFORE the OS has reaped the process. Asserting poll()
        # on the next line is a race the test happened to win on Linux and lost
        # every time on Windows. Wait for the death instead of assuming it has
        # already been observed — the claim is that the child is gone, not that
        # it is gone within one instruction.
        deadline = time.monotonic() + 5
        while b._proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert b._proc.poll() is not None, "the crashed sidecar never died"
        assert b.generate("ok").shape[1] == 24000
    finally:
        b.shutdown()


def test_desktop_timeout_kills_engine_subtree_before_late_mutation(
    stub_sidecar, monkeypatch, tmp_path
):
    marker = tmp_path / "late-engine-mutation"
    monkeypatch.setenv("OMNIVOICE_DESKTOP_CONTAINED", "1")
    drain_read, drain_write = os.pipe()
    monkeypatch.setenv("OMNIVOICE_DESKTOP_DRAIN_FD", str(drain_write))
    monkeypatch.setenv("OMNIVOICE_TIMEOUT_MARKER", str(marker))
    _use_stub(monkeypatch, stub_sidecar)
    monkeypatch.setattr(
        OmniVoiceSubprocessBackend,
        "recv_timeout_s",
        property(lambda self: 0.3),
    )
    b = OmniVoiceSubprocessBackend()
    try:
        with pytest.raises(RuntimeError):
            b.generate("HANG_CHILD")
        time.sleep(1.2)
        assert not marker.exists()
        assert b.generate("ok").shape[1] == 24000
    finally:
        b.shutdown()
        os.close(drain_write)
        os.close(drain_read)


def test_generate_does_not_deadlock_when_called_on_gpu_pool_worker(stub_sidecar, monkeypatch):
    # Regression: /v1/audio/speech and /generate dispatch backend.generate() via
    # run_on_gpu_pool_guarded, i.e. ON a gpu-pool worker. generate() must NOT
    # acquire a second slot from the same 1-worker pool (self-deadlock on MPS):
    # before the fix, the inner pool.submit queued behind this very job and
    # slot_future.result(timeout=10) raised before the sidecar ever spawned.
    _use_stub(monkeypatch, stub_sidecar)
    from services.model_manager import _get_gpu_pool
    b = OmniVoiceSubprocessBackend()
    pool = _get_gpu_pool()
    try:
        # Mirror run_on_gpu_pool_guarded: run generate() on a pool worker thread.
        fut = pool.submit(lambda: b.generate("on-pool"))
        tensor = fut.result(timeout=30)  # pre-fix: raised ~10s slot timeout
        assert tensor.shape[1] == 24000
    finally:
        b.shutdown()


def test_sidecar_traceback_is_preserved_in_backend_log(stub_sidecar, monkeypatch, caplog):
    _use_stub(monkeypatch, stub_sidecar)
    b = OmniVoiceSubprocessBackend()
    try:
        with caplog.at_level("ERROR"), pytest.raises(
            RuntimeError, match="sidecar synthesize error: bad model"
        ):
            b.generate("ERROR")
        assert "Traceback: useful child frame" in caplog.text
    finally:
        b.shutdown()


def test_cached_model_load_emits_periodic_heartbeats(monkeypatch):
    """A slow cached MPS load has no HF progress events but is still alive."""
    from engines.omnivoice_subprocess import main as sidecar
    from services import model_manager
    from utils import hf_progress

    frames = []

    class FakeTorch:
        float16 = object()

    class FakeOmniVoice:
        @classmethod
        def from_pretrained(cls, *_args, **_kwargs):
            time.sleep(0.06)
            return object()

    monkeypatch.setattr(sidecar, "_model", None)
    monkeypatch.setattr(sidecar, "_LOAD_HEARTBEAT_S", 0.01)
    monkeypatch.setattr(sidecar, "_send", lambda _stream, frame: frames.append(frame))
    monkeypatch.setattr(model_manager, "_lazy_torch", lambda: FakeTorch())
    monkeypatch.setattr(model_manager, "_lazy_omnivoice", lambda: FakeOmniVoice)
    monkeypatch.setattr(model_manager, "resolve_omnivoice_checkpoint", lambda: "cached")
    monkeypatch.setattr(model_manager, "get_best_device", lambda: "mps")
    monkeypatch.setattr(model_manager, "should_preload_tts_asr", lambda: False)
    monkeypatch.setattr(hf_progress, "register_listener", lambda _listener: 1)
    monkeypatch.setattr(hf_progress, "unregister_listener", lambda _listener_id: None)

    sidecar._load_model(object())

    loading = [frame for frame in frames if frame.get("stage") == "loading_model"]
    assert loading[0]["percent"] == 0
    assert loading[-1]["percent"] == 100
    assert len(loading) >= 3, "cached model load went silent between 0% and 100%"


def test_load_heartbeat_never_reports_less_after_completion(monkeypatch):
    """Heartbeats after the 100% frame report 100, and every load frame is
    built and sent under the progress lock, so a stale snapshot cannot be
    sent after completion (flaky on Windows CI before)."""
    import threading

    from engines.omnivoice_subprocess import main as sidecar
    from services import model_manager
    from utils import hf_progress

    frames = []
    completed = threading.Event()
    late_heartbeat = threading.Event()

    class FakeTorch:
        float16 = object()

    class FakeOmniVoice:
        @classmethod
        def from_pretrained(cls, *_args, **_kwargs):
            return object()

    def send(_stream, frame):
        if frame.get("stage") == "loading_model":
            assert sidecar._PROGRESS_LOCK.locked(), "progress frame sent outside the lock"
        frames.append(frame)
        if frame.get("percent") == 100 and not completed.is_set():
            completed.set()
        elif completed.is_set():
            late_heartbeat.set()

    construct = sidecar._construct_model

    def construct_then_wait(stdout, progress):
        model = construct(stdout, progress)
        # Keep the heartbeat context open until one fires after completion.
        assert late_heartbeat.wait(5), "no heartbeat fired after completion"
        return model

    monkeypatch.setattr(sidecar, "_model", None)
    monkeypatch.setattr(sidecar, "_LOAD_HEARTBEAT_S", 0.01)
    monkeypatch.setattr(sidecar, "_send", send)
    monkeypatch.setattr(sidecar, "_construct_model", construct_then_wait)
    monkeypatch.setattr(model_manager, "_lazy_torch", lambda: FakeTorch())
    monkeypatch.setattr(model_manager, "_lazy_omnivoice", lambda: FakeOmniVoice)
    monkeypatch.setattr(model_manager, "resolve_omnivoice_checkpoint", lambda: "cached")
    monkeypatch.setattr(model_manager, "get_best_device", lambda: "mps")
    monkeypatch.setattr(model_manager, "should_preload_tts_asr", lambda: False)
    monkeypatch.setattr(hf_progress, "register_listener", lambda _listener: 1)
    monkeypatch.setattr(hf_progress, "unregister_listener", lambda _listener_id: None)

    sidecar._load_model(object())

    loading = [frame["percent"] for frame in frames if frame.get("stage") == "loading_model"]
    done = loading.index(100)
    assert len(loading) > done + 1
    assert all(percent == 100 for percent in loading[done:])


def test_sidecar_forwards_native_controls_and_applies_seed(monkeypatch):
    import torch
    from engines.omnivoice_subprocess import main as sidecar

    calls = []
    seeds = []
    frames = []

    class FakeModel:
        sampling_rate = 24000

        def generate(self, **kwargs):
            calls.append(kwargs)
            return [torch.zeros(1, 16)]

    monkeypatch.setattr(sidecar, "_load_model", lambda _stdout: FakeModel())
    monkeypatch.setattr(sidecar, "_send", lambda _stdout, frame: frames.append(frame))
    real_manual_seed = torch.manual_seed
    monkeypatch.setattr(
        torch, "manual_seed", lambda seed: (seeds.append(seed), real_manual_seed(seed))[1],
    )

    sidecar._handle_synthesize({
        "text": "hello",
        "seed": 123,
        "t_shift": 0.4,
        "layer_penalty_factor": 0.2,
        "position_temperature": 0.7,
        "class_temperature": 0.8,
        "audio_chunk_duration": 10,
        "audio_chunk_threshold": 0.6,
    }, object())

    assert seeds == [123]
    assert calls == [{
        "text": "hello",
        "ref_audio": None,
        "ref_text": None,
        "t_shift": 0.4,
        "layer_penalty_factor": 0.2,
        "position_temperature": 0.7,
        "class_temperature": 0.8,
        "audio_chunk_duration": 10,
        "audio_chunk_threshold": 0.6,
    }]
    assert frames[-1]["op"] == "audio"


def test_generation_proxy_forwards_native_controls_and_seed():
    import torch
    from api.routers.generation import _run_backend_inference

    calls = []

    class Proxy:
        id = "omnivoice"
        display_name = "OmniVoice"
        sample_rate = 24000
        applies_own_mastering = True
        supports_native_omnivoice_controls = True

        def generate(self, text, **kwargs):
            calls.append((text, kwargs))
            return torch.zeros(1, 240)

    _run_backend_inference(
        Proxy(), "hello", "en", None, None, None, None,
        16, 2.0, 1.0, False, False, 321,
        t_shift=0.4, layer_penalty_factor=0.2,
        position_temperature=0.7, class_temperature=0.8,
    )

    assert calls == [("hello", {
        "duration": None,
        "language": "en",
        "ref_audio": None,
        "ref_text": None,
        "instruct": None,
        "num_step": 16,
        "guidance_scale": 2.0,
        "speed": 1.0,
        "denoise": False,
        "postprocess_output": False,
        "t_shift": 0.4,
        "layer_penalty_factor": 0.2,
        "position_temperature": 0.7,
        "class_temperature": 0.8,
        "seed": 321,
    })]


def test_timeout_reaps_captured_process_before_recv_returns(monkeypatch):
    import threading

    class Process:
        def __init__(self):
            self.killed = threading.Event()
            self.reaped = False
            self.wait_entered = threading.Event()
            self.release_wait = threading.Event()

        def kill(self):
            self.killed.set()  # EOF may arrive before the process is reaped.

        def wait(self, timeout):
            assert timeout is not None
            self.wait_entered.set()
            assert self.release_wait.wait(2)
            self.reaped = True
            return -9

    proc = Process()
    backend = OmniVoiceSubprocessBackend()
    backend._proc = proc

    def recv():
        assert proc.killed.wait(2)
        return None

    monkeypatch.setattr(backend, '_recv', recv)
    returned = threading.Event()
    results = []

    def receive():
        results.append(backend._recv_with_timeout(0.01))
        returned.set()

    reader = threading.Thread(target=receive)
    reader.start()
    try:
        assert proc.wait_entered.wait(2)
        assert not returned.wait(0.05), "EOF must not release the caller before process cleanup"
    finally:
        proc.release_wait.set()
        reader.join(2)
        backend._proc = None
    assert not reader.is_alive()
    assert returned.is_set()
    assert results == [None]
    assert proc.reaped


def test_timeout_never_kills_a_replacement_process(monkeypatch):
    from unittest.mock import Mock
    import services.subprocess_backend as module

    class ManualTimer:
        def __init__(self, _timeout, callback, args=()):
            self.callback = lambda: callback(*args)
            self.daemon = False

        def start(self):
            pass

        def cancel(self):
            pass

        def join(self):
            pass

    timers = []
    def timer(*args, **kwargs):
        result = ManualTimer(*args, **kwargs)
        timers.append(result)
        return result

    monkeypatch.setattr(module.threading, 'Timer', timer)
    backend = OmniVoiceSubprocessBackend()
    original, replacement = Mock(), Mock()
    backend._proc = original

    def recv():
        backend._proc = replacement
        timers[0].callback()
        return None

    monkeypatch.setattr(backend, '_recv', recv)
    try:
        backend._recv_with_timeout(1)
        original.kill.assert_called_once()
        replacement.kill.assert_not_called()
    finally:
        backend._proc = None


@pytest.mark.parametrize("failure", ["wait", "kill"])
def test_timeout_quarantine_blocks_reuse_and_retains_cleanup_handle(failure):
    class StuckProcess:
        stdin = None
        def __init__(self):
            self.exited = False
            self.kill_calls = 0
        def poll(self):
            return 0 if self.exited else None
        def kill(self):
            self.kill_calls += 1
            if failure == "kill" and not self.exited:
                raise PermissionError("kill failed")
        def terminate(self):
            pass
        def wait(self, timeout):
            if not self.exited:
                raise subprocess.TimeoutExpired("stuck-sidecar", timeout)
            return 0

    backend = OmniVoiceSubprocessBackend()
    proc = StuckProcess()
    backend._proc = proc
    try:
        backend._timeout_kill(proc)
        with pytest.raises(RuntimeError, match="still stopping"):
            backend._spawn()
        backend.shutdown()
        # Even after shutdown clears the current slot, ownership survives;
        # retry must not silently start a second process next to this one.
        before = proc.kill_calls
        with pytest.raises(RuntimeError, match="still stopping"):
            backend._spawn()
        assert proc.kill_calls > before
    finally:
        proc.exited = True
        backend.shutdown()


def test_timeout_quarantine_does_not_clear_or_kill_replacement():
    from unittest.mock import Mock
    backend = OmniVoiceSubprocessBackend()
    original = Mock()
    original.wait.side_effect = subprocess.TimeoutExpired("old-sidecar", 2)
    replacement = Mock()
    replacement.poll.return_value = None
    backend._proc = replacement
    try:
        backend._timeout_kill(original)
        with pytest.raises(RuntimeError, match="still stopping"):
            backend._spawn()
        assert backend._proc is replacement
        replacement.kill.assert_not_called()
        # Once the captured owner is reaped, reuse of the healthy replacement
        # is allowed without starting or terminating another process.
        original.wait.side_effect = None
        original.wait.return_value = 0
        backend._spawn()
        assert backend._proc is replacement
        replacement.kill.assert_not_called()
    finally:
        original.wait.side_effect = None
        backend._proc = None
        backend.shutdown()


def test_model_proof_belongs_to_the_process_that_spoke(monkeypatch, stub_sidecar):
    """A restarted sidecar may load other files, so an old proof must not outlive it."""
    _use_stub(monkeypatch, stub_sidecar)
    backend = OmniVoiceSubprocessBackend()
    try:
        assert backend.loaded_model_proof() is None
        backend.generate("PROOF please")
        assert backend.loaded_model_proof() == {"folder": "/m", "digest": "d"}
        backend.generate("no proof in this reply")
        assert backend.loaded_model_proof() == {}
        earlier = backend.last_model_proof
        backend.generate("PROOF again")
        backend.shutdown()
        # Speech made since then keeps its proof; older speech says nothing
        # about what the next process will load.
        assert backend.loaded_model_proof(earlier) == {"folder": "/m", "digest": "d"}
        assert backend.loaded_model_proof(backend.last_model_proof) is None
    finally:
        backend.shutdown()


def test_model_proof_is_recorded_before_the_next_request_can_start(monkeypatch, stub_sidecar):
    """Outside the lock, a delayed older reply could replace a newer proof."""
    held = []

    class Watched(OmniVoiceSubprocessBackend):
        def __setattr__(self, name, value):
            if name == "last_model_proof" and value is not None:
                held.append(self._lock.locked())
            super().__setattr__(name, value)

    _use_stub(monkeypatch, stub_sidecar)
    backend = Watched()
    try:
        backend.generate("PROOF please")
        assert held == [True]
    finally:
        backend.shutdown()


@pytest.mark.parametrize("changed_while_loading", [False, True])
def test_sidecar_names_the_files_it_loaded(monkeypatch, tmp_path, changed_while_loading):
    import contextlib
    import io
    import types

    from core.model_fingerprint import fingerprint_digest, tree_fingerprint
    from engines.omnivoice_subprocess import main as sidecar
    from services import model_manager, omnivoice_checkpoint

    (tmp_path / "audio_tokenizer").mkdir()
    weights = tmp_path / "model.safetensors"
    weights.write_bytes(b"weights")

    class Model:
        sampling_rate = 24000

        @classmethod
        def from_pretrained(cls, *_a, **_kw):
            if changed_while_loading:
                weights.write_bytes(b"replaced during the load")
            return cls()

        def generate(self, **_kw):
            return [None]

    sent = []
    monkeypatch.setattr(sidecar, "_model", None)
    monkeypatch.setattr(sidecar, "_loaded_proof", {})
    monkeypatch.setattr(sidecar, "_send", lambda _stream, frame: sent.append(frame))
    monkeypatch.setattr(sidecar, "_prefetch_weights", lambda *_: None)
    monkeypatch.setattr(sidecar, "_skip_unused_heavy_imports", contextlib.nullcontext)
    monkeypatch.setattr(sidecar, "_tensor_to_pcm_b64", lambda *_: ("", 24000, 0))
    monkeypatch.setattr(model_manager, "_lazy_omnivoice", lambda: Model)
    monkeypatch.setattr(model_manager, "_lazy_torch", lambda: types.SimpleNamespace(float32=0, float16=0, bfloat16=0))
    monkeypatch.setattr(model_manager, "get_best_device", lambda: "cpu")
    monkeypatch.setattr(model_manager, "should_preload_tts_asr", lambda: False)
    monkeypatch.setattr(model_manager, "resolve_omnivoice_checkpoint", lambda: str(tmp_path))
    monkeypatch.setattr(omnivoice_checkpoint, "omnivoice_asr_pin_kwargs", dict)

    sidecar._handle_synthesize({"text": "hello"}, io.BytesIO())

    folder = os.path.realpath(tmp_path)
    expected = {} if changed_while_loading else {
        "folder": folder, "digest": fingerprint_digest(tree_fingerprint(folder)),
    }
    assert sent[-1]["op"] == "audio" and sent[-1]["model_proof"] == expected


# ── MPS graph memory (#5120) ───────────────────────────────────────────────

_GIB = 1024 ** 3


def _fake_mps(*, driver, tensor, recommended, reusable=0.0, available=True):
    """A torch stand-in with Metal memory figures in GiB."""
    from types import SimpleNamespace as NS

    state = {"driver": driver * _GIB}

    def empty_cache():
        state["driver"] -= reusable * _GIB

    return NS(
        backends=NS(mps=NS(is_available=lambda: available)),
        mps=NS(
            driver_allocated_memory=lambda: state["driver"],
            current_allocated_memory=lambda: tensor * _GIB,
            recommended_max_memory=lambda: recommended * _GIB,
            empty_cache=empty_cache,
        ),
    )


@pytest.mark.parametrize(
    ("figures", "replace"),
    [
        (dict(driver=5.0, tensor=3.2, recommended=11.8), False),  # 16 GB Mac, early on
        (dict(driver=9.0, tensor=3.2, recommended=11.8), True),   # 16 GB Mac, full
        (dict(driver=4.5, tensor=3.2, recommended=5.3), False),   # 8 GB Mac, early on
        (dict(driver=5.5, tensor=3.2, recommended=5.3), True),    # 8 GB Mac, full
        (dict(driver=9.0, tensor=8.0, recommended=11.8), False),  # large tensors are not growth
        (dict(driver=9.0, tensor=3.2, recommended=11.8, reusable=4.0), False),  # only reusable buffers
        (dict(driver=9.0, tensor=3.2, recommended=11.8, available=False), False),  # not MPS
    ],
)
def test_only_unreleasable_mps_memory_asks_for_a_new_process(monkeypatch, figures, replace):
    from engines.omnivoice_subprocess import main as sidecar

    monkeypatch.delenv("OMNIVOICE_MPS_RESTART_FRACTION", raising=False)
    monkeypatch.setitem(sys.modules, "torch", _fake_mps(**figures))
    assert bool(sidecar._mps_memory_to_reclaim()) is replace


@pytest.mark.parametrize(("value", "replace"), [("0", False), ("0.9", False), ("0.1", True), ("nan", True), ("x", True)])
def test_mps_restart_fraction_override(monkeypatch, value, replace):
    from engines.omnivoice_subprocess import main as sidecar

    monkeypatch.setenv("OMNIVOICE_MPS_RESTART_FRACTION", value)
    monkeypatch.setitem(sys.modules, "torch", _fake_mps(driver=9.0, tensor=3.2, recommended=11.8))
    assert bool(sidecar._mps_memory_to_reclaim()) is replace


@pytest.fixture
def growing_mps_backend(tmp_path, monkeypatch):
    """The real child dispatcher over a model whose Metal memory only grows.

    Each reply is one sample holding the seed, and the child logs what it was
    asked, so a test can compare passages across processes.
    """
    from engines.omnivoice_subprocess import main as sidecar

    log = tmp_path / "requests.jsonl"
    script = tmp_path / "growing_child.py"
    script.write_text(
        "import base64, importlib.util, json, os, struct, sys, types\n"
        "NS = types.SimpleNamespace; GIB = 1024 ** 3; state = {'driver': 3.2, 'seed': 0}\n"
        "sys.modules['torch'] = NS(\n"
        "    manual_seed=lambda s: state.update(seed=s), cuda=NS(is_available=lambda: False),\n"
        "    backends=NS(mps=NS(is_available=lambda: True)),\n"
        "    mps=NS(driver_allocated_memory=lambda: state['driver'] * GIB,\n"
        "           current_allocated_memory=lambda: 3.2 * GIB, empty_cache=lambda: None,\n"
        "           recommended_max_memory=lambda: 11.8 * GIB))\n"
        f"spec = importlib.util.spec_from_file_location('child', {str(Path(sidecar.__file__).resolve())!r})\n"
        "child = importlib.util.module_from_spec(spec); spec.loader.exec_module(child)\n"
        "def generate(**kw):\n"
        "    if kw['text'] == 'OOM': state['driver'] = 21\n"
        "    state['driver'] += 1\n"
        "    if state['driver'] > 20: raise RuntimeError('MPS backend out of memory')\n"
        f"    with open({str(log)!r}, 'a') as f:\n"
        "        f.write(json.dumps({**kw, 'seed': state['seed'], 'pid': os.getpid()}) + '\\n')\n"
        "    return [state['seed']]\n"
        "child._load_model = lambda _: NS(generate=generate, sampling_rate=24000)\n"
        "child._tensor_to_pcm_b64 = lambda audio, *_: (base64.b64encode(struct.pack('<f', audio)).decode(), 24000, 1)\n"
        "sys.exit(child.main())\n"
    )
    _use_stub(monkeypatch, script)
    monkeypatch.setattr("services.model_manager.make_room_before_generate", lambda: None)
    monkeypatch.setattr("services.reference_wav.sidecar_reference_wav", lambda path, lease=None: path)
    monkeypatch.setattr(OmniVoiceMPSSubprocessBackend, "_validate_generate_authorization", lambda self: None)
    monkeypatch.delenv("OMNIVOICE_MPS_RESTART_FRACTION", raising=False)
    b = OmniVoiceMPSSubprocessBackend()
    yield b, lambda: [json.loads(line) for line in log.read_text().splitlines()]
    b.shutdown()


def test_long_narration_outlives_mps_graph_memory(growing_mps_backend):
    b, requests = growing_mps_backend
    for i in range(60):
        audio = b.generate(f"passage {i}", ref_audio="voice.wav", ref_text="Hello.", seed=100 + i)
        assert audio.item() == 100 + i
    seen = requests()
    # Every passage was spoken once, in order, in the same voice and with its seed.
    assert [r["text"] for r in seen] == [f"passage {i}" for i in range(60)]
    assert [r["seed"] for r in seen] == [100 + i for i in range(60)]
    assert {(r["ref_audio"], r["ref_text"]) for r in seen} == {("voice.wav", "Hello.")}
    assert len({r["pid"] for r in seen}) > 5


def test_full_mps_process_is_replaced_only_when_the_next_passage_starts(growing_mps_backend):
    b, requests = growing_mps_backend
    while b._replace_proc is None:
        b.generate("passage", seed=1)
    full = b._proc
    assert full.poll() is None, "the process must not be stopped with the passage that filled it"
    b.generate("next", seed=1)
    assert b._proc is not full and full.poll() is not None
    assert b._replace_proc is None
    pids = [r["pid"] for r in requests()]
    assert len(set(pids[:-1])) == 1 and pids[-1] != pids[0]


def test_passage_after_mps_out_of_memory_starts_in_a_fresh_process(growing_mps_backend):
    b, requests = growing_mps_backend
    with pytest.raises(RuntimeError, match="MPS backend out of memory"):
        b.generate("OOM", seed=1)
    full = b._proc
    assert b.generate("next", seed=2).item() == 2
    assert b._proc is not full
    assert [r["text"] for r in requests()] == ["next"]  # the failed passage is not retried
