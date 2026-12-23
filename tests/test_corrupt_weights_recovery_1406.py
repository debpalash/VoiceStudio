"""A weight file that is present but unparseable is repairable (#1406).

Two failure shapes come out of an interrupted or mangled model download, and
only one of them was handled:

* the shard is **missing** — transformers says "does not appear to have a file
  named …", and a whole recovery ladder repairs it; and
* the shard is **present with wrong bytes** — a download that stopped
  mid-file, an antivirus that truncated it, a proxy that saved an HTML error
  page under its name. transformers opens it happily and safetensors then
  fails parsing its header-length prefix.

The second reached the user as a raw 500 — "Error while deserializing header:
header too large" — on every generation, from voice design and gallery
previews alike, with no repair attempted. It could not reach the ladder for
two independent reasons: the wording is not the missing-shard wording, and
``SafetensorError`` is a Rust-extension exception, not an ``OSError``.

It also needs the *opposite* repair. The ladder resumes a download, and a
resume trusts a blob that is already the expected size — so it would never
re-fetch the one file that is actually wrong.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def failure():
    """Resolved at run time: other suites reset `sys.modules` for app modules,
    and a module-level binding here could assert against a stale phrase table."""
    import core.failure as _failure

    return _failure


# ── classification ─────────────────────────────────────────────────────────

REPORTED = "Error while deserializing header: header too large"

CORRUPT_WORDINGS = [
    REPORTED,
    "SafetensorError: Error while deserializing header: HeaderTooLarge",
    "safetensors_rust.SafetensorError: MetadataIncompleteBuffer",
    "InvalidHeaderDeserialization",
    "UnpicklingError: invalid load key, '<'.",
    "RuntimeError: unexpected end of file while loading model.safetensors",
    "It looks like the config file at 'models/snapshots/rev/config.json' "
    "is not a valid JSON file.",
]


@pytest.mark.parametrize("text", CORRUPT_WORDINGS)
def test_corrupt_wordings_are_recognised(failure, text):
    assert failure.is_corrupt_weights_message(text)


@pytest.mark.parametrize("text", CORRUPT_WORDINGS)
def test_corrupt_wordings_classify_as_a_damaged_cache(failure, text):
    """Same taxonomy class as the missing-shard half: same cause, same remedy,
    same docs deeplink. Before the fix these classified as "" and shipped with
    no hint and no docs link."""
    assert failure.classify(text) == "MODEL_CACHE_CORRUPT"


def test_the_two_halves_stay_distinct(failure):
    """They are one class to the user and two repairs to the code — a resume
    for the missing half, a forced re-download for the damaged half. If these
    ever start matching each other's wording, the wrong repair runs."""
    missing = "repo does not appear to have a file named model.safetensors"
    assert failure.is_incomplete_cache_message(missing)
    assert not failure.is_corrupt_weights_message(missing)
    assert failure.is_corrupt_weights_message(REPORTED)
    assert not failure.is_incomplete_cache_message(REPORTED)


@pytest.mark.parametrize(
    "text",
    [
        "connection reset by peer",
        "CUDA out of memory",
        "No such file or directory",
        "",
        # Generic enough that zipfile, tarfile, gzip and a JSON parser all say
        # it — on its own it must NOT trigger a multi-GB re-download.
        "BadZipFile: unexpected end of file",
    ],
)
def test_unrelated_failures_are_not_swallowed(failure, text):
    """The load's new clause is `except Exception`, so a false positive here
    would divert an unrelated failure into a multi-GB re-download."""
    assert not failure.is_corrupt_weights_message(text)


# ── the load path ──────────────────────────────────────────────────────────

class _SafetensorError(Exception):
    """Stands in for safetensors_rust.SafetensorError — the point being that
    it is NOT an OSError, which is why the ladder never saw the real one."""


@pytest.fixture
def mm(monkeypatch):
    import services.model_manager as mm

    monkeypatch.setattr(mm, "_set_loading", lambda *a, **kw: None)
    monkeypatch.setattr(mm, "_manual_cache_delete_hint", lambda *a, **kw: "")
    monkeypatch.setattr(mm, "_repair_failure_detail", lambda *a, **kw: "")
    # Per-process guards must not leak between cases.
    monkeypatch.setattr(mm, "_FORCED_REDOWNLOAD_ATTEMPTED", set(), raising=False)
    return mm


