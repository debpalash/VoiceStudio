"""POST /convert — Studio's speech-to-speech voice changer.

Contract under test (all engine/ASR layers stubbed — no GPU, no weights):
  * happy path: source clip → active-ASR transcript (word_timestamps=False)
    → TTS conditioned on the chosen profile's reference audio → saved take
    returned as ``{audio_url, text, duration_s}`` with a 'convert' history row;
  * a missing profile is a strict 404 (unlike /generate's silent skip);
  * an empty transcript is a 422 — nothing to convert;
  * a clone-less active engine is refused with the actionable 400 from
    ``resolve_generation_backend(require_cloning=True)``;
  * a TTS-only install (no ASR weights) answers the typed 409 download CTA;
  * duration match: the atempo ratio is clamped to one ffmpeg stage
    ([0.5, 2.0]) and lands on the ffmpeg argv; the toggle is honored;
  * the router is registered on the app (a real request routes, and the
    committed route snapshot carries POST /convert).
"""
import asyncio
import contextlib
import io
import importlib
import os
import re
import tempfile
import uuid

import pytest
import torch
from fastapi import HTTPException

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")


def _tts_mod():
    return importlib.import_module("services.tts_backend")


def _vc_mod():
    return importlib.import_module("api.routers.voice_convert")


def _make_fake_engine(engine_id, *, cloning=True):
    class _FakeEngine(_tts_mod().TTSBackend):
        id = engine_id
        display_name = f"Fake Convert Engine ({engine_id})"
        applies_own_mastering = False
        gpu_compat = ("cpu",)
        supports_cloning = cloning
        calls: list = []

        @property
        def sample_rate(self) -> int:
            return 24000

        @property
        def supported_languages(self) -> list[str]:
            return ["multi"]

        @classmethod
        def is_available(cls):
            return True, "ready"

        def generate(self, text, **kw) -> torch.Tensor:
            type(self).calls.append((text, kw))
            return torch.zeros(1, 24000)  # 1 s of silence

    return _FakeEngine


class _FakeASR:
    id = "fake-asr"

    def __init__(self, result):
        self.result = result
        self.calls: list = []

    def transcribe(self, audio_path, *, word_timestamps=True):
        self.calls.append({"audio_path": audio_path, "word_timestamps": word_timestamps})
        return self.result


class _LangASR(_FakeASR):
    """ASR whose ``transcribe`` accepts a language pin (like MLX/faster-whisper)."""

    def transcribe(self, audio_path, *, word_timestamps=True, language=None):
        self.calls.append({"audio_path": audio_path, "word_timestamps": word_timestamps,
                           "language": language})
        return self.result


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    from main import app

    return TestClient(app, client=("127.0.0.1", 50000))


@pytest.fixture()
def _init_db():
    from core.db import init_db

    init_db()


def _delete_profile_and_takes(pid):
    """Fixture teardown: remove the profile, its history rows AND their WAVs —
    a leaked take in OUTPUTS_DIR would bleed into later tests."""
    from core.config import OUTPUTS_DIR
    from core.db import db_conn

    with db_conn() as conn:
        takes = [
            row["audio_path"]
            for row in conn.execute(
                "SELECT audio_path FROM generation_history WHERE profile_id=?", (pid,)
            ).fetchall()
        ]
        conn.execute("DELETE FROM generation_history WHERE profile_id=?", (pid,))
        conn.execute("DELETE FROM voice_profiles WHERE id=?", (pid,))
    for name in takes:
        if name:
            with contextlib.suppress(OSError):
                os.remove(os.path.join(OUTPUTS_DIR, os.path.basename(name)))


@pytest.fixture()
def clone_profile(_init_db):
    from core.db import db_conn

    pid = f"vp-conv-{uuid.uuid4().hex[:8]}"
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO voice_profiles (id, name, kind, ref_audio_path, ref_text, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (pid, "Convert Target", "clone", "convert-ref.wav", "reference words", 0.0),
        )
    yield pid
    _delete_profile_and_takes(pid)


@pytest.fixture()
def transcriptless_profile(_init_db):
    """Clone profile with a reference clip but NO stored transcript — the shape
    POST /profiles produces when the user doesn't type one (#1032)."""
    from core.db import db_conn

    pid = f"vp-convt-{uuid.uuid4().hex[:8]}"
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO voice_profiles (id, name, kind, ref_audio_path, ref_text, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (pid, "Blank Transcript", "clone", "convert-ref.wav", "", 0.0),
        )
    yield pid
    _delete_profile_and_takes(pid)


def _wire_stubs(monkeypatch, *, engine_cls, asr):
    """Point the active engine + ASR seams at the fakes (no weights load)."""
    import services.asr_backend as ab

    monkeypatch.setitem(_tts_mod()._REGISTRY, engine_cls.id, engine_cls)
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", engine_cls.id)
    monkeypatch.setattr(ab, "asr_model_missing_error", lambda **kw: None)
    monkeypatch.setattr(ab, "load_active_asr_backend", lambda **kw: asr)


def _post_convert(client, pid, **extra):
    data = {"profile_id": pid}
    data.update(extra)
    return client.post(
        "/convert",
        data=data,
        files={"audio": ("source.wav", b"RIFF-fake-wav-bytes", "audio/wav")},
    )


# ── The route ───────────────────────────────────────────────────────────────


def test_convert_native_voice_uses_full_description(client, monkeypatch, _init_db):
    """Converting with VoxCPM2 preserves a saved profile's free-form prose."""
    import json
    from core.db import db_conn

    fake = _make_fake_engine(f"native-conv-{uuid.uuid4().hex[:6]}")
    fake.instruct_vocabulary = "freeform"
    asr = _FakeASR({"text": "Hello from a designed voice", "segments": []})
    _wire_stubs(monkeypatch, engine_cls=fake, asr=asr)
    pid = f"native-conv-{uuid.uuid4().hex[:8]}"
    desc = "A warm, breathy adult voice speaking with a soft Japanese accent."
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO voice_profiles "
            "(id, name, kind, instruct, vd_states, design_recipe, created_at) "
            "VALUES (?, 'Native design', 'design', 'female', ?, ?, 0)",
            (pid, json.dumps({"Gender": "female"}), json.dumps({
                "description": desc, "picks": {"Pitch": "low pitch"},
                "engine": fake.id,
            })),
        )
    try:
        res = _post_convert(client, pid, match_duration="0")
        assert res.status_code == 200, res.text
        assert fake.calls[0][1]["instruct"] == desc + ", low pitch"
    finally:
        _delete_profile_and_takes(pid)


