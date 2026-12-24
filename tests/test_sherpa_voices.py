"""Several installed Sherpa-ONNX voices and speakers, and Kokoro models (#4833, #4702).

No model is downloaded: ONNX files here are only a metadata header, and
``sherpa_onnx`` is a recorder.
"""
import importlib.metadata
import json
import pathlib
import subprocess
import sys
import threading
import types

import pytest

from services import sherpa_voices
from services import tts_backend

Sherpa = tts_backend.SherpaOnnxBackend


def onnx_bytes(**metadata):
    def field(tag, payload):
        length, out = len(payload), bytearray([tag])
        while length >= 0x80:
            out.append(length & 0x7F | 0x80)
            length >>= 7
        out.append(length)
        return bytes(out) + payload

    # ir_version, then a graph to skip over, then metadata_props (field 14).
    body = b"\x08\x08" + field(0x3A, b"g" * 300)
    for key, value in metadata.items():
        body += field(0x72, field(0x0A, key.encode()) + field(0x12, str(value).encode()))
    return body


def piper(folder, name, *, rate=22050, speakers=None, directory=None):
    path = folder / (directory or name)
    path.mkdir(parents=True)
    (path / f"{name}.onnx").write_bytes(onnx_bytes(sample_rate=rate))
    config = {"audio": {"sample_rate": rate}, "num_speakers": len(speakers or []) or 1,
              "speaker_id_map": {s: i for i, s in enumerate(speakers or [])}}
    (path / f"{name}.onnx.json").write_text(json.dumps(config), encoding="utf-8")
    (path / "tokens.txt").write_text("t", encoding="utf-8")
    return path


def kokoro(folder, name="kokoro-multi-lang", *, names=("af_heart", "pf_dora"), model_type="kokoro"):
    path = folder / name
    (path / "espeak-ng-data").mkdir(parents=True)
    metadata = {"model_type": model_type, "n_speakers": len(names), "sample_rate": 24000}
    if names and names[0]:
        metadata["speaker_names"] = ",".join(names)
    (path / "model.onnx").write_bytes(onnx_bytes(**metadata))
    for item in ("voices.bin", "tokens.txt", "lexicon-us-en.txt", "lexicon-gb-en.txt",
                 "lexicon-zh.txt"):
        (path / item).write_text("x", encoding="utf-8")
    return path


@pytest.fixture
def sherpa(monkeypatch):
    loaded, rendered = [], []

    class Tts:
        def __init__(self, config):
            self.model = getattr(config.model, "kokoro", None) or config.model.vits
            self.sample_rate = sherpa_voices.describe(
                str(pathlib.Path(self.model.model).parent)).sample_rate
            loaded.append(self.model)

        def generate(self, text, sid=0, speed=1.0):
            rendered.append((self.model.model, sid))
            return types.SimpleNamespace(samples=[0.0] * self.sample_rate)

    module = types.ModuleType("sherpa_onnx")
    for name in ("OfflineTtsConfig", "OfflineTtsModelConfig", "OfflineTtsVitsModelConfig",
                 "OfflineTtsKokoroModelConfig"):
        setattr(module, name, lambda **kw: types.SimpleNamespace(**kw))
    module.OfflineTts = Tts
    monkeypatch.setitem(sys.modules, "sherpa_onnx", module)
    return types.SimpleNamespace(loaded=loaded, rendered=rendered)


def use(monkeypatch, path):
    monkeypatch.setenv("OMNIVOICE_SHERPA_MODEL", str(path))


def test_a_folder_lists_every_model_and_speaker_as_a_voice(tmp_path, monkeypatch):
    piper(tmp_path, "de_DE-thorsten", speakers=["amused", "neutral"])
    piper(tmp_path, "de_DE-kerstin")
    piper(tmp_path, "Stimme-Jürgen")
    (tmp_path / "broken").mkdir()
    ambiguous = piper(tmp_path, "two-graphs")
    (ambiguous / "other.onnx").write_bytes(b"")
    use(monkeypatch, tmp_path)

    assert tts_backend.preset_voices_of(Sherpa) == [
        "de_DE-kerstin", "de_DE-thorsten · amused", "de_DE-thorsten · neutral", "Stimme-Jürgen",
    ]
    assert Sherpa.DEFAULT_VOICE == "de_DE-kerstin"
    assert all(str(tmp_path) not in voice for voice in Sherpa.PRESET_VOICES)