def _drive_load(mm, monkeypatch, raise_first, repair_ok=True):
    """Run `_load_model_sync` with a checkpoint load that fails once."""
    calls = {"load": 0, "repair": []}

    def _fake_from_pretrained(*a, **kw):
        calls["load"] += 1
        if calls["load"] == 1:
            raise raise_first
        return SimpleNamespace()

    class _FakeModelClass:
        from_pretrained = staticmethod(_fake_from_pretrained)

    def _fake_repair(checkpoint, force=False):
        calls["repair"].append(force)
        return repair_ok

    monkeypatch.setattr(mm, "_lazy_omnivoice", lambda: _FakeModelClass)
    monkeypatch.setattr(mm, "_lazy_torch", lambda: __import__("types").SimpleNamespace(float16="f16", float32="f32"))
    monkeypatch.setattr(mm, "get_best_device", lambda: "cpu")
    monkeypatch.setattr(mm, "resolve_omnivoice_checkpoint", lambda: "org/model")
    monkeypatch.setattr(mm, "should_preload_tts_asr", lambda: False)
    monkeypatch.setattr(mm, "_repair_model_cache", _fake_repair)
    monkeypatch.setattr(mm, "_selfheal_broken_snapshot_links", lambda *a, **kw: False)
    return calls


def test_a_corrupt_shard_is_re_downloaded_and_the_load_retried(mm, monkeypatch):
    """The reported bug. Before the fix this propagated as a raw 500."""
    calls = _drive_load(mm, monkeypatch, _SafetensorError(REPORTED))
    mm._load_model_sync()
    assert calls["load"] == 2, "the load was not retried after the repair"
    assert calls["repair"] == [True], (
        "the repair must be FORCED — a resume trusts the corrupt blob, which "
        "is already the size it expects, and would never re-fetch it"
    )


def test_the_same_shape_wrapped_in_an_oserror_is_also_repaired(mm, monkeypatch):
    """transformers wraps tensor-library failures in OSError, where the
    missing-shard check would drop it as unrecognised and re-raise."""
    calls = _drive_load(mm, monkeypatch, OSError(f"Unable to load weights: {REPORTED}"))
    mm._load_model_sync()
    assert calls["load"] == 2
    assert calls["repair"] == [True]


def test_corrupt_fallback_tokenizer_repairs_its_own_repository(mm, monkeypatch):
    """A nested tokenizer failure must not re-download the TTS checkpoint."""
    from omnivoice.models.omnivoice import OmniVoiceModelAssetError

    corrupt = _SafetensorError(REPORTED)
    nested = OmniVoiceModelAssetError("eustlb/higgs-audio-v2-tokenizer")
    nested.__cause__ = corrupt
    calls = _drive_load(mm, monkeypatch, nested)

    repaired = []

    def _repair(repository_id, force=False):
        repaired.append((repository_id, force))
        return True

    monkeypatch.setattr(mm, "_repair_model_cache", _repair)
    mm._load_model_sync()

    assert calls["load"] == 2
    assert repaired == [("eustlb/higgs-audio-v2-tokenizer", True)]


def test_unrecognized_nested_repository_cannot_redirect_repair(mm, monkeypatch):
    from omnivoice.models.omnivoice import OmniVoiceModelAssetError

    nested = OmniVoiceModelAssetError("attacker/unreviewed")
    nested.__cause__ = _SafetensorError(REPORTED)
    calls = _drive_load(mm, monkeypatch, nested)
    repaired = []
    monkeypatch.setattr(
        mm,
        "_repair_model_cache",
        lambda repository_id, force=False: repaired.append(
            (repository_id, force)
        ) or True,
    )

    mm._load_model_sync()

    assert calls["load"] == 2
    assert repaired == [("org/model", True)]