def test_convert_happy_path(client, monkeypatch, clone_profile):
    """ASR text → TTS with the profile's reference clip → saved take with a
    'convert' history row, answered as {audio_url, text, duration_s}."""
    from core.config import VOICES_DIR
    from core.db import db_conn

    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    asr = _FakeASR({"text": "hello there world", "segments": [
        {"start": 0.0, "end": 1.5, "text": "hello there world"},
    ]})
    _wire_stubs(monkeypatch, engine_cls=fake, asr=asr)

    res = _post_convert(client, clone_profile, match_duration="0")
    assert res.status_code == 200, res.text
    body = res.json()

    assert re.fullmatch(r"/audio/[0-9a-f-]{8}\.wav", body["audio_url"])
    assert "hello there world" in body["text"].lower()
    assert body["duration_s"] == pytest.approx(1.0, abs=0.05)

    # ASR ran on the upload without word timestamps (the text is all we need).
    assert asr.calls and asr.calls[0]["word_timestamps"] is False

    # TTS was conditioned on the PROFILE's reference clip + stored transcript.
    assert len(fake.calls) == 1
    gen_text, gen_kwargs = fake.calls[0]
    assert "hello there world" in gen_text.lower()
    assert gen_kwargs["ref_audio"] == os.path.join(VOICES_DIR, "convert-ref.wav")
    assert gen_kwargs["ref_text"] == "reference words"

    # The take exists on disk and its history row is a 'convert'.
    from core.config import OUTPUTS_DIR
    take = body["audio_url"].rsplit("/", 1)[-1]
    assert os.path.isfile(os.path.join(OUTPUTS_DIR, take))
    with db_conn() as conn:
        row = conn.execute(
            "SELECT mode, profile_id FROM generation_history WHERE id=?",
            (body["id"],),
        ).fetchone()
    assert row["mode"] == "convert"
    assert row["profile_id"] == clone_profile


def test_convert_rejects_an_unavailable_runtime_profile(
    client, monkeypatch, clone_profile,
):
    base = _make_fake_engine(f"fake-unavailable-{uuid.uuid4().hex[:6]}")

    class UnavailableRuntime(base):
        @classmethod
        def runtime_compute_profile(cls, caps):
            return {
                "gpu_compat": ("cpu",),
                "min_vram_gb": 0.0,
                "effective_device": "cpu",
                "routing_status": "unavailable",
                "routing_reason": "configured native device is unavailable",
                "runtime_hardware_family": None,
                "runtime_vram_gb": None,
            }

    asr = _FakeASR({"text": "hello there"})
    _wire_stubs(monkeypatch, engine_cls=UnavailableRuntime, asr=asr)
    backend = UnavailableRuntime()

    async def resolve_backend(**_kwargs):
        return backend

    monkeypatch.setattr(
        _tts_mod(), "resolve_generation_backend", resolve_backend,
    )

    async def transcribe_source(*_args, **_kwargs):
        return {"text": "hello there", "segments": []}

    monkeypatch.setattr(_vc_mod(), "_transcribe_source", transcribe_source)

    res = _post_convert(client, clone_profile, match_duration="0")

    assert res.status_code == 400
    assert res.json()["detail"] == "configured native device is unavailable"
    assert UnavailableRuntime.calls == []


def test_convert_transcribes_blank_profile_reference_and_persists(
    client, monkeypatch, transcriptless_profile,
):
    """/generate parity (#308/#1032): a clone profile with a blank stored
    transcript gets its reference clip transcribed (best-effort) before TTS,
    the engine sees that transcript instead of None, and it's cached onto the
    profile row so it runs once, not per convert."""
    import services.asr_backend as ab
    from core.db import db_conn

    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    asr = _FakeASR({"text": "hello there"})
    _wire_stubs(monkeypatch, engine_cls=fake, asr=asr)

    ref_calls = []

    def _counting_ref_transcribe(audio_path):
        ref_calls.append(audio_path)
        return "auto transcript words"

    monkeypatch.setattr(ab, "transcribe_reference", _counting_ref_transcribe)

    res = _post_convert(client, transcriptless_profile, match_duration="0")
    assert res.status_code == 200, res.text

    from core.config import VOICES_DIR
    assert ref_calls == [os.path.join(VOICES_DIR, "convert-ref.wav")]
    _, gen_kwargs = fake.calls[0]
    assert gen_kwargs["ref_text"] == "auto transcript words"
    with db_conn() as conn:
        row = conn.execute(
            "SELECT ref_text FROM voice_profiles WHERE id=?", (transcriptless_profile,)
        ).fetchone()
    assert row["ref_text"] == "auto transcript words"


def test_convert_stored_transcript_skips_reference_transcribe(
    client, monkeypatch, clone_profile,
):
    """A profile that already carries a transcript never re-runs reference ASR
    (the #1032 perf-regression class)."""
    import services.asr_backend as ab

    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    _wire_stubs(monkeypatch, engine_cls=fake, asr=_FakeASR({"text": "hello"}))

    def _boom(audio_path):
        raise AssertionError("stored transcript must short-circuit reference ASR")

    monkeypatch.setattr(ab, "transcribe_reference", _boom)

    res = _post_convert(client, clone_profile, match_duration="0")
    assert res.status_code == 200, res.text
    assert fake.calls[0][1]["ref_text"] == "reference words"


def test_convert_missing_profile_is_404(client, monkeypatch):
    """No target voice, no convert — strict 404, never a profileless render."""
    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    _wire_stubs(monkeypatch, engine_cls=fake, asr=_FakeASR({"text": "hi"}))

    res = _post_convert(client, "vp-does-not-exist")
    assert res.status_code == 404
    assert "doesn't exist" in res.json()["detail"]
    assert fake.calls == []


def test_convert_empty_transcript_is_422(client, monkeypatch, clone_profile):
    """Silence/music in, nothing recognized → 422 with guidance, no TTS run."""
    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    asr = _FakeASR({"text": "", "segments": []})
    _wire_stubs(monkeypatch, engine_cls=fake, asr=asr)

    res = _post_convert(client, clone_profile)
    assert res.status_code == 422
    assert "No speech was recognized" in res.json()["detail"]
    assert fake.calls == []


def test_convert_refuses_clone_less_engine(client, monkeypatch, clone_profile):
    """The shared require_cloning gate answers 400 with the switch-engine CTA
    before any ASR/TTS work happens."""
    fake = _make_fake_engine(f"fake-noclone-{uuid.uuid4().hex[:6]}", cloning=False)
    asr = _FakeASR({"text": "hello"})
    _wire_stubs(monkeypatch, engine_cls=fake, asr=asr)

    res = _post_convert(client, clone_profile)
    assert res.status_code == 400
    assert "doesn't support voice cloning" in res.json()["detail"]
    assert asr.calls == []
    assert fake.calls == []


