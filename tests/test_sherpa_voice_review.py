"""Review fixes for folders of Sherpa-ONNX models (#4909)."""
from types import SimpleNamespace

import pytest

from services import sherpa_voices


def _model(key, speakers=1, path="/m"):
    return sherpa_voices.Model(
        key=key, path=f"{path}/{key}", onnx="x.onnx", kind="vits", speakers=speakers,
        names=(), sample_rate=22050,
    )


def _voices(*keys, **kw):
    return sherpa_voices.Catalogue(True, tuple(_model(k, **kw) for k in keys)).voices()


def test_ids_survive_the_stripping_callers_do_without_collisions():
    voices = _voices(" voice", "voice", "voice ", "   ", " alloy")
    assert all(name == name.strip() and name for name in voices)
    assert len(voices) == 5
    assert voices["voice"][0].key == "voice"  # the unpadded folder keeps its ID
    assert {model.key for model, _ in voices.values()} == {" voice", "voice", "voice ", "   ", " alloy"}


def test_installing_another_folder_never_moves_a_padded_id():
    (padded,) = _voices(" beta")
    later = _voices(" beta", "beta", "beta ")
    assert later[padded][0].key == " beta"
    assert later["beta"][0].key == "beta"
    assert len(later) == 3


def test_a_folder_named_like_a_padded_id_keeps_its_own_model():
    (padded,) = _voices(" beta")
    both = _voices(" beta", padded)
    assert both[padded][0].key == padded
    assert {model.key for model, _ in both.values()} == {" beta", padded}


def test_stable_ids_keep_their_names():
    assert list(_voices("amy", "bob ", speakers=2)) == [
        "amy · Speaker 0", "amy · Speaker 1", "bob  · Speaker 0", "bob  · Speaker 1",
    ]


def test_an_overflowing_speaker_count_is_ignored():
    assert sherpa_voices._positive_int(float("inf"), 3) == 3


@pytest.fixture
def folder(monkeypatch):
    """A catalogue of installed models, and a backend that records loads."""
    from services.tts_backend import SherpaOnnxBackend

    installed = ["beta", "gamma"]
    monkeypatch.setenv("OMNIVOICE_SHERPA_MODEL", "/models")
    monkeypatch.setattr(
        sherpa_voices, "catalogue",
        lambda _root: sherpa_voices.Catalogue(True, tuple(_model(k) for k in sorted(installed))),
    )
    loads = []

    def load(self, model, lang):
        loads.append(model.key)
        self._tts = object()

    monkeypatch.setattr(SherpaOnnxBackend, "_load", load)
    return SimpleNamespace(installed=installed, loads=loads, backend=SherpaOnnxBackend())


def test_warmup_loads_the_requested_voice(folder):
    folder.backend.ensure_ready(voice="gamma", language=None)
    folder.backend.ensure_ready(voice=None, language=None)  # no voice: the default
    folder.backend.ensure_ready()  # no request: keep what is resident
    assert folder.loads == ["gamma", "beta"]


@pytest.mark.asyncio
async def test_prewarm_passes_the_request_on(folder):
    from services import gpu_gateway

    await gpu_gateway.prewarm(
        backend=folder.backend, engine="sherpa-onnx", timeout=5,
        request={"voice": "gamma", "language": None},
    )
    assert folder.loads == ["gamma"]


def test_a_model_installed_mid_render_does_not_change_the_audiobook_voice(folder, monkeypatch):
    from api.routers import audiobook
    from services import tts_backend

    spoken = []
    folder.backend.generate = lambda text, **kw: spoken.append(kw.get("voice"))
    cls = type(folder.backend)
    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "sherpa-onnx")
    monkeypatch.setattr(tts_backend, "get_backend_class", lambda _id: cls)
    monkeypatch.setattr(tts_backend, "ensure_engine_licence", lambda _cls: None)
    monkeypatch.setattr(tts_backend, "get_engine_instance", lambda _cls: folder.backend)

    info = audiobook._build_synth(None)
    folder.installed.insert(0, "alpha")
    info["synth"]("one", None)
    assert spoken == ["beta"]
    assert info["resolve"].engine_voice == "beta"
