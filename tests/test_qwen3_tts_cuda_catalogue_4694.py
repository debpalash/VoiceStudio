"""Qwen3-TTS on CUDA is discoverable and installs into its own venv (#4694).

Before: the CUDA ``qwen3-tts`` engine had no catalogue row and no installer,
so a Linux/NVIDIA user could only find it by hand, and the documented manual
``pip install faster-qwen3-tts`` replaced the server's transformers/accelerate
(shadowing the shared environment). Now the Model Catalogue offers the weights
on CUDA hosts, the one-click installer gives the engine its own venv, and the
engine runs from that venv in a sidecar.
"""
import base64
import importlib.util
import io
import json
import sys
import struct
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
import yaml

ROOT = Path(__file__).resolve().parents[1]
REPO = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
_MAIN = ROOT / "backend/engines/qwen3_tts_cuda_subprocess/main.py"


def test_catalogue_offers_the_cuda_base_checkpoint_on_cuda_hosts():
    catalogue = yaml.safe_load((ROOT / "backend/config/models.yaml").read_text(encoding="utf-8"))
    entry = next((m for m in catalogue["models"] if m["repo_id"] == REPO), None)
    assert entry is not None, "Qwen3-TTS CUDA weights must have a Model Catalogue row"
    assert entry["engines"] == ["qwen3-tts"]
    assert entry["platforms"] == ["cuda"]
    assert "speech_tokenizer/model.safetensors" in entry["required_files"]


def test_catalogue_download_is_pinned():
    from services.hf_revisions import revision_for

    assert revision_for(REPO) == "fd4b254389122332181a7c3db7f27e918eec64e3"


def test_installer_isolates_the_engine_with_the_pins_it_needs():
    from engines import qwen3_tts_cuda_subprocess as engine
    from services import sidecar_install as si

    spec = si.get_spec("qwen3-tts")
    assert spec is not None
    assert spec.env_var == engine.VENV_ENV_VAR
    assert spec.has_source is False
    assert "transformers==5.15.1" in spec.install_args
    assert "accelerate==1.12.0" in spec.install_args
    assert any(arg.startswith("faster-qwen3-tts==") for arg in spec.install_args)
    assert spec.torch_pins == ("torch==2.10.0", "torchaudio==2.10.0")


@pytest.mark.parametrize(
    ("family", "platform", "ok"),
    [("cuda", "linux", True), ("cuda", "win32", True), ("mps", "darwin", False),
     ("cpu", "linux", False), ("rocm", "linux", False)],
)
def test_install_is_offered_only_on_nvidia_linux_and_windows(monkeypatch, family, platform, ok):
    from services import sidecar_install as si

    monkeypatch.setattr(si, "_host_family", lambda: family)
    monkeypatch.setattr(si, "_nvidia_compute_major", lambda: 8)
    monkeypatch.setattr(si.sys, "platform", platform)
    assert si.get_spec("qwen3-tts").host_supported()[0] is ok


def test_engine_resolves_to_its_own_venv_once_installed(monkeypatch, tmp_path):
    from engines import qwen3_tts_cuda_subprocess as engine
    from services import tts_backend
    from services.qwen_cuda import QwenCUDABackend

    monkeypatch.setattr(engine, "own_venv_python", lambda: None)
    assert tts_backend._effective_backend_class("qwen3-tts", QwenCUDABackend) is QwenCUDABackend
    monkeypatch.setattr(engine, "own_venv_python", lambda: tmp_path / "python")
    resolved = tts_backend._effective_backend_class("qwen3-tts", QwenCUDABackend)
    assert resolved is engine.QwenCUDASubprocessBackend


def test_install_hint_and_docs_point_at_the_catalogue_not_a_shared_pip_install():
    from services import tts_backend

    assert "Model Catalogue" in tts_backend._INSTALL_HINTS["qwen3-tts"]
    assert tts_backend._ENGINE_DOCS["qwen3-tts"] == "docs/engines/qwen3-tts.md"
    doc = (ROOT / "docs/engines/qwen3-tts.md").read_text(encoding="utf-8")
    assert "separate Python environment" in doc