def test_convert_asr_missing_is_typed_409(client, monkeypatch, clone_profile):
    """TTS-only install: the same typed asr_model_missing 409 (+ download CTA
    payload) every other ASR consumer answers — never a silent download."""
    import services.asr_backend as ab

    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    _wire_stubs(monkeypatch, engine_cls=fake, asr=_FakeASR({"text": "hi"}))
    payload = {
        "error": "asr_model_missing",
        "missing_repo_id": "org/some-whisper",
        "recommended": {"repo_id": "org/some-whisper", "label": "Whisper", "size_gb": 1.5},
    }
    monkeypatch.setattr(ab, "asr_model_missing_error", lambda **kw: payload)

    res = _post_convert(client, clone_profile)
    assert res.status_code == 409
    detail = res.json()["detail"]
    assert detail["error"] == "asr_model_missing"
    assert detail["recommended"]["repo_id"] == "org/some-whisper"
    assert fake.calls == []


def test_convert_rejects_oversized_upload_before_engine_work(
    client, monkeypatch, clone_profile,
):
    """The bounded copy returns 413 before loading ASR or TTS."""
    vc = _vc_mod()
    monkeypatch.setattr(vc, "_MAX_SOURCE_AUDIO_BYTES", 8)

    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    asr = _FakeASR({"text": "should not run"})
    _wire_stubs(monkeypatch, engine_cls=fake, asr=asr)

    res = _post_convert(client, clone_profile)
    assert res.status_code == 413
    assert "maximum 64 MB" in res.json()["detail"]
    assert asr.calls == []
    assert fake.calls == []


def test_source_upload_is_read_in_bounded_chunks(monkeypatch):
    """The upload reader never requests or retains the complete body."""
    vc = _vc_mod()
    monkeypatch.setattr(vc, "_MAX_SOURCE_AUDIO_BYTES", 8)
    monkeypatch.setattr(vc, "_UPLOAD_CHUNK_BYTES", 4)

    class _Upload:
        def __init__(self):
            self.source = io.BytesIO(b"123456789")
            self.read_sizes = []

        async def read(self, size):
            self.read_sizes.append(size)
            return self.source.read(size)

    upload = _Upload()
    destination = io.BytesIO()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(vc._copy_source_upload(upload, destination))

    assert exc.value.status_code == 413
    assert upload.read_sizes == [4, 4, 4]
    assert destination.getvalue() == b"12345678"


def test_convert_timeout_defers_source_cleanup_until_asr_worker_drains(monkeypatch):
    """The request may finish while native ASR still reads its source file."""
    import services.asr_backend as ab
    from api.routers.generation import _TempReferenceLease

    vc = _vc_mod()
    monkeypatch.setattr(ab, "asr_model_missing_error", lambda **kw: None)
    release_worker = None

    async def _timeout(_pool, _fn, **kwargs):
        nonlocal release_worker
        release_worker = kwargs["on_abandon"]
        raise ab.ASRTimeoutError("timed out")

    monkeypatch.setattr(ab, "run_transcribe_guarded", _timeout)
    source = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
    source.close()
    lease = _TempReferenceLease(source.name)

    try:
        with pytest.raises(HTTPException) as exc:
            asyncio.run(vc._transcribe_source(source.name, source_lease=lease))
        assert exc.value.status_code == 504
        lease.finish_request()
        assert os.path.exists(source.name)

        assert release_worker is not None
        release_worker()
        assert not os.path.exists(source.name)
    finally:
        with contextlib.suppress(OSError):
            os.remove(source.name)


def test_convert_match_duration_toggle(client, monkeypatch, clone_profile):
    """match_duration defaults ON (stretch invoked with the source duration);
    '0' skips the stretch entirely."""
    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    asr = _FakeASR({"text": "hello", "segments": [{"start": 0.0, "end": 2.5, "text": "hello"}]})
    _wire_stubs(monkeypatch, engine_cls=fake, asr=asr)

    import services.ffmpeg_utils as ff
    async def _no_probe(path, *, allowed_root):
        return None  # force the ASR-segment fallback for the source duration
    monkeypatch.setattr(ff, "probe_duration", _no_probe)

    vc = _vc_mod()
    stretch_calls = []

    async def _fake_match(audio_tensor, sample_rate, source_duration_s):
        stretch_calls.append(source_duration_s)
        return audio_tensor

    monkeypatch.setattr(vc, "_match_source_duration", _fake_match)

    assert _post_convert(client, clone_profile).status_code == 200  # default on
    assert stretch_calls == [2.5]

    assert _post_convert(client, clone_profile, match_duration="0").status_code == 200
    assert stretch_calls == [2.5]  # unchanged — no second stretch


# ── Duration match internals (the atempo clamp + argv) ─────────────────────


def test_clamped_tempo_ratio():
    vc = _vc_mod()
    assert vc._clamped_tempo_ratio(6.0, 5.0) == pytest.approx(1.2)   # speed up
    assert vc._clamped_tempo_ratio(4.0, 5.0) == pytest.approx(0.8)   # slow down
    assert vc._clamped_tempo_ratio(10.0, 2.0) == 2.0                 # clamp high
    assert vc._clamped_tempo_ratio(1.0, 10.0) == 0.5                 # clamp low
    assert vc._clamped_tempo_ratio(5.0, 5.0) is None                 # already matched
    assert vc._clamped_tempo_ratio(5.03, 5.0) is None                # within tolerance
    assert vc._clamped_tempo_ratio(5.0, 0.0) is None                 # unusable source
    assert vc._clamped_tempo_ratio(0.0, 5.0) is None                 # unusable take


