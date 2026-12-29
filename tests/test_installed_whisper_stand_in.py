"""With no engine or model chosen, an installed Whisper model runs in place of
the missing default instead of "no speech-to-text model is installed"."""
from __future__ import annotations

import threading

import pytest

from core import prefs
from services import asr_backend

BASE = "Systran/faster-whisper-base"
SMALL = "Systran/faster-whisper-small"
LARGE = "Systran/faster-whisper-large-v3"
DISTIL = "Systran/faster-distil-whisper-large-v3"
MLX = "mlx-community/whisper-large-v3-mlx"
MLX_TURBO = "mlx-community/whisper-large-v3-turbo"
MLX_TINY = "mlx-community/whisper-tiny-mlx"

pytestmark = pytest.mark.usefixtures("neutral_asr_host")


@pytest.fixture
def host(monkeypatch, tmp_path):
    """A computer with the given engines and complete model downloads."""
    # Resolved here: the code under test looks these up when it runs, and another
    # test may have replaced the module since this file was imported.
    from api.routers.setup import models
    from services import model_catalogue

    for name in ("OMNIVOICE_ASR_BACKEND", "ASR_MODEL", "ASR_MODEL_FASTER",
                 "ASR_MODEL_WHISPERX", "ASR_MODEL_PARAKEET_MLX", "OMNIVOICE_SHERPA_ASR_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    installed: set[str] = set()
    monkeypatch.setattr(model_catalogue, "_snapshot_dirs",
                        lambda repo: [str(tmp_path)] if repo in installed else [])
    monkeypatch.setattr(model_catalogue, "snapshot_is_complete", lambda _model, _path: True)
    monkeypatch.setattr(models, "is_cached", lambda repo: repo in installed)
    monkeypatch.setattr(models, "cache_is_complete", lambda _model: True)
    monkeypatch.setattr(asr_backend, "_INSTALLED_REPO_MEMO", set())
    monkeypatch.setattr(asr_backend, "_capture_backend", None)
    monkeypatch.setattr(asr_backend, "_capture_backend_key", None)
    monkeypatch.setattr(asr_backend, "_retired_capture", [])
    monkeypatch.setattr(asr_backend, "_capture_leases", 0)
    monkeypatch.setattr(asr_backend, "_transcribe_backend", None)
    monkeypatch.setattr(asr_backend, "dictation_model_id", lambda: None)
    monkeypatch.setattr(asr_backend, "_capture_prefers_parakeet", lambda: False)

    def setup(*repos, mac=False, whisperx=True):
        installed.clear()
        installed.update(repos)
        monkeypatch.setattr(asr_backend, "_mps_available", lambda: mac)
        for cls, ok in ((asr_backend.MLXWhisperBackend, mac),
                        (asr_backend.WhisperXBackend, whisperx),
                        (asr_backend.FasterWhisperBackend, True)):
            monkeypatch.setattr(cls, "is_available",
                                classmethod(lambda _cls, ok=ok: (ok, "ready" if ok else "missing")))
        monkeypatch.setattr(asr_backend, "_DEEP_IMPORT_BROKEN", {})

    return setup


@pytest.mark.parametrize("mac,whisperx,repos,expected", [
    # The reported case: Whisper base is the only model on a Mac.
    (True, True, [BASE], ("whisperx", BASE)),
    (True, False, [BASE], ("faster-whisper", BASE)),
    # A model that runs on the Mac's GPU comes before one that cannot.
    (True, True, [MLX_TURBO, LARGE], ("mlx-whisper", MLX_TURBO)),
    (True, True, [MLX_TINY, SMALL], ("whisperx", SMALL)),
    (True, True, [MLX_TINY], ("mlx-whisper", MLX_TINY)),
    # Windows and Linux keep their engine and its word alignment.
    (False, True, [BASE, SMALL], ("whisperx", SMALL)),
    (False, False, [SMALL], ("faster-whisper", SMALL)),
])
def test_installed_model_is_used(host, mac, whisperx, repos, expected):
    host(*repos, mac=mac, whisperx=whisperx)
    assert asr_backend.active_backend_id() == expected[0]
    assert asr_backend._offline_asr_repo() == expected[1]
    assert asr_backend.asr_model_missing_error() is None
    assert asr_backend.asr_model_missing_error(require_installed=True) is None
    backend = asr_backend.get_active_asr_backend()
    assert (backend.id, backend._model_name) == expected


def test_engine_and_model_come_from_one_lookup(host, monkeypatch):
    """An install finishing between two lookups would pair one's engine with the
    other's model."""
    host(MLX_TINY, mac=True)
    lookup = asr_backend._installed_whisper_stand_in

    def then_an_install_finishes():
        found = lookup()
        host(MLX_TINY, BASE, mac=True)
        return found

    monkeypatch.setattr(asr_backend, "_installed_whisper_stand_in", then_an_install_finishes)
    backend = asr_backend.get_active_asr_backend()
    assert (backend.id, backend._model_name) == ("mlx-whisper", MLX_TINY)


@pytest.mark.parametrize("mac,default", [(True, MLX), (False, LARGE)])
def test_the_default_model_wins_once_it_is_installed(host, mac, default):
    host(BASE, default, mac=mac)
    assert asr_backend.active_backend_id() == ("mlx-whisper" if mac else "whisperx")
    assert asr_backend._offline_asr_repo() == default


@pytest.mark.parametrize("repos", [[], [DISTIL], ["UsefulSensors/moonshine-base"],
                                   ["mlx-community/parakeet-tdt-0.6b-v3"]])
@pytest.mark.parametrize("mac", [True, False])
def test_nothing_that_covers_every_language_still_asks_for_a_download(host, mac, repos):
    host(*repos, mac=mac)
    missing = asr_backend.asr_model_missing_error()
    assert missing["missing_repo_id"] == (MLX if mac else LARGE)


def test_a_chosen_engine_is_never_swapped(host):
    host(BASE, mac=True)
    prefs.set_("asr_backend", "mlx-whisper")
    assert asr_backend.active_backend_id() == "mlx-whisper"
    assert asr_backend.asr_model_missing_error()["missing_repo_id"] == MLX


@pytest.mark.parametrize("mac,name", [(True, "ASR_MODEL"), (False, "ASR_MODEL_WHISPERX")])
def test_a_chosen_model_is_never_swapped(host, monkeypatch, mac, name):
    host(BASE, mac=mac)
    chosen = MLX if mac else "Systran/faster-whisper-medium"
    monkeypatch.setenv(name, chosen)
    assert asr_backend.asr_model_missing_error()["missing_repo_id"] == chosen


def test_a_model_with_an_unaccepted_licence_is_skipped_until_accepted(host, monkeypatch):
    from services import model_acceptance

    host(SMALL, BASE)
    refused = {SMALL}

    def ensure(repos):
        if refused & set(repos):
            raise model_acceptance.ModelLicenceNotAccepted.__new__(
                model_acceptance.ModelLicenceNotAccepted)

    monkeypatch.setattr(model_acceptance, "ensure_accepted", ensure)
    assert asr_backend._offline_asr_repo() == BASE
    assert asr_backend.get_capture_asr_backend()._model_name == BASE
    refused.clear()
    assert asr_backend._offline_asr_repo() == SMALL
    assert asr_backend.get_capture_asr_backend()._model_name == SMALL


def test_a_failed_lookup_keeps_the_normal_selection(host, monkeypatch):
    host(BASE)

    def broken(_repo):
        raise OSError("disk")

    monkeypatch.setattr(asr_backend, "_whisper_on_disk", broken)
    assert asr_backend.active_backend_id() == "whisperx"
    assert asr_backend._capture_whisper_pick("faster-whisper") == ("faster-whisper", LARGE)


@pytest.mark.parametrize("mac,repos,expected", [
    (True, [BASE], ("faster-whisper", BASE)),
    (True, [MLX], ("mlx-whisper", MLX)),
    (True, [MLX, MLX_TURBO], ("mlx-whisper", MLX_TURBO)),
    (False, [BASE], ("faster-whisper", BASE)),
])
def test_dictation_uses_the_installed_model(host, mac, repos, expected):
    host(*repos, mac=mac)
    assert asr_backend.asr_model_missing_error(purpose="dictation") is None
    backend = asr_backend.get_capture_asr_backend()
    assert (backend.id, backend._model_name) == expected
    # A better model installed later replaces it without a restart.
    host(*repos, MLX_TURBO if mac else LARGE, mac=mac)
    backend = asr_backend.get_capture_asr_backend()
    assert backend._model_name == (MLX_TURBO if mac else LARGE)


@pytest.fixture
def unloaded(monkeypatch):
    freed: list[object] = []
    for cls in (asr_backend.MLXWhisperBackend, asr_backend.FasterWhisperBackend):
        monkeypatch.setattr(cls, "unload", lambda self: freed.append(self))
    return freed


def test_a_replaced_dictation_model_is_freed(host, unloaded):
    host(MLX_TURBO, BASE, mac=True)
    old = asr_backend.get_capture_asr_backend()
    host(BASE, mac=True)
    assert asr_backend.get_capture_asr_backend()._model_name == BASE
    assert unloaded == [old]


def test_overlapping_selections_each_free_what_they_replaced(host, unloaded, monkeypatch):
    host(MLX_TURBO, mac=True)
    first = asr_backend.get_capture_asr_backend()
    select = asr_backend._select_capture_asr_backend
    turns = iter([BASE, SMALL])
    entered, second_waits = threading.Event(), threading.Event()

    class Lock:
        """The real lock, telling when a call has to wait for it."""
        real = threading.RLock()

        def __enter__(self):
            if not self.real.acquire(blocking=False):
                second_waits.set()
                self.real.acquire()

        def __exit__(self, *_exc):
            self.real.release()

    def overlapping(**options):
        repo = next(turns)
        if repo == BASE:  # stay inside the selection until the second call waits for it
            entered.set()
            assert second_waits.wait(5)
        host(repo, mac=True)
        return select(**options)

    monkeypatch.setattr(asr_backend, "_capture_backend_lock", Lock())
    monkeypatch.setattr(asr_backend, "_select_capture_asr_backend", overlapping)
    calls = [threading.Thread(target=asr_backend.get_capture_asr_backend) for _ in range(2)]
    calls[0].start()
    assert entered.wait(5)
    calls[1].start()
    for call in calls:
        call.join(5)
        assert not call.is_alive()
    assert second_waits.is_set()
    # Three models were created; only the current one is still loaded.
    assert first in unloaded
    assert len(unloaded) == 2 and unloaded[0] is not unloaded[1]
    assert asr_backend._capture_backend not in unloaded


def test_choosing_the_missing_model_ends_the_stand_in(host, unloaded):
    """The default's own name: only the fact that it was chosen changes."""
    host(BASE)
    old = asr_backend.get_capture_asr_backend()
    assert old._model_name == BASE
    prefs.set_("asr_model_faster", LARGE)
    assert asr_backend.get_capture_asr_backend()._model_name == LARGE
    assert unloaded == [old]


def test_shared_mlx_weights_are_dropped_before_a_new_owner_can_arrive(host, monkeypatch):
    host(MLX_TURBO, BASE, mac=True)
    asr_backend.get_capture_asr_backend()
    free: list[bool] = []

    def unload(_self):
        def another_thread():
            got = asr_backend._capture_backend_lock.acquire(blocking=False)
            if got:
                asr_backend._capture_backend_lock.release()
            free.append(got)
        probe = threading.Thread(target=another_thread)
        probe.start()
        probe.join(5)

    monkeypatch.setattr(asr_backend.MLXWhisperBackend, "unload", unload)
    host(BASE, mac=True)
    asr_backend.get_capture_asr_backend()
    assert free == [False]


def test_every_mlx_model_replaced_during_a_session_is_freed(host, unloaded):
    host(MLX, mac=True)
    first = asr_backend.get_capture_asr_backend()
    with asr_backend.capture_lease():
        host(MLX, MLX_TURBO, mac=True)
        second = asr_backend.get_capture_asr_backend()
        host(BASE, mac=True)
        asr_backend.get_capture_asr_backend()
        assert unloaded == []
    assert unloaded == [first, second]


def test_a_live_session_keeps_its_model_until_it_ends(host, unloaded):
    host(MLX_TURBO, BASE, mac=True)
    old = asr_backend.get_capture_asr_backend()
    with asr_backend.capture_lease():
        host(BASE, mac=True)
        asr_backend.get_capture_asr_backend()
        assert unloaded == []
    assert unloaded == [old]


def test_switching_between_mlx_models_keeps_the_shared_weights(host, unloaded):
    host(MLX, mac=True)
    asr_backend.get_capture_asr_backend()
    host(MLX, MLX_TURBO, mac=True)
    assert asr_backend.get_capture_asr_backend()._model_name == MLX_TURBO
    assert unloaded == []


def test_an_install_that_changes_nothing_keeps_the_warm_model(host, unloaded):
    host(MLX_TURBO, mac=True)
    warm = asr_backend.get_capture_asr_backend()
    host(MLX_TURBO, BASE, mac=True)
    assert asr_backend.get_capture_asr_backend() is warm
    assert unloaded == []


def test_every_stand_in_is_a_catalogue_model():
    from api.routers.setup.models import get_model_catalog

    catalogue = get_model_catalog()
    engines = {repo: "mlx-whisper" for repo in
               asr_backend._STAND_IN_MLX + asr_backend._STAND_IN_MLX_SMALL}
    engines |= {repo: "whisperx" for repo in asr_backend._STAND_IN_CT2}
    for repo, engine in engines.items():
        assert engine in catalogue.get(repo)["engines"], repo


def test_reference_clip_cache_names_the_model_that_runs(host):
    from services import tts_backend

    host(BASE, mac=True)
    assert tts_backend._recognizer_label(asr_backend, "whisperx") == f"whisperx:{BASE}"
    assert tts_backend._capture_recognizer_label(asr_backend) == f"faster-whisper:{BASE}"