def test_sidecar_languages_match_the_in_process_engine():
    from services.qwen_cuda import QwenCUDABackend

    spec = importlib.util.spec_from_file_location("qwen3_sidecar_lang", _MAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.LANGUAGES == QwenCUDABackend.languages


def test_availability_names_the_missing_step(monkeypatch, tmp_path):
    from engines import qwen3_tts_cuda_subprocess as engine

    cls = engine.QwenCUDASubprocessBackend
    monkeypatch.setattr(engine, "own_venv_python", lambda: None)
    assert "Install Qwen3-TTS" in cls.is_available()[1]
    monkeypatch.setattr(engine, "own_venv_python", lambda: tmp_path / "python")
    monkeypatch.setattr(engine, "_host_has_cuda", lambda: True)
    monkeypatch.setattr(engine, "local_model_dir", lambda: None)
    ok, reason = cls.is_available()
    assert not ok and "weights" in reason
    monkeypatch.setattr(engine, "local_model_dir", lambda: str(tmp_path))
    assert cls.is_available() == (True, "ready")


def test_operator_checkpoint_folder_wins(monkeypatch, tmp_path):
    from engines import qwen3_tts_cuda_subprocess as engine

    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv(engine.MODEL_ENV_VAR, str(tmp_path))
    assert engine.local_model_dir() == str(tmp_path)
    monkeypatch.setenv(engine.MODEL_ENV_VAR, str(tmp_path / "missing"))
    assert engine.local_model_dir() is None


def test_generate_refuses_pacing_controls_before_spawning(monkeypatch):
    from engines import qwen3_tts_cuda_subprocess as engine
    from services.tts_backend import TTSInputError

    backend = engine.QwenCUDASubprocessBackend.__new__(engine.QwenCUDASubprocessBackend)
    with pytest.raises(TTSInputError, match="default speed"):
        backend.generate("hi", speed=1.2, ref_audio="x.wav", ref_text="t")
    with pytest.raises(TTSInputError, match="reference and transcript"):
        backend.generate("hi", ref_audio="x.wav")


# ── the sidecar against a fake faster_qwen3_tts runtime ──────────────────


def _frames(raw: bytes) -> list[dict]:
    out, i = [], 0
    while i < len(raw):
        (n,) = struct.unpack("!I", raw[i:i + 4])
        out.append(json.loads(raw[i + 4:i + 4 + n]))
        i += 4 + n
    return out


def test_sidecar_clones_with_a_cached_prompt_and_returns_pcm(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("qwen3_sidecar_main", _MAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    prompts, calls = [], []

    class Inner:
        def create_voice_clone_prompt(self, *, ref_audio, ref_text):
            prompts.append(ref_text)
            samples, rate = ref_audio
            assert samples.ndim == 1 and rate == 24000
            return "prompt"

    class Engine:
        model = Inner()

        def generate_voice_clone_streaming(self, **kw):
            calls.append(kw)
            buffer = np.array([0.25, -0.25], dtype=np.float32)
            yield buffer, 24000, {}
            buffer[:] = 0.5  # a runtime may reuse its buffer for the next chunk
            yield buffer[:1], 24000, {}

    module._MODEL, module._MODEL_DIR = Engine(), str(tmp_path)
    reference = tmp_path / "ref.wav"
    sf.write(reference, np.zeros((240, 2), dtype=np.float32), 24000)
    out = io.BytesIO()
    msg = {"op": "synthesize", "text": "hello", "ref_audio": str(reference),
           "ref_text": "a transcript", "language": "de", "model_dir": str(tmp_path),
           "audio_format": "f32le"}
    module._handle_synthesize(dict(msg), out)
    module._handle_synthesize(dict(msg), out)

    audio = [f for f in _frames(out.getvalue()) if f["op"] == "audio"]
    assert len(audio) == 2 and audio[0]["n_samples"] == 3 and audio[0]["sample_rate"] == 24000
    samples = np.frombuffer(base64.b64decode(audio[0]["audio_pcm_b64"]), dtype=np.float32)
    assert samples.tolist() == [0.25, -0.25, 0.5]
    assert prompts == ["a transcript"], "the reference prompt is built once and reused"
    assert calls[0]["language"] == "German" and calls[0]["voice_clone_prompt"] == "prompt"


def test_sidecar_refuses_a_url_reference(tmp_path):
    spec = importlib.util.spec_from_file_location("qwen3_sidecar_url", _MAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with pytest.raises(ValueError, match="local file path"):
        module._handle_synthesize({"text": "hi", "ref_audio": "https://x/y.wav", "ref_text": "t",
                                   "model_dir": str(tmp_path)}, io.BytesIO())


def test_missing_reference_is_an_input_error_not_a_sidecar_failure(tmp_path):
    from engines import qwen3_tts_cuda_subprocess as engine
    from services.tts_backend import TTSInputError

    backend = engine.QwenCUDASubprocessBackend.__new__(engine.QwenCUDASubprocessBackend)
    with pytest.raises(TTSInputError, match="missing or unreadable"):
        backend.generate("hi", ref_audio=str(tmp_path / "gone.wav"), ref_text="t")


def test_pre_volta_nvidia_cards_get_no_install_button(monkeypatch):
    from services import sidecar_install as si

    monkeypatch.setattr(si, "_host_family", lambda: "cuda")
    monkeypatch.setattr(si.sys, "platform", "linux")
    monkeypatch.setattr(si, "_nvidia_compute_major", lambda: 6)
    ok, reason = si.get_spec("qwen3-tts").host_supported()
    assert not ok and "Volta" in reason
    monkeypatch.setattr(si, "_nvidia_compute_major", lambda: 8)
    assert si.get_spec("qwen3-tts").host_supported() == (True, "")


def test_a_manual_app_env_install_does_not_hide_the_isolated_installer(monkeypatch):
    import importlib.util as util

    from services import sidecar_install as si

    real = util.find_spec
    monkeypatch.setattr(util, "find_spec", lambda name, *a: object() if name == "faster_qwen3_tts" else real(name, *a))
    monkeypatch.delenv("OMNIVOICE_QWEN3_TTS_DIR", raising=False)
    assert si.get_spec("qwen3-tts").installed_probe() is False


def test_cached_in_process_engine_is_replaced_once_its_venv_exists(monkeypatch, tmp_path):
    from engines import qwen3_tts_cuda_subprocess as engine
    from services import tts_backend

    from services.qwen_cuda import QwenCUDABackend

    stale = QwenCUDABackend()
    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "qwen3-tts")
    monkeypatch.setattr(tts_backend, "ensure_engine_licence", lambda cls: None)
    monkeypatch.setattr(tts_backend, "_retire_engine", lambda inst: None)
    monkeypatch.setattr(tts_backend, "_active_instance", stale)
    monkeypatch.setattr(tts_backend, "_active_instance_id", "qwen3-tts")
    monkeypatch.setattr(engine, "own_venv_python", lambda: tmp_path / "python")
    fresh = tts_backend.get_active_tts_backend()
    assert type(fresh) is engine.QwenCUDASubprocessBackend


def test_corrupt_reference_rejected_before_model_lookup(tmp_path, monkeypatch):
    from engines import qwen3_tts_cuda_subprocess as engine
    from services.tts_backend import TTSInputError

    monkeypatch.setattr(engine, "local_model_dir", lambda: pytest.fail("looked up the model"))
    clip = tmp_path / "broken.wav"
    clip.write_bytes(b"not audio")
    backend = engine.QwenCUDASubprocessBackend.__new__(engine.QwenCUDASubprocessBackend)
    with pytest.raises(TTSInputError, match="decoded"):
        backend.generate("hi", ref_audio=clip, ref_text="t")


def test_reference_with_fallback_decoder_can_reach_sidecar(tmp_path, monkeypatch):
    from engines import qwen3_tts_cuda_subprocess as engine
    import torch
    from services import audio_io, reference_wav

    monkeypatch.setattr(reference_wav, "_cache_dir", lambda: str(tmp_path))

    clip = tmp_path / "phone.m4a"
    clip.write_bytes(b"requires fallback")
    monkeypatch.setattr(audio_io, "load_audio", lambda path: (torch.ones(1, 100), 24000))
    monkeypatch.setattr(engine, "local_model_dir", lambda: str(tmp_path))
    monkeypatch.setattr(engine.SubprocessBackend, "generate", lambda self, text, **kw: kw["ref_audio"])
    backend = engine.QwenCUDASubprocessBackend.__new__(engine.QwenCUDASubprocessBackend)
    converted = backend.generate("hi", ref_audio=clip, ref_text="t")
    assert converted.endswith(".wav")
    monkeypatch.setattr(audio_io, "load_audio", lambda _: pytest.fail("decoded twice"))
    assert backend.generate("hi", ref_audio=clip, ref_text="t") == converted


@pytest.mark.parametrize("variant", ["voice_design", "custom_voice"])
def test_installed_base_worker_does_not_override_configured_variant(monkeypatch, tmp_path, variant):
    from engines import qwen3_tts_cuda_subprocess as engine
    from services import tts_backend
    from services.qwen_cuda import QwenCUDABackend

    (tmp_path / "config.json").write_text(json.dumps({"tts_model_type": variant}))
    monkeypatch.setenv("VOICESTUDIO_QWEN_CUDA_MODEL", str(tmp_path))
    monkeypatch.setattr(engine, "own_venv_python", lambda: tmp_path / "python")
    assert tts_backend._effective_backend_class("qwen3-tts", QwenCUDABackend) is QwenCUDABackend


def test_sidecar_blend_uses_interpolated_prompt_without_reference_transcript(tmp_path):
    from types import SimpleNamespace
    import torch

    spec = importlib.util.spec_from_file_location("qwen3_sidecar_blend", _MAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    first, second = tmp_path / "a.wav", tmp_path / "b.wav"
    sf.write(first, np.full(24000, .1, dtype=np.float32), 24000)
    sf.write(second, np.full(24000, .4, dtype=np.float32), 24000)
    calls = []

    def encode(*, ref_audio, x_vector_only_mode):
        assert x_vector_only_mode is True
        samples, _ = ref_audio
        vector = torch.tensor([1., 2.]) if samples.mean() < .2 else torch.tensor([3., 4.])
        return [SimpleNamespace(ref_spk_embedding=vector)]

    def stream(**kw):
        calls.append(kw)
        yield np.array([.2], dtype=np.float32), 24000, {}

    module._MODEL = SimpleNamespace(model=SimpleNamespace(create_voice_clone_prompt=encode),
                                    generate_voice_clone_streaming=stream)
    module._MODEL_DIR = str(tmp_path)
    out = io.BytesIO()
    module._handle_synthesize({
        "text": "hello", "ref_audio": str(first), "blend_ref_audio": str(second),
        "blend_weight": .5, "model_dir": str(tmp_path),
    }, out)
    assert _frames(out.getvalue())[-1]["op"] == "audio"
    prompt = calls[0]["voice_clone_prompt"]
    torch.testing.assert_close(prompt["ref_spk_embedding"][0], torch.tensor([2., 3.]))
    assert prompt["ref_code"] == [None]


def test_blending_rejects_oversized_reference_before_encoder(tmp_path):
    from collections import OrderedDict
    from unittest.mock import Mock
    from engines.qwen3_tts_cuda_subprocess.main import blended_speaker_prompt

    ref = tmp_path / "long.wav"
    sf.write(ref, np.zeros(76 * 8000, dtype=np.float32), 8000)
    encoder = Mock()
    with pytest.raises(ValueError, match="1 and 75 seconds"):
        blended_speaker_prompt(encoder, str(ref), str(ref), .5, OrderedDict())
    encoder.model.create_voice_clone_prompt.assert_not_called()


@pytest.mark.parametrize("changed_while_loading", [False, True])
def test_the_sidecar_names_the_files_it_loaded(monkeypatch, tmp_path, changed_while_loading):
    """Finished dub lines are kept after a crash only when this proof matches."""
    import types

    import torch

    from core.model_fingerprint import model_proof
    from engines.qwen3_tts_cuda_subprocess import QwenCUDASubprocessBackend

    spec = importlib.util.spec_from_file_location("qwen3_sidecar_proof", _MAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "config.json").write_text("{}")

    class FasterQwen3TTS:
        @classmethod
        def from_pretrained(cls, _path, **_kw):
            if changed_while_loading:
                (tmp_path / "config.json").write_text('{"replaced": true}')
            encoder = types.SimpleNamespace(to=lambda **_: None)
            return types.SimpleNamespace(model=types.SimpleNamespace(
                model=types.SimpleNamespace(speaker_encoder=encoder, dtype=None)))

    monkeypatch.setitem(sys.modules, "faster_qwen3_tts", types.SimpleNamespace(FasterQwen3TTS=FasterQwen3TTS))
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setenv("VOICESTUDIO_QWEN_CUDA_MODEL", str(tmp_path))
    module._load_model(str(tmp_path), io.BytesIO())

    assert module._LOADED_PROOF == ({} if changed_while_loading else model_proof(str(tmp_path)))
    assert QwenCUDASubprocessBackend.model_folder(None) == str(tmp_path)