def test_match_duration_atempo_argv(monkeypatch):
    """The stretch pipes through `ffmpeg -af atempo=<clamped ratio>` — a 10 s
    take against a 2 s source clamps at 2.0, never a chained 5× chipmunk."""
    import numpy as np
    import services.ffmpeg_utils as ff

    vc = _vc_mod()
    argv_seen = []

    class _FakeProc:
        returncode = 0

        async def communicate(self, input=None):
            # 240000 samples in / clamped 2.0 → 120000 float32 samples out.
            return np.zeros(120000, dtype=np.float32).tobytes(), b""

    async def _fake_spawn(*args, **kwargs):
        argv_seen.append(list(args))
        return _FakeProc()

    monkeypatch.setattr(ff, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(ff, "spawn_subprocess", _fake_spawn)

    out = asyncio.run(
        vc._match_source_duration(torch.zeros(1, 240000), 24000, 2.0)
    )
    assert out.shape[-1] == 120000

    (argv,) = argv_seen
    af = argv[argv.index("-af") + 1]
    assert af == "atempo=2.000000"  # ONE clamped stage — no chained atempo
    assert argv[0] == "ffmpeg"


def test_match_duration_survives_ffmpeg_failure(monkeypatch):
    """A broken ffmpeg degrades to the unstretched take, never a 500."""
    import services.ffmpeg_utils as ff

    vc = _vc_mod()

    async def _boom(*args, **kwargs):
        raise RuntimeError("no ffmpeg here")

    monkeypatch.setattr(ff, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(ff, "spawn_subprocess", _boom)

    wav = torch.zeros(1, 240000)
    out = asyncio.run(vc._match_source_duration(wav, 24000, 2.0))
    assert out is wav


# ── Registration ────────────────────────────────────────────────────────────


def test_convert_router_is_registered():
    """POST /convert is on the app and pinned in the committed route snapshot
    (tests/test_api_route_inventory.py diffs the live app against it)."""
    from main import app

    routes = {
        (m, r.path)
        for r in app.routes
        if hasattr(r, "methods") and r.methods
        for m in r.methods
    }
    assert ("POST", "/convert") in routes

    snapshot = os.path.join(os.path.dirname(__file__), "fixtures", "api_routes.txt")
    with open(snapshot, encoding="utf-8") as f:
        assert "POST /convert\n" in f.read()


# ── Source language pin ─────────────────────────────────────────────────────


def test_whisper_language_maps_names_and_keeps_auto():
    from api.routers.voice_convert import _whisper_language

    assert _whisper_language("Armenian") == "hy"
    assert _whisper_language("Russian") == "ru"
    assert _whisper_language("Hindi") == "hi"
    assert _whisper_language("Bengali") == "bn"
    assert _whisper_language("Thai") == "th"
    assert _whisper_language("Burmese") == "my"
    assert _whisper_language("Klingon") is None
    assert _whisper_language("Auto") is None
    assert _whisper_language("") is None
    assert _whisper_language(None) is None
    assert _whisper_language("Standard Arabic") == "ar"


def test_convert_picker_offers_exactly_the_pinnable_languages():
    """The Convert picker enables only names the backend pins; anything else
    would silently auto-detect after an explicit choice."""
    import json
    from pathlib import Path
    from api.routers.voice_convert import _whisper_language

    root = Path(__file__).resolve().parents[1]
    picker = json.loads((root / "electron/src/shared/languages.json").read_text("utf-8"))
    pinnable = {name for name in picker if _whisper_language(name)}
    source = (
        root / "electron/src/renderer/src/features/tools/convert-languages.ts"
    ).read_text("utf-8")
    offered = set(re.findall(r"^  '([^']+)',$", source, re.M))
    assert offered == pinnable

    # LanguagePicker also enables any name sharing an ISO code with an offered
    # one; each of those must pin too.
    codes = json.loads((root / "electron/src/shared/language-codes.json").read_text("utf-8"))
    offered_codes = {codes.get(name.lower()) for name in offered} - {None}
    leaked = [n for n in picker if codes.get(n.lower()) in offered_codes and n not in pinnable]
    assert not leaked


def test_convert_pins_explicit_source_language(client, monkeypatch, clone_profile):
    """An explicit ``language`` reaches the ASR so short non-Latin clips aren't
    auto-detected as the wrong language (Armenian read as Russian)."""
    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    asr = _LangASR({"text": "hello", "segments": []})
    _wire_stubs(monkeypatch, engine_cls=fake, asr=asr)

    res = _post_convert(client, clone_profile, match_duration="0", language="Armenian")
    assert res.status_code == 200, res.text
    assert asr.calls[0]["language"] == "hy"


def test_convert_auto_language_falls_back_to_profile_language(
    client, monkeypatch, clone_profile,
):
    from core.db import db_conn

    with db_conn() as conn:
        conn.execute("UPDATE voice_profiles SET language=? WHERE id=?", ("Armenian", clone_profile))
    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    asr = _LangASR({"text": "hello", "segments": []})
    _wire_stubs(monkeypatch, engine_cls=fake, asr=asr)

    res = _post_convert(client, clone_profile, match_duration="0")
    assert res.status_code == 200, res.text
    assert asr.calls[0]["language"] == "hy"


def test_convert_language_is_not_sent_to_asr_without_support(
    client, monkeypatch, clone_profile,
):
    """Backends whose ``transcribe`` has no ``language`` option keep working."""
    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    asr = _FakeASR({"text": "hello", "segments": []})
    _wire_stubs(monkeypatch, engine_cls=fake, asr=asr)

    res = _post_convert(client, clone_profile, match_duration="0", language="Armenian")
    assert res.status_code == 200, res.text
    assert "language" not in asr.calls[0]


def test_convert_explicit_language_beats_profile_language(client, monkeypatch, clone_profile):
    """Picking Hindi on an English profile pins Hindi, not English."""
    from core.db import db_conn

    with db_conn() as conn:
        conn.execute("UPDATE voice_profiles SET language=? WHERE id=?", ("English", clone_profile))
    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    asr = _LangASR({"text": "hello", "segments": []})
    _wire_stubs(monkeypatch, engine_cls=fake, asr=asr)

    res = _post_convert(client, clone_profile, match_duration="0", language="Hindi")
    assert res.status_code == 200, res.text
    assert asr.calls[0]["language"] == "hi"


def test_convert_unsupported_pick_keeps_auto_detect(client, monkeypatch, clone_profile):
    """A language Whisper lacks is not silently swapped for the profile's."""
    from core.db import db_conn

    with db_conn() as conn:
        conn.execute("UPDATE voice_profiles SET language=? WHERE id=?", ("English", clone_profile))
    fake = _make_fake_engine(f"fake-conv-{uuid.uuid4().hex[:6]}")
    asr = _LangASR({"text": "hello", "segments": []})
    _wire_stubs(monkeypatch, engine_cls=fake, asr=asr)

    res = _post_convert(client, clone_profile, match_duration="0", language="Klingon")
    assert res.status_code == 200, res.text
    assert asr.calls[0]["language"] is None


# ── Keep my delivery (#3421): speech-to-speech, no transcript ───────────────
#
# The recording goes to an engine that declares supports_voice_conversion;
# ASR never runs. ffmpeg decode is stubbed.

import numpy as np  # noqa: E402


def _vc_engine(engine_id):
    cls = _make_fake_engine(engine_id)
    cls.supports_voice_conversion = True
    cls.max_vc_source_seconds = 10.0
    cls.vc_calls = []

    def convert_voice(self, source_audio, *, ref_audio, seed=None):
        import soundfile as sf

        audio, sr = sf.read(source_audio, dtype="float32")
        type(self).vc_calls.append((source_audio, ref_audio, len(audio) / sr))
        return torch.full((1, len(audio)), 0.1)

    cls.convert_voice = convert_voice
    return cls


@pytest.fixture()
def profile():
    from core.db import db_conn, init_db

    init_db()
    pid = f"vp-keep-{uuid.uuid4().hex[:8]}"
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO voice_profiles (id, name, kind, ref_audio_path, ref_text, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (pid, "Keep Target", "clone", "convert-ref.wav", "reference words", 0.0),
        )
    yield pid
    _delete_profile_and_takes(pid)


def _stub_decode(monkeypatch, seconds):
    import services.voice_conversion as vc

    async def decode(path, sr, *, max_s=None):
        n = int((min(seconds, max_s) if max_s else seconds) * sr)
        t = np.arange(n) / sr
        return (0.3 * np.sin(2 * np.pi * 180 * t)).astype(np.float32)

    monkeypatch.setattr(vc, "decode_mono", decode)


def _no_asr(monkeypatch):
    import services.asr_backend as ab

    def boom(**kw):
        raise AssertionError("Keep my delivery must not transcribe")

    monkeypatch.setattr(ab, "load_active_asr_backend", boom)
    monkeypatch.setattr(ab, "asr_model_missing_error", boom)


def _post(client, pid, **extra):
    return client.post(
        "/convert",
        data={"profile_id": pid, "keep_delivery": "1", **extra},
        files={"audio": ("source.wav", b"RIFF-fake-wav-bytes", "audio/wav")},
    )


def test_keep_delivery_converts_the_recording_without_asr(client, monkeypatch, profile):
    vc_cls = _vc_engine(f"vc-{uuid.uuid4().hex[:6]}")
    plain = _make_fake_engine(f"plain-{uuid.uuid4().hex[:6]}")
    monkeypatch.setitem(_tts_mod()._REGISTRY, vc_cls.id, vc_cls)
    monkeypatch.setitem(_tts_mod()._REGISTRY, plain.id, plain)
    # The active engine cannot convert; the installed one that can is used.
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", plain.id)
    _no_asr(monkeypatch)
    _stub_decode(monkeypatch, 25.0)

    r = _post(client, profile)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["engine"] == vc_cls.id and body["text"] == ""
    # 25 s split under the 10 s cap (minus margin): every piece fits, none lost.
    pieces = [c[2] for c in vc_cls.vc_calls]
    assert len(pieces) >= 3 and max(pieces) <= 8.0 + 1e-6
    assert abs(sum(pieces) - 25.0) < 0.01
    assert body["duration_s"] == pytest.approx(25.0, abs=0.05)
    assert plain.calls == []  # never re-spoken

    from core.db import db_conn
    with db_conn() as conn:
        row = conn.execute(
            "SELECT mode FROM generation_history WHERE id=?", (body["id"],)
        ).fetchone()
    assert row["mode"] == "convert"


def test_keep_delivery_prefers_the_active_engine(client, monkeypatch, profile):
    first = _vc_engine(f"vca-{uuid.uuid4().hex[:6]}")
    active = _vc_engine(f"vcb-{uuid.uuid4().hex[:6]}")
    monkeypatch.setitem(_tts_mod()._REGISTRY, first.id, first)
    monkeypatch.setitem(_tts_mod()._REGISTRY, active.id, active)
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", active.id)
    _no_asr(monkeypatch)
    _stub_decode(monkeypatch, 2.0)

    r = _post(client, profile)
    assert r.status_code == 200, r.text
    assert r.json()["engine"] == active.id
    assert first.vc_calls == []


def test_keep_delivery_without_a_conversion_engine_says_what_to_install(client, monkeypatch, profile):
    monkeypatch.setattr(_tts_mod(), "voice_conversion_engine_ids", lambda: [])
    _no_asr(monkeypatch)
    r = _post(client, profile)
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["error"] == "voice_conversion_engine_missing"
    assert "CosyVoice 3" in detail["message"]


def test_split_lands_in_the_pause_and_respects_the_cap():
    from services.voice_conversion import split_audio

    sr = 16000
    speech = lambda s: (0.3 * np.sin(2 * np.pi * 200 * np.arange(int(s * sr)) / sr)).astype(np.float32)
    # 7 s speech, 0.5 s pause, 7 s speech: a 10 s cap must cut inside the pause.
    audio = np.concatenate([speech(7.0), np.zeros(int(0.5 * sr), np.float32), speech(7.0)])
    bounds = split_audio(audio, sr, 10.0)
    assert bounds[0][0] == 0 and bounds[-1][1] == len(audio)
    assert all(b - a <= 10 * sr for a, b in bounds)
    assert all(bounds[i][1] == bounds[i + 1][0] for i in range(len(bounds) - 1))
    assert 7.0 * sr <= bounds[0][1] <= 7.5 * sr
    assert split_audio(audio[: 3 * sr], sr, 10.0) == [(0, 3 * sr)]
    assert split_audio(np.zeros(0, np.float32), sr, 10.0) == []


def test_keep_delivery_refuses_an_overlong_source(client, monkeypatch, profile):
    import services.voice_conversion as vc

    vc_cls = _vc_engine(f"vcl-{uuid.uuid4().hex[:6]}")
    monkeypatch.setitem(_tts_mod()._REGISTRY, vc_cls.id, vc_cls)
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", vc_cls.id)
    monkeypatch.setattr(vc, "MAX_SOURCE_S", 5.0)
    _no_asr(monkeypatch)
    _stub_decode(monkeypatch, 30.0)
    r = _post(client, profile)
    assert r.status_code == 422
    assert "longer than" in r.json()["detail"]
    assert vc_cls.vc_calls == []


# ── Video voice swap (#3750) ────────────────────────────────────────────────


def _swap_stubs(monkeypatch, *, separation=True, mux_ok=(True, True), mix_ok=True):
    """Stub every ffmpeg/Demucs step of the swap; record what each one saw."""
    import soundfile as sf
    import services.video_voice_swap as vs
    import services.voice_conversion as vc

    seen = {"decoded": [], "mux": [], "mixed": 0, "separated": 0}
    tone = np.zeros(24000, dtype=np.float32)

    async def extract(video, out_wav):
        sf.write(out_wav, tone, 24000)

    async def separate(track, workdir):
        seen["separated"] += 1
        if not separation:
            return None
        vocals, bed = os.path.join(workdir, "v.wav"), os.path.join(workdir, "b.wav")
        sf.write(vocals, tone, 24000)
        sf.write(bed, tone, 24000)
        return vocals, bed

    async def mix(voice, bed, out):
        seen["mixed"] += 1
        sf.write(out, tone, 24000)
        return mix_ok

    attempts = iter(mux_ok)

    async def mux(video, audio, out_path, *, compat=False):
        assert out_path != video  # the upload is only ever read
        seen["mux"].append((os.path.basename(out_path), compat))
        if not next(attempts):
            return False
        with open(out_path, "wb") as f:
            f.write(b"fake-video")
        return True

    async def decode(path, sr, *, max_s=None):
        seen["decoded"].append(os.path.basename(path))
        return (0.3 * np.sin(2 * np.pi * 180 * np.arange(sr * 2) / sr)).astype(np.float32)

    monkeypatch.setattr(vs, "extract_track", extract)
    monkeypatch.setattr(vs, "separate_vocals", separate)
    monkeypatch.setattr(vs, "mix_background", mix)
    monkeypatch.setattr(vs, "mux_video", mux)
    monkeypatch.setattr(vc, "decode_mono", decode)
    import services.ffmpeg_utils as fu
    monkeypatch.setattr(fu, "validate_media_source", lambda p: None)
    monkeypatch.setattr(fu, "require_audio_stream", lambda p: None)
    return seen


def _swap_engine(monkeypatch):
    cls = _vc_engine(f"vcv-{uuid.uuid4().hex[:6]}")
    monkeypatch.setitem(_tts_mod()._REGISTRY, cls.id, cls)
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", cls.id)
    _no_asr(monkeypatch)
    return cls


def _post_video(client, pid, name="clip.mp4"):
    return client.post(
        "/convert",
        data={"profile_id": pid},  # no keep_delivery flag: a video always swaps
        files={"audio": (name, b"not-really-video", "video/mp4")},
    )


def test_video_swap_converts_vocals_and_returns_a_video(client, monkeypatch, profile):
    cls = _swap_engine(monkeypatch)
    seen = _swap_stubs(monkeypatch)
    r = _post_video(client, profile)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["video_url"].endswith(".mp4") and body["notes"] == [] and body["message"] == ""
    assert body["audio_url"].endswith(".wav") and body["engine"] == cls.id
    assert seen["decoded"][0] == "v.wav"  # the vocals stem, not the full track
    assert seen["mixed"] == 1 and seen["mux"] == [("swapped.mp4", False)]
    # Read from OUTPUTS_DIR, not through the /audio mount: the mount binds the
    # directory main imported with, which an earlier module's config reload
    # can leave different from core.config.OUTPUTS_DIR under xdist.
    from core.config import OUTPUTS_DIR

    with open(os.path.join(OUTPUTS_DIR, os.path.basename(body["video_url"])), "rb") as f:
        assert f.read() == b"fake-video"


def test_video_swap_without_separation_converts_the_whole_track(client, monkeypatch, profile):
    _swap_engine(monkeypatch)
    seen = _swap_stubs(monkeypatch, separation=False)
    r = _post_video(client, profile)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["notes"] == ["no_separation"] and "whole soundtrack" in body["message"]
    assert body["video_url"]  # never a failure
    assert seen["decoded"][0] == "track.wav" and seen["mixed"] == 0


def test_video_swap_failed_mix_says_the_background_is_missing(client, monkeypatch, profile):
    _swap_engine(monkeypatch)
    _swap_stubs(monkeypatch, mix_ok=False)
    body = _post_video(client, profile).json()
    assert body["notes"] == ["no_background"] and "voice only" in body["message"]
    assert body["video_url"]


def test_video_swap_rejects_an_overlong_soundtrack_before_separation(client, monkeypatch, profile):
    import services.voice_conversion as vc

    _swap_engine(monkeypatch)
    seen = _swap_stubs(monkeypatch)
    monkeypatch.setattr(vc, "MAX_SOURCE_S", 0.5)  # the stub soundtrack is 1 s
    r = _post_video(client, profile)
    assert r.status_code == 422 and "longer than" in r.json()["detail"]
    assert seen["separated"] == 0 and seen["mux"] == []


def test_video_swap_keeps_only_the_newest_takes(tmp_path):
    from api.routers.voice_convert import _prune_video_swaps

    for i in range(4):
        for ext in (".wav", ".mp4"):
            p = tmp_path / f"voiceswap-{i}{ext}"
            p.write_bytes(b"x")
            os.utime(p, (1000 + i, 1000 + i))
    (tmp_path / "other.wav").write_bytes(b"x")
    _prune_video_swaps(str(tmp_path), keep=2)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "other.wav", "voiceswap-2.mp4", "voiceswap-2.wav", "voiceswap-3.mp4", "voiceswap-3.wav",
    ]


def test_video_swap_retries_with_a_compatible_mp4_remux(client, monkeypatch, profile):
    _swap_engine(monkeypatch)
    seen = _swap_stubs(monkeypatch, mux_ok=(False, True))
    r = _post_video(client, profile, name="clip.mkv")
    assert r.status_code == 200, r.text
    body = r.json()
    assert seen["mux"] == [("swapped.mkv", False), ("swapped-compat.mp4", True)]
    assert body["video_url"].endswith(".mp4") and body["notes"] == []


def test_video_swap_returns_converted_audio_when_every_remux_fails(client, monkeypatch, profile):
    _swap_engine(monkeypatch)
    _swap_stubs(monkeypatch, mux_ok=(False, False))
    r = _post_video(client, profile)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["video_url"] is None and body["notes"] == ["audio_only"]
    assert "converted audio" in body["message"]
    from core.config import OUTPUTS_DIR

    assert os.path.isfile(os.path.join(OUTPUTS_DIR, os.path.basename(body["audio_url"])))


def test_video_swap_names_supported_containers_for_an_unsupported_one(client, monkeypatch, profile):
    _swap_engine(monkeypatch)
    r = _post_video(client, profile, name="clip.avi")
    assert r.status_code == 415
    assert "MP4, MOV, M4V and MKV" in r.json()["detail"]


def test_video_swap_missing_demucs_skips_separation(monkeypatch):
    import services.video_voice_swap as vs

    monkeypatch.setattr(vs, "separation_available", lambda: False)
    assert asyncio.run(vs.separate_vocals("x.wav", "/nonexistent")) is None
    assert vs.video_kind("a.MP4") == "video" and vs.video_kind("a.webm") is None


@pytest.mark.parametrize("failure", [asyncio.TimeoutError(), FileNotFoundError("ffmpeg"), None])
def test_video_swap_mix_and_mux_failures_fall_back_instead_of_raising(monkeypatch, tmp_path, failure):
    import services.ffmpeg_utils as fu
    import services.video_voice_swap as vs

    async def boom(cmd, timeout=1800.0):
        if failure is not None:
            raise failure
        return 1, b"no output"

    monkeypatch.setattr(fu, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(vs, "_ffmpeg", boom)
    assert asyncio.run(vs.mix_background("v.wav", "b.wav", str(tmp_path / "m.wav"))) is False
    assert asyncio.run(vs.mux_video("v.mp4", "a.wav", str(tmp_path / "o.mp4"))) is False


def test_video_swap_without_ffmpeg_falls_back_instead_of_raising(monkeypatch, tmp_path):
    import services.ffmpeg_utils as fu
    import services.video_voice_swap as vs

    monkeypatch.setattr(fu, "find_ffmpeg", lambda: None)
    assert asyncio.run(vs.mix_background("v.wav", "b.wav", str(tmp_path / "m.wav"))) is False
    assert asyncio.run(vs.mux_video("v.mp4", "a.wav", str(tmp_path / "o.mp4"))) is False


def test_mic_preview_marks_audio_without_history(client, monkeypatch, profile):
    import services.watermark as watermark
    from core.db import db_conn

    vc = _vc_engine(f"vc-{uuid.uuid4().hex[:6]}")
    monkeypatch.setitem(_tts_mod()._REGISTRY, vc.id, vc)
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", vc.id)
    _no_asr(monkeypatch)
    _stub_decode(monkeypatch, 3)
    marks = []

    async def mark(audio, rate, *, context):
        marks.append(context)
        return audio

    monkeypatch.setattr(watermark, "mark_synthetic_async", mark)

    def count():
        with db_conn() as conn:
            return conn.execute("SELECT count(*) FROM generation_history").fetchone()[0]

    before = count()
    def preview(seconds=3):
        return client.post("/convert/preview", data={"profile_id": profile},
                           files={"audio": ("mic.pcm", b"ab" * 16000 * seconds, "application/octet-stream")})

    result = preview()
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert result.content.startswith(b"RIFF")
    assert marks == ["convert.finalize"]
    assert count() == before
    assert preview(15).status_code == 422
    assert len(vc.vc_calls) == 1


@pytest.mark.parametrize("outcome", ["ok", "busy", "timeout"])
def test_singing_conversion_uses_configured_voice_and_shared_finalizer(monkeypatch, outcome):
    import numpy as np
    from fastapi import UploadFile
    from api.routers import generation, voice_convert
    from services import model_manager, rvc, voice_conversion

    cfg = {"model_path": "configured-singer.pth"}
    monkeypatch.setattr(rvc, "singing_model_config", lambda: cfg)

    async def decode(path, rate, **kwargs):
        assert os.path.isfile(path)
        return np.full(rate, 0.1, dtype=np.float32)

    def convert(source, target, supplied_config):
        assert os.path.isfile(source) and not os.path.exists(target)
        assert supplied_config == cfg
        return torch.full((1, 32000), 0.2), 32000

    def timeout(text, *, execution_device):
        assert execution_device == "cpu"
        assert len(text) == voice_conversion.CHARS_PER_SECOND
        return 712

    monkeypatch.setattr(generation, "_generate_timeout_s", timeout)

    async def render(job, **kwargs):
        assert kwargs["timeout"] == 712
        assert kwargs["executor"] is model_manager._rvc_pool
        assert kwargs["executor"] not in (model_manager._cpu_pool, model_manager._gpu_pool)
        assert kwargs["queue_timeout"] == 1.0
        if outcome == "busy":
            raise model_manager.GpuPoolBusyError("GPU busy", retry_after=5)
        if outcome == "timeout":
            raise model_manager.GpuJobTimeoutError("GPU timed out")
        return job()

    async def finalize(waveform, sample_rate, **kwargs):
        assert waveform.shape == (1, 32000) and sample_rate == 32000
        assert kwargs["history_mode"] == "convert"
        assert kwargs["resolved_profile_id"] is None
        assert not kwargs.get("already_marked", False)
        return waveform, {"id": "take", "filename": "take.wav", "duration": 1, "gen_time": 1}

    monkeypatch.setattr(voice_conversion, "decode_mono", decode)
    monkeypatch.setattr(rvc, "convert_singing", convert)
    monkeypatch.setattr(model_manager, "run_on_gpu_pool_guarded", render)
    monkeypatch.setattr(generation, "_finalize_generation", finalize)
    request = voice_convert.singing_conversion(UploadFile(io.BytesIO(b"vocals"), filename="vocals.wav"))
    if outcome != "ok":
        with pytest.raises(HTTPException) as error:
            asyncio.run(request)
        assert error.value.status_code == 503
        assert error.value.headers["Retry-After"] == ("5" if outcome == "busy" else "30")
        detail = error.value.detail
        assert isinstance(detail, dict)
        assert detail["error"] == ("singing_rvc_busy" if outcome == "busy" else "singing_conversion_timeout")
        assert detail["message"]
        assert "GPU" not in detail["message"]
        return
    result = asyncio.run(request)
    assert result["engine"] == "rvc" and result["audio_url"] == "/audio/take.wav"


def test_singing_conversion_requires_local_rvc_setup(monkeypatch):
    from fastapi import UploadFile
    from services import rvc

    monkeypatch.delenv("OMNIVOICE_RVC_MODEL", raising=False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_vc_mod().singing_conversion(UploadFile(io.BytesIO(b"vocals"), filename="vocals.wav")))
    assert exc.value.status_code == 409
    detail = exc.value.detail
    assert isinstance(detail, dict)
    assert detail["error"] == "singing_setup_unavailable"
    assert "OMNIVOICE_RVC_MODEL" in detail["message"]


@pytest.mark.parametrize(("outcome", "status", "code"), [
    ("video", 415, "singing_invalid_recording"),
    ("upload_cap", 413, "singing_upload_too_large"),
    ("decode_failed", 422, "singing_invalid_recording"),
    ("silent", 422, "singing_invalid_recording"),
    ("invalid", 422, "singing_invalid_recording"),
    ("too_long", 422, "singing_recording_too_long"),
    ("setup_changed", 409, "singing_setup_unavailable"),
    ("inference_failed", 422, "singing_conversion_failed"),
])
def test_singing_conversion_localizable_validation_errors(monkeypatch, outcome, status, code):
    import numpy as np
    from fastapi import UploadFile
    from services import model_manager, rvc, voice_conversion

    route = _vc_mod()
    monkeypatch.setattr(rvc, "singing_model_config", lambda: {})
    monkeypatch.setattr(voice_conversion, "MAX_SOURCE_S", 1)
    if outcome == "upload_cap":
        monkeypatch.setattr(route, "_MAX_SOURCE_AUDIO_BYTES", 1)

    async def decode(path, rate, **kwargs):
        if outcome == "decode_failed":
            raise ValueError("Unreadable recording")
        if outcome == "silent":
            return np.zeros(rate, dtype=np.float32)
        if outcome == "invalid":
            return np.array([np.nan], dtype=np.float32)
        if outcome == "too_long":
            return np.full(rate + 1, 0.1, dtype=np.float32)
        return np.full(rate, 0.1, dtype=np.float32)

    async def render(job, **kwargs):
        if outcome == "setup_changed":
            raise LookupError("RVC setup changed")
        if outcome == "inference_failed":
            raise ValueError("RVC inference failed")
        pytest.fail("Invalid input must never reach inference")

    monkeypatch.setattr(voice_conversion, "decode_mono", decode)
    monkeypatch.setattr(model_manager, "run_on_gpu_pool_guarded", render)
    filename = "vocals.mp4" if outcome == "video" else "vocals.wav"
    with pytest.raises(HTTPException) as exc:
        asyncio.run(route.singing_conversion(UploadFile(io.BytesIO(b"vocals"), filename=filename)))
    assert exc.value.status_code == status
    detail = exc.value.detail
    assert isinstance(detail, dict)
    assert detail["error"] == code
    assert detail["message"]


def test_singing_conversion_checks_base_weights_before_import(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from services import rvc

    model = tmp_path / "voice.pth"
    model.write_bytes(b"model")
    monkeypatch.setenv("OMNIVOICE_RVC_MODEL", str(model))
    monkeypatch.setattr(rvc.importlib.util, "find_spec", lambda _: SimpleNamespace(submodule_search_locations=[str(tmp_path)]))
    with pytest.raises(LookupError, match="base models"):
        rvc.singing_model_config()


@pytest.mark.parametrize("configured, importable, available", [
    (False, False, False), (True, False, False), (True, True, True),
])
def test_singing_status_requires_local_assets_and_importable_runtime(monkeypatch, tmp_path, configured, importable, available):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from services import rvc

    model = tmp_path / "voice.pth"
    model.write_bytes(b"never deserialize this")
    monkeypatch.setenv("OMNIVOICE_RVC_MODEL", str(model))
    monkeypatch.setattr(rvc.importlib.util, "find_spec", lambda _: SimpleNamespace(submodule_search_locations=[str(tmp_path)]))
    assets = tmp_path / "base_model"
    assets.mkdir()
    if configured:
        for filename in ("hubert_base.pt", "rmvpe.pt", "rmvpe.onnx"):
            (assets / filename).write_bytes(b"never deserialize this")

    class ImportableRVC:
        def __init__(self, **kwargs):
            pytest.fail("Status must not initialize the engine")

        def load_model(self):
            pytest.fail("Status must not load weights")

        def set_params(self):
            pytest.fail("Status must not initialize the engine")

        def infer_file(self):
            pytest.fail("Status must not run inference")

    probe = Mock(return_value=ImportableRVC) if importable else Mock(side_effect=ImportError("broken fairseq"))
    monkeypatch.setattr(rvc, "_rvc_inference_class", probe)
    assert asyncio.run(_vc_mod().singing_conversion_status()) == {"available": available}
    assert probe.call_count == int(configured)


def test_singing_status_does_not_import_without_model(monkeypatch):
    from services import rvc
    from unittest.mock import Mock

    monkeypatch.delenv("OMNIVOICE_RVC_MODEL", raising=False)
    probe = Mock()
    monkeypatch.setattr(rvc, "_rvc_inference_class", probe)
    assert asyncio.run(_vc_mod().singing_conversion_status()) == {"available": False}
    probe.assert_not_called()


def test_rvc_reuses_one_successfully_loaded_configuration_and_retries_failures(monkeypatch):
    from unittest.mock import Mock
    from services import rvc

    first, second, third = Mock(), Mock(), Mock()
    factory = Mock(side_effect=[RuntimeError("temporary failure"), first, second, third])
    monkeypatch.setattr(rvc, "_rvc_inference_class", lambda: factory)
    cfg = {
        "model_path": "first.pth", "index_path": None, "pitch": 0,
        "index_rate": 0.7, "filter_radius": 3, "protect": 0.33, "f0_method": "rmvpe",
    }
    rvc._load_engine.cache_clear()
    try:
        assert rvc._get_engine(cfg) is None
        assert rvc._get_engine(cfg) is first
        assert rvc._get_engine(dict(reversed(list(cfg.items())))) is first
        factory.assert_called_with(device="cpu")
        first.load_model.assert_called_once_with("first.pth", index_path="")
        first.set_params.assert_called_once_with(f0method="rmvpe", f0up_key=0, index_rate=0.7, filter_radius=3, protect=0.33)
        assert rvc._get_engine({**cfg, "model_path": "second.pth"}) is second
        assert rvc._get_engine(cfg) is third
        assert factory.call_count == 4
    finally:
        rvc._load_engine.cache_clear()


@pytest.mark.parametrize("outcome", ["disabled", "missing_model", "invalid_params", "load_failed", "inference_failed", "success"])
def test_dub_rvc_returns_path_only_on_success(monkeypatch, tmp_path, outcome):
    from unittest.mock import Mock
    from services import rvc

    model = tmp_path / "voice.pth"
    if outcome != "missing_model":
        model.write_bytes(b"model")
    monkeypatch.setenv("OMNIVOICE_RVC_ENABLED", "0" if outcome == "disabled" else "1")
    monkeypatch.setenv("OMNIVOICE_RVC_MODEL", str(model))
    monkeypatch.setenv("OMNIVOICE_RVC_PITCH", "invalid" if outcome == "invalid_params" else "0")
    engine = Mock()
    if outcome == "inference_failed":
        engine.infer_file.side_effect = RuntimeError("conversion failed")
    load = Mock(return_value=None if outcome == "load_failed" else engine)
    monkeypatch.setattr(rvc, "_get_engine", load)

    path = str(tmp_path / "speech.wav")
    result = rvc.apply_rvc(path)

    assert result == (path if outcome == "success" else None)
    if outcome in ("disabled", "missing_model", "invalid_params"):
        load.assert_not_called()
    else:
        load.assert_called_once()
    if outcome in ("inference_failed", "success"):
        engine.infer_file.assert_called_once_with(path, path)
    else:
        engine.infer_file.assert_not_called()


@pytest.mark.parametrize("point", ["waiting", "acquired", "loaded"])
def test_cancelled_singing_does_not_run_inference(monkeypatch, point):
    from unittest.mock import MagicMock, Mock
    from services import rvc
    from services.inference_cancellation import InferenceCancellation, InferenceCancelled

    scope = InferenceCancellation()
    engine = Mock()

    def acquire(timeout):
        assert 0 < timeout <= 0.5
        if point != "loaded":
            scope.cancel()
        return point != "waiting"

    def load(cfg):
        scope.cancel()
        return engine

    lock = MagicMock()
    lock.acquire.side_effect = acquire
    monkeypatch.setattr(rvc, "_rvc_lock", lock)
    monkeypatch.setattr(rvc, "singing_model_config", lambda: {})
    init = Mock(side_effect=load)
    monkeypatch.setattr(rvc, "_get_engine", init)
    with scope.activate(), pytest.raises(InferenceCancelled):
        rvc.convert_singing("unused.wav", "unused-out.wav", {})
    assert init.call_count == (point == "loaded")
    assert lock.release.call_count == (point != "waiting")
    engine.infer_file.assert_not_called()


@pytest.mark.parametrize("singing", [False, True])
def test_busy_rvc_does_not_strand_another_conversion(monkeypatch, singing):
    from unittest.mock import MagicMock, Mock
    from services import rvc
    from services.model_manager import GpuPoolBusyError

    lock = MagicMock()
    lock.acquire.side_effect = [False] * 10
    monkeypatch.setattr(rvc, "_rvc_lock", lock)
    monkeypatch.setattr(rvc, "is_enabled", lambda: True)
    load = Mock(return_value=None)
    monkeypatch.setattr(rvc, "_get_engine", load)
    with pytest.raises(GpuPoolBusyError):
        if singing:
            rvc.convert_singing("unused.wav", "unused-out.wav", {})
        else:
            rvc.apply_rvc("unused.wav")
    assert 0 < sum(c.kwargs["timeout"] for c in lock.acquire.call_args_list) <= 1.01
    lock.release.assert_not_called()
    load.assert_not_called()