def test_fallback_tokenizer_failure_identifies_its_repository(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from omnivoice.models import omnivoice as model_module

    model = SimpleNamespace(device="cpu")
    monkeypatch.setattr(
        model_module.PreTrainedModel,
        "from_pretrained",
        classmethod(lambda cls, *args, **kwargs: model),
    )
    monkeypatch.setattr(
        model_module.AutoTokenizer,
        "from_pretrained",
        lambda *args, **kwargs: object(),
    )
    monkeypatch.setattr(
        model_module,
        "_resolve_snapshot_dir",
        lambda _checkpoint: str(tmp_path),
    )

    corrupt = _SafetensorError(REPORTED)

    class BrokenTokenizer:
        @classmethod
        def from_pretrained(cls, *args, **kwargs):
            raise corrupt

    monkeypatch.setattr(model_module, "_audio_tokenizer_cls", lambda: BrokenTokenizer)

    with pytest.raises(model_module.OmniVoiceModelAssetError) as exc_info:
        model_module.OmniVoice.from_pretrained("org/model", allow_tokenizer_fallback=True)

    assert exc_info.value.repository_id == "eustlb/higgs-audio-v2-tokenizer"
    assert exc_info.value.__cause__ is corrupt


def _patched_loader(monkeypatch, model_module, snapshot, loaded):
    from types import SimpleNamespace

    monkeypatch.setattr(
        model_module.PreTrainedModel, "from_pretrained",
        classmethod(lambda cls, *a, **k: SimpleNamespace(device="cpu")),
    )
    monkeypatch.setattr(model_module.AutoTokenizer, "from_pretrained", lambda *a, **k: object())
    monkeypatch.setattr(model_module, "_resolve_snapshot_dir", lambda _c: str(snapshot))

    class Tok:
        @classmethod
        def from_pretrained(cls, path, **kwargs):
            loaded.append(path)
            raise RuntimeError("stop after the load was attempted")

    monkeypatch.setattr(model_module, "_audio_tokenizer_cls", lambda: Tok)


def test_uncached_custom_checkpoint_fallback_is_licence_guarded(monkeypatch, tmp_path):
    """#4329: the gate cannot see a not-yet-downloaded custom checkpoint, so the
    loader must stop before using the unreviewed fallback repo."""
    from omnivoice.models import omnivoice as model_module

    loaded: list[str] = []
    _patched_loader(monkeypatch, model_module, tmp_path, loaded)  # no audio_tokenizer/

    def deny(repo_id):
        raise PermissionError(repo_id)

    with pytest.raises(PermissionError):
        model_module.OmniVoice.from_pretrained("org/custom", tokenizer_fallback_guard=deny)
    assert loaded == []


def test_fallback_is_refused_without_a_guard_unless_opted_out(monkeypatch, tmp_path):
    """Fail closed: a caller that passes no guard (e.g. the subprocess sidecar)
    cannot reach the unreviewed fallback repo; tools opt out explicitly."""
    from omnivoice.models import omnivoice as model_module

    loaded: list[str] = []
    _patched_loader(monkeypatch, model_module, tmp_path, loaded)
    with pytest.raises(model_module.OmniVoiceModelAssetError):
        model_module.OmniVoice.from_pretrained("org/custom")
    assert loaded == []
    with pytest.raises(model_module.OmniVoiceModelAssetError):
        model_module.OmniVoice.from_pretrained("org/custom", allow_tokenizer_fallback=True)
    assert loaded == ["eustlb/higgs-audio-v2-tokenizer"]


def test_subprocess_sidecar_passes_no_fallback_opt_out():
    import pathlib

    src = (pathlib.Path(__file__).resolve().parents[1]
           / "backend/engines/omnivoice_subprocess/main.py").read_text(encoding="utf-8")
    assert "allow_tokenizer_fallback" not in src  # stays fail-closed
    assert "tokenizer_fallback_guard=_guard_tokenizer_fallback" in src


def test_bundled_tokenizer_never_calls_the_fallback_guard(monkeypatch, tmp_path):
    from omnivoice.models import omnivoice as model_module

    (tmp_path / "audio_tokenizer").mkdir()
    loaded: list[str] = []
    _patched_loader(monkeypatch, model_module, tmp_path, loaded)

    def deny(repo_id):
        raise AssertionError("guard must not run")

    with pytest.raises(RuntimeError, match="stop after"):
        model_module.OmniVoice.from_pretrained("org/custom", tokenizer_fallback_guard=deny)
    assert loaded == [str(tmp_path / "audio_tokenizer")]


def test_resume_that_exposes_corruption_switches_to_forced_repair(mm, monkeypatch):
    """A missing shard can mask a corrupt one until resume fills the gap."""
    calls = _drive_load(
        mm,
        monkeypatch,
        OSError("repo does not appear to have a file named model.safetensors"),
    )

    def _load_sequence(*a, **kw):
        calls["load"] += 1
        if calls["load"] == 1:
            raise OSError("repo does not appear to have a file named model.safetensors")
        if calls["load"] == 2:
            raise OSError(f"Unable to load weights: {REPORTED}")
        return SimpleNamespace()

    monkeypatch.setattr(mm, "_lazy_omnivoice", lambda: type(
        "C", (), {"from_pretrained": staticmethod(_load_sequence)}
    ))

    mm._load_model_sync()

    assert calls["load"] == 3
    assert calls["repair"] == [False, True]


def test_the_cause_is_matched_through_the_exception_chain(mm, monkeypatch):
    """transformers re-raises with the tensor error as __cause__; matching only
    the outermost message would miss every wrapped case."""
    inner = _SafetensorError(REPORTED)
    outer = RuntimeError("could not load the checkpoint")
    outer.__cause__ = inner
    calls = _drive_load(mm, monkeypatch, outer)
    mm._load_model_sync()
    assert calls["load"] == 2


def test_an_unrepairable_shard_says_what_to_do(mm, monkeypatch):
    calls = _drive_load(mm, monkeypatch, _SafetensorError(REPORTED), repair_ok=False)
    with pytest.raises(RuntimeError, match="damaged"):
        mm._load_model_sync()
    assert calls["load"] == 1, "no point retrying a load whose repair failed"


def test_shutdown_during_the_re_download_is_not_a_damaged_model(mm, monkeypatch):
    def _repair(checkpoint, force=False):
        mm.begin_shutdown()
        return True

    _drive_load(mm, monkeypatch, Exception(REPORTED))
    monkeypatch.setattr(mm, "_repair_model_cache", _repair)
    try:
        with pytest.raises(mm.ModelLoadInterruptedByShutdown):
            mm._load_model_sync()
    finally:
        mm.reset_shutdown_flag()


def test_an_unrelated_exception_still_propagates(mm, monkeypatch):
    """The new clause is broad; this is what stops it becoming a catch-all."""
    _drive_load(mm, monkeypatch, ValueError("something else entirely"))
    with pytest.raises(ValueError, match="something else entirely"):
        mm._load_model_sync()


def test_a_second_failure_does_not_re_download_again(mm, monkeypatch):
    """One bad shard must not turn into a full re-download per generate
    request. After one forced re-fetch that did not help, say so and stop
    (CodeRabbit)."""
    calls = _drive_load(mm, monkeypatch, _SafetensorError(REPORTED))

    # First attempt: repair runs, but the reloaded weights are still bad.
    def _always_bad(*a, **kw):
        calls["load"] += 1
        raise _SafetensorError(REPORTED)

    monkeypatch.setattr(mm, "_lazy_omnivoice", lambda: type(
        "C", (), {"from_pretrained": staticmethod(_always_bad)}
    ))
    with pytest.raises(RuntimeError, match="still damaged"):
        mm._load_model_sync()
    assert calls["repair"] == [True]

    # Second attempt: no further download, straight to the manual remedy.
    with pytest.raises(RuntimeError, match="did not fix them"):
        mm._load_model_sync()
    assert calls["repair"] == [True], "the model was re-downloaded a second time"


def test_a_damaged_asr_shard_does_not_re_download_the_tts_model(mm, monkeypatch):
    """With OMNIVOICE_PRELOAD_TTS_ASR on, `_load()` also pulls the Whisper
    checkpoint — a different repo. Blaming (and re-downloading) the TTS model
    for its damage is gigabytes that fix nothing (CodeRabbit)."""
    calls = _drive_load(mm, monkeypatch, _SafetensorError(REPORTED))
    monkeypatch.setattr(mm, "should_preload_tts_asr", lambda: True)

    loaded = object()

    class _Model:
        llm = loaded

        def load_asr_model(self, **_pin):
            raise _SafetensorError(REPORTED)

    def _load_tts_once(*a, **kw):
        calls["load"] += 1
        assert kw.get("load_asr") is False
        return _Model()

    monkeypatch.setattr(mm, "_lazy_omnivoice", lambda: type(
        "C", (), {"from_pretrained": staticmethod(_load_tts_once)}
    ))
    with pytest.raises(RuntimeError, match="transcription model"):
        mm._load_model_sync()
    assert calls["load"] == 1, "ASR diagnosis loaded the multi-GB TTS model twice"
    assert calls["repair"] == [], "the TTS checkpoint was re-downloaded for an ASR fault"


def test_a_corrupt_config_is_force_repaired_and_retried(mm, monkeypatch):
    """#1437: a truncated config.json is the same corrupt-cache class."""
    error = OSError(
        "It looks like the config file at 'models/snapshots/rev/config.json' "
        "is not a valid JSON file."
    )
    calls = _drive_load(mm, monkeypatch, error)
    mm._load_model_sync()
    assert calls["load"] == 2
    assert calls["repair"] == [True]


def _sidecar_main():
    import importlib
    import sys

    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "backend"))
    return importlib.import_module("engines.omnivoice_subprocess.main")