def test_listing_voices_never_imports_sherpa(tmp_path, monkeypatch):
    piper(tmp_path, "voice")
    use(monkeypatch, tmp_path)
    monkeypatch.setitem(sys.modules, "sherpa_onnx", None)  # any import raises

    assert Sherpa.PRESET_VOICES == ["voice"]
    assert Sherpa().sample_rate == 22050


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_the_folder_scan_stays_inside_the_folder(tmp_path, monkeypatch):
    outside = piper(tmp_path / "elsewhere", "private")
    folder = tmp_path / "voices"
    inside = piper(folder, "mine")
    (folder / "linked-dir").symlink_to(outside, target_is_directory=True)
    linked_file = folder / "linked-file"
    linked_file.mkdir()
    (linked_file / "model.onnx").symlink_to(outside / "private.onnx")
    (linked_file / "tokens.txt").write_text("t", encoding="utf-8")
    nested = folder / "deeper"
    piper(nested, "too-deep")
    use(monkeypatch, folder)

    assert inside.is_dir() and Sherpa.PRESET_VOICES == ["mine"]


def test_speakers_without_names_are_numbered_and_capped(tmp_path, monkeypatch):
    path = tmp_path / "libritts"
    path.mkdir()
    (path / "model.onnx").write_bytes(onnx_bytes(n_speakers=904, sample_rate=22050))
    use(monkeypatch, path)

    voices = Sherpa.PRESET_VOICES
    assert voices[:2] == ["libritts · Speaker 0", "libritts · Speaker 1"]
    assert len(voices) == sherpa_voices.MAX_SPEAKERS_PER_MODEL


def test_a_named_voice_loads_its_model_and_speaker(tmp_path, monkeypatch, sherpa):
    first = piper(tmp_path, "alpha")
    second = piper(tmp_path, "beta", speakers=["calm", "whisper"])
    use(monkeypatch, tmp_path)
    engine = Sherpa()

    engine.generate("hi")
    engine.generate("hi", voice="beta · whisper")
    engine.generate("hi", voice="beta · calm")
    engine.generate("hi", speaker_id=0)

    assert sherpa.rendered == [
        (str(first / "alpha.onnx"), 0), (str(second / "beta.onnx"), 1),
        (str(second / "beta.onnx"), 0), (str(first / "alpha.onnx"), 0),
    ]
    assert len(sherpa.loaded) == 3  # two speakers of one model share the load


@pytest.mark.parametrize("voice", ["gamma", "beta · shout", "../alpha"])
def test_an_unknown_voice_is_refused_not_replaced(tmp_path, monkeypatch, sherpa, voice):
    piper(tmp_path, "alpha")
    use(monkeypatch, tmp_path)

    with pytest.raises(ValueError, match="Unknown Sherpa-ONNX voice"):
        Sherpa().generate("hi", voice=voice)
    assert sherpa.rendered == []


def test_every_voice_renders_at_one_rate(tmp_path, monkeypatch, sherpa):
    piper(tmp_path, "low", rate=16000)
    piper(tmp_path, "medium", rate=22050)
    use(monkeypatch, tmp_path)
    engine = Sherpa()

    assert engine.sample_rate == 22050  # before any load
    assert engine.generate("hi", voice="low").shape == (1, 22050)  # one second
    assert engine.sample_rate == 22050


def test_a_single_model_directory_behaves_as_before(tmp_path, monkeypatch, sherpa):
    path = piper(tmp_path, "en_US-lessac", rate=16000)
    use(monkeypatch, path)
    engine = Sherpa()

    assert engine.generate("hi", speaker_id=4).shape == (1, 16000)
    assert sherpa.rendered == [(str(path / "en_US-lessac.onnx"), 4)]
    assert engine.model_identity() == "en_US-lessac"
    assert Sherpa.cache_identity() is None
    assert Sherpa.PRESET_VOICES == ["en_US-lessac"]