def test_sidecar_guard_blocks_unless_parent_signalled_acceptance(monkeypatch):
    main = _sidecar_main()
    monkeypatch.delenv("OMNIVOICE_TOKENIZER_FALLBACK_ACCEPTED", raising=False)
    with pytest.raises(RuntimeError, match="licence .* has not been accepted"):
        main._guard_tokenizer_fallback("eustlb/higgs-audio-v2-tokenizer")
    monkeypatch.setenv("OMNIVOICE_TOKENIZER_FALLBACK_ACCEPTED", "1")
    main._guard_tokenizer_fallback("eustlb/higgs-audio-v2-tokenizer")


def test_parent_signals_acceptance_to_the_sidecar(monkeypatch):
    import importlib

    ma = importlib.import_module("services.model_acceptance")
    from engines.omnivoice_subprocess import OmniVoiceSubprocessBackend

    backend = OmniVoiceSubprocessBackend.__new__(OmniVoiceSubprocessBackend)
    state = {"required": True, "accepted": False}
    monkeypatch.setattr(ma, "status", lambda repo: state)
    assert backend.extra_spawn_env() == {}
    state["accepted"] = True
    assert backend.extra_spawn_env() == {"OMNIVOICE_TOKENIZER_FALLBACK_ACCEPTED": "1"}


def test_subprocess_engine_gate_requires_the_fallback_licence_when_needed(monkeypatch):
    import importlib

    ma = importlib.import_module("services.model_acceptance")
    monkeypatch.setattr(ma, "omnivoice_tokenizer_fallback_needed", lambda: True)
    assert ma.FALLBACK_TOKENIZER_REPO in ma.repos_for_engine("omnivoice-subprocess")
    monkeypatch.setattr(ma, "omnivoice_tokenizer_fallback_needed", lambda: False)
    assert ma.FALLBACK_TOKENIZER_REPO not in ma.repos_for_engine("omnivoice-subprocess")


def test_inherited_acceptance_signal_never_reaches_the_sidecar(monkeypatch):
    import importlib

    ma = importlib.import_module("services.model_acceptance")
    from engines.omnivoice_subprocess import OmniVoiceSubprocessBackend

    backend = OmniVoiceSubprocessBackend.__new__(OmniVoiceSubprocessBackend)
    monkeypatch.setattr(ma, "status", lambda repo: {"required": True, "accepted": False})
    env = {"OMNIVOICE_TOKENIZER_FALLBACK_ACCEPTED": "1", "PATH": "/bin"}
    backend._apply_engine_env(env)
    assert "OMNIVOICE_TOKENIZER_FALLBACK_ACCEPTED" not in env
    assert env["PATH"] == "/bin"
    monkeypatch.setattr(ma, "status", lambda repo: {"required": True, "accepted": True})
    backend._apply_engine_env(env)
    assert env["OMNIVOICE_TOKENIZER_FALLBACK_ACCEPTED"] == "1"