def test_a_folder_names_its_default_voice_in_cache_identity(tmp_path, monkeypatch):
    from api.routers import audiobook

    piper(tmp_path, "beta")
    use(monkeypatch, tmp_path)
    assert audiobook._engine_voice_identity("sherpa-onnx") == "beta"
    piper(tmp_path, "alpha")  # a new first model must not replay beta's audio
    assert Sherpa().model_identity() == "alpha"
    assert audiobook._engine_voice_identity("sherpa-onnx") == "alpha"
    assert audiobook._engine_voice_identity("omnivoice") is None


def test_a_voice_switch_waits_for_the_running_render(tmp_path, monkeypatch, sherpa):
    piper(tmp_path, "alpha")
    piper(tmp_path, "beta")
    use(monkeypatch, tmp_path)
    engine = Sherpa()
    engine.generate("hi")
    entered, release = threading.Event(), threading.Event()
    running = engine._tts
    original = running.generate

    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    running.generate = slow
    first = threading.Thread(target=engine.generate, args=("one",))
    second = threading.Thread(target=engine.generate, args=("two",), kwargs={"voice": "beta"})
    first.start()
    assert entered.wait(5)
    second.start()
    second.join(0.2)
    assert second.is_alive() and engine._tts is running
    release.set()
    first.join(5)
    second.join(5)
    assert [pathlib.Path(m).stem for m, _ in sherpa.rendered] == ["alpha", "alpha", "beta"]


def test_kokoro_loads_with_its_voices_and_language(tmp_path, monkeypatch, sherpa):
    path = kokoro(tmp_path)
    use(monkeypatch, tmp_path)
    assert Sherpa.PRESET_VOICES == ["kokoro-multi-lang · af_heart", "kokoro-multi-lang · pf_dora"]
    engine = Sherpa()

    engine.generate("olá", voice="kokoro-multi-lang · pf_dora")

    config = sherpa.loaded[-1]
    assert config.voices == str(path / "voices.bin")
    assert config.data_dir == str(path / "espeak-ng-data")
    assert config.lang == "pt-br"
    assert "lexicon-us-en.txt" in config.lexicon and "lexicon-gb-en" not in config.lexicon
    assert sherpa.rendered == [(str(path / "model.onnx"), 1)]

    engine.generate("hello", voice="kokoro-multi-lang · pf_dora", language="English")
    assert sherpa.loaded[-1].lang == "en-us"


def test_kokoro_without_names_uses_speaker_numbers(tmp_path, monkeypatch):
    path = kokoro(tmp_path, names=("", ""))
    use(monkeypatch, path)
    assert Sherpa.PRESET_VOICES == [
        "kokoro-multi-lang · Speaker 0", "kokoro-multi-lang · Speaker 1",
    ]


def test_a_kitten_model_is_not_loaded_as_kokoro(tmp_path, monkeypatch, sherpa):
    kitten = kokoro(tmp_path / "folder", "kitten-nano", model_type="kitten-tts")
    use(monkeypatch, tmp_path / "folder")
    assert Sherpa.PRESET_VOICES == []
    use(monkeypatch, kitten)
    with pytest.raises(RuntimeError, match="Kitten"):
        Sherpa().generate("hi")
    assert sherpa.loaded == []


@pytest.mark.parametrize("name,code,expected", [
    ("bf_emma", "en", "en-gb"), ("af_heart", None, "en-us"), ("af_heart", "fr", "fr-fr"),
    (None, "zh", "cmn"), (None, None, ""), ("Speaker", "xx", ""),
])
def test_espeak_language(name, code, expected):
    assert sherpa_voices.espeak_lang(name, code) == expected


def test_config_argument_names_match_the_installed_package(tmp_path, monkeypatch, sherpa):
    kokoro(tmp_path)
    piper(tmp_path, "vits")
    use(monkeypatch, tmp_path)
    engine = Sherpa()
    engine.generate("hi")
    engine.generate("hi", voice="vits")
    try:
        importlib.metadata.version("sherpa-onnx")
    except importlib.metadata.PackageNotFoundError:
        pytest.skip("sherpa-onnx is not installed")

    # In its own process: the native library registers its types once per process, so
    # importing it again after another test did fails.
    kokoro_config, vits_config = sherpa.loaded
    code = (
        "import json, sys, sherpa_onnx as real\n"
        "kokoro, vits = json.loads(sys.argv[1])\n"
        "real.OfflineTtsKokoroModelConfig(**kokoro)\n"
        "real.OfflineTtsVitsModelConfig(**vits)\n"
    )
    configs = json.dumps([vars(kokoro_config), vars(vits_config)])
    done = subprocess.run([sys.executable, "-c", code, configs], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr


def test_openai_speech_refuses_an_unknown_voice(tmp_path, monkeypatch, sherpa):
    from fastapi.testclient import TestClient
    import main

    piper(tmp_path, "alpha")
    use(monkeypatch, tmp_path)
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "sherpa-onnx")
    client = TestClient(main.app, client=("127.0.0.1", 50000))

    response = client.post("/v1/audio/speech", json={
        "model": "sherpa-onnx", "input": "hi", "voice": "nobody"})

    assert response.status_code == 400 and "voice" in response.text
    assert sherpa.rendered == []


@pytest.mark.parametrize("voice, sent", [
    ("alloy", None), ("Default", None), ("amy · Speaker 1", "amy · Speaker 1"),
])
def test_ws_tts_treats_openai_names_as_the_default_voice(voice, sent):
    """Clients that always send "alloy" worked before Sherpa named its voices."""
    from api.routers.tts_stream import build_stream_kwargs

    assert build_stream_kwargs({"text": "hi", "voice": voice}).get("voice") == sent


def test_a_speaker_named_like_a_fallback_label_hides_nobody(tmp_path, monkeypatch):
    path = piper(tmp_path, "duo", speakers=["a", "b"])
    config = json.loads((path / "duo.onnx.json").read_text(encoding="utf-8"))
    config["speaker_id_map"] = {"Speaker 1": 0}
    (path / "duo.onnx.json").write_text(json.dumps(config), encoding="utf-8")
    voices = sherpa_voices.catalogue(str(tmp_path)).voices()
    assert {name: sid for name, (_, sid) in voices.items()} == {
        "duo · Speaker 1": 0, "duo · Speaker 1 (#1)": 1}


def test_a_folder_named_like_a_reserved_voice_stays_selectable(tmp_path, monkeypatch, sherpa):
    from api.routers import openai_compat

    for name in ("alpha", "default", "Nova"):
        piper(tmp_path, name)
    use(monkeypatch, tmp_path)
    voices = tts_backend.preset_voices_of(Sherpa)
    assert voices == ["alpha", "default · Speaker 0", "Nova · Speaker 0"]
    assert not any(openai_compat._name_is_reserved(voice) for voice in voices)
    assert openai_compat._OPENAI_VOICE_ALIASES < sherpa_voices.RESERVED_NAMES
    Sherpa().generate("hi", voice="default · Speaker 0")
    assert pathlib.Path(sherpa.rendered[-1][0]).parent.name == "default"


@pytest.mark.parametrize("voice", ["beta", " beta "])
def test_openai_speech_prefers_a_listed_preset_to_a_profile_name(tmp_path, monkeypatch, sherpa, voice):
    """A profile that shares a preset's name used to select the first model (#4909)."""
    from fastapi.testclient import TestClient
    import main
    from api.routers import openai_compat
    from services import tts_backend

    # A fresh engine: the process-wide one remembers an earlier test's folder.
    monkeypatch.setattr(tts_backend, "_ENGINE_INSTANCES", {})
    piper(tmp_path, "alpha")
    piper(tmp_path, "beta")
    use(monkeypatch, tmp_path)
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "sherpa-onnx")
    monkeypatch.setattr(openai_compat, "_resolve_voice_profile", lambda _voice: {
        "id": "p1", "is_locked": 0, "locked_audio_path": None, "ref_audio_path": None,
        "ref_text": None, "instruct": None, "seed": None})
    client = TestClient(main.app, client=("127.0.0.1", 50000))

    response = client.post("/v1/audio/speech", json={
        "model": "sherpa-onnx", "input": "hi", "voice": voice})

    assert response.status_code == 200, response.text
    # Warmup and render both used the requested model only.
    assert [pathlib.Path(m.model).parent.name for m in sherpa.loaded] == ["beta"]
