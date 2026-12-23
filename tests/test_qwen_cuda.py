"""Exercise the CUDA adapter contract with an in-memory streaming runtime."""
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
import torch


def _current_checkpoint():
    import os
    from services.qwen_checkpoint import checkpoint_config

    return os.environ.get("VOICESTUDIO_QWEN_CUDA_MODEL"), checkpoint_config()


def test_qwen_cuda_caches_reference_and_owns_streamed_audio(tmp_path):
    from services.qwen_cuda import QwenCUDABackend

    reference = tmp_path / "reference.wav"
    sf.write(reference, np.zeros((480, 2), dtype=np.float32), 24000)
    prompts = []
    calls = []

    def create_prompt(*, ref_audio, ref_text):
        samples, rate = ref_audio
        assert samples.shape == (480,)
        assert rate == 24000
        prompts.append(ref_text)
        return ref_text

    def generate_stream(**kw):
        calls.append(kw)
        # The runtime can reuse the same NumPy buffer for consecutive chunks.
        buffer = np.array([0.1, 0.2], dtype=np.float32)
        yield buffer, 24000, {}
        buffer[:] = [0.3, 0.4]
        yield buffer, 24000, {}

    engine = QwenCUDABackend()
    engine._loaded_checkpoint = _current_checkpoint()
    engine._model = SimpleNamespace(
        model=SimpleNamespace(create_voice_clone_prompt=create_prompt),
        generate_voice_clone_streaming=generate_stream,
    )
    kwargs = dict(ref_audio=reference, ref_text="Reference", language="en")
    first = engine.generate("First.", **kwargs)
    chunks = list(engine.stream_audio("Second.", **kwargs))

    torch.testing.assert_close(first, torch.tensor([[0.1, 0.2, 0.3, 0.4]]))
    torch.testing.assert_close(chunks[0], torch.tensor([[0.1, 0.2]]))
    assert prompts == ["Reference"]
    assert [call["text"] for call in calls] == ["First.", "Second."]
    assert all("max_new_tokens" not in call for call in calls)
    assert all(call["voice_clone_prompt"] == "Reference" and call["language"] == "English"
               for call in calls)


def test_qwen_cuda_reports_missing_or_unreadable_reference(tmp_path):
    from services.qwen_cuda import QwenCUDABackend
    from services.tts_backend import TTSInputError

    engine = QwenCUDABackend()
    with pytest.raises(TTSInputError, match="reference and transcript"):
        next(engine.stream_audio("Hello."))

    reference = tmp_path / "reference.wav"
    with pytest.raises(TTSInputError, match="missing or unreadable"):
        next(engine.stream_audio("Hello.", ref_audio=reference, ref_text="Reference"))

    reference.write_bytes(b"invalid audio")
    engine._loaded_checkpoint = _current_checkpoint()
    engine._model = SimpleNamespace()
    with pytest.raises(TTSInputError, match="could not be decoded"):
        next(engine.stream_audio("Hello.", ref_audio=reference, ref_text="Reference"))


def test_qwen_cuda_ready_does_not_wait_for_generation_lock():
    from services.qwen_cuda import QwenCUDABackend

    engine = QwenCUDABackend()
    engine._loaded_checkpoint = _current_checkpoint()
    engine._model = SimpleNamespace()

    class HeldByStream:
        def __enter__(self):
            pytest.fail("Warm readiness must not enter the generation lock")

    engine._lock = HeldByStream()
    engine.ensure_ready()


def test_qwen_cuda_buffered_generation_retries_while_native_stream_holds_engine(tmp_path):
    from services.qwen_cuda import QwenCUDABackend

    from services.model_manager import GpuPoolBusyError

    reference = tmp_path / "reference.wav"
    sf.write(reference, np.zeros(480, dtype=np.float32), 24000)

    def generate_stream(**kw):
        yield np.ones(2, dtype=np.float32), 24000, {}

    engine = QwenCUDABackend()
    engine._loaded_checkpoint = _current_checkpoint()
    engine._model = SimpleNamespace(
        model=SimpleNamespace(create_voice_clone_prompt=lambda **kwargs: None),
        generate_voice_clone_streaming=generate_stream,
    )
    kwargs = dict(ref_audio=reference, ref_text="Reference")
    stream = engine.stream_audio("First.", **kwargs)
    try:
        next(stream)
        with pytest.raises(GpuPoolBusyError) as busy:
            engine.generate("Competing buffered request.", **kwargs)
        assert busy.value.retry_after == 1
    finally:
        stream.close()
    torch.testing.assert_close(engine.generate("After disconnect.", **kwargs), torch.ones(1, 2))


def _loaded_engine():
    from services.qwen_cuda import QwenCUDABackend

    def generate_stream(**kw):
        for value in (1.0, 2.0, 3.0):
            yield np.full(2, value, dtype=np.float32), 24000, {}

    engine = QwenCUDABackend()
    engine._loaded_checkpoint = _current_checkpoint()
    engine._model = SimpleNamespace(
        model=SimpleNamespace(create_voice_clone_prompt=lambda **kwargs: None),
        generate_voice_clone_streaming=generate_stream,
    )
    return engine


def test_qwen_cuda_second_native_stream_is_busy_without_blocking(tmp_path):
    from services.model_manager import GpuPoolBusyError

    reference = tmp_path / "reference.wav"
    sf.write(reference, np.zeros(480, dtype=np.float32), 24000)
    engine = _loaded_engine()
    kwargs = dict(ref_audio=reference, ref_text="Reference")
    active = engine.stream_audio("First.", **kwargs)
    try:
        next(active)
        # A blocking acquire would hang here; the busy error must be immediate.
        with pytest.raises(GpuPoolBusyError) as busy:
            next(engine.stream_audio("Second.", **kwargs))
        assert busy.value.retry_after == 1
    finally:
        active.close()


def test_qwen_cuda_releases_the_lock_when_the_client_cancels_mid_stream(tmp_path):
    reference = tmp_path / "reference.wav"
    sf.write(reference, np.zeros(480, dtype=np.float32), 24000)
    engine = _loaded_engine()
    kwargs = dict(ref_audio=reference, ref_text="Reference")
    stream = engine.stream_audio("Cancelled.", **kwargs)
    next(stream)
    assert engine._lock.locked()
    stream.close()  # What a disconnect does to the abandoned generator.
    assert not engine._lock.locked()
    assert len(list(engine.stream_audio("Next.", **kwargs))) == 3


def _checkpoint(tmp_path, monkeypatch, **config):
    import json

    folder = tmp_path / "checkpoint"
    folder.mkdir(exist_ok=True)
    (folder / "config.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setenv("VOICESTUDIO_QWEN_CUDA_MODEL", str(folder))
    return folder


def _streaming(name, calls):
    def generate(**kw):
        calls.append((name, kw))
        yield np.ones(2, dtype=np.float32), 24000, {}
    return generate


def test_qwen_cuda_reads_the_checkpoint_type_without_loading(tmp_path, monkeypatch):
    """#4695: capabilities follow the checkpoint's own config.json."""
    from services.qwen_cuda import QwenCUDABackend
    from services.tts_backend import preset_voices_of, voice_design_support

    _checkpoint(tmp_path, monkeypatch, tts_model_type="base")
    assert QwenCUDABackend.supports_cloning is True
    assert voice_design_support(QwenCUDABackend) is False
    assert preset_voices_of(QwenCUDABackend) == []

    _checkpoint(tmp_path, monkeypatch, tts_model_type="voice_design")
    assert QwenCUDABackend.supports_cloning is False
    assert voice_design_support(QwenCUDABackend) is True
    assert QwenCUDABackend.instruct_directs_delivery is True
    assert QwenCUDABackend.display_name == "Qwen3-TTS VoiceDesign"

    _checkpoint(tmp_path, monkeypatch, tts_model_type="custom_voice",
                talker_config={"spk_id": {"serena": 0, "ryan": 1}})
    assert preset_voices_of(QwenCUDABackend) == ["serena", "ryan"]
    assert QwenCUDABackend.DEFAULT_VOICE == "serena"
    assert QwenCUDABackend.supports_cloning is False

    _checkpoint(tmp_path, monkeypatch, tts_model_type="something_new")
    ok, reason = QwenCUDABackend.is_available()
    assert ok is False and "not supported" in reason


def test_qwen_cuda_voice_design_passes_the_description(tmp_path, monkeypatch):
    from services.qwen_cuda import QwenCUDABackend
    from services.tts_backend import TTSInputError

    _checkpoint(tmp_path, monkeypatch, tts_model_type="voice_design")
    calls = []
    engine = QwenCUDABackend()
    engine._loaded_checkpoint = _current_checkpoint()
    engine._model = SimpleNamespace(
        generate_voice_design_streaming=_streaming("design", calls),
        generate_voice_clone_streaming=_streaming("clone", calls),
    )
    with pytest.raises(TTSInputError, match="description"):
        engine.generate("Hello.")
    out = engine.generate("Hello.", instruct="A warm, low voice.", language="pt")
    torch.testing.assert_close(out, torch.ones(1, 2))
    assert calls == [("design", dict(text="Hello.", instruct="A warm, low voice.",
                                     language="Portuguese", chunk_size=8, non_streaming_mode=True))]


def test_qwen_cuda_custom_voice_uses_a_checkpoint_speaker(tmp_path, monkeypatch):
    from services.qwen_cuda import QwenCUDABackend
    from services.tts_backend import TTSInputError

    _checkpoint(tmp_path, monkeypatch, tts_model_type="custom_voice",
                talker_config={"spk_id": {"serena": 0, "ryan": 1}})
    calls = []
    engine = QwenCUDABackend()
    engine._loaded_checkpoint = _current_checkpoint()
    engine._model = SimpleNamespace(generate_custom_voice_streaming=_streaming("custom", calls))
    engine.generate("Hi.", voice="ryan", instruct="Cheerful.")
    engine.generate("Hi.")
    with pytest.raises(TTSInputError, match="serena, ryan"):
        engine.generate("Hi.", voice="nobody")
    assert [(c[1]["speaker"], c[1]["instruct"]) for c in calls] == [("ryan", "Cheerful."), ("serena", None)]


def test_custom_voice_direction_is_not_refused_as_voice_design(tmp_path, monkeypatch):
    """Greptile on #4788: /generate's conditioning guard treated a CustomVoice
    delivery direction as unsupported voice design and returned 422."""
    from api.routers import generation
    from services.qwen_cuda import QwenCUDABackend

    _checkpoint(tmp_path, monkeypatch, tts_model_type="custom_voice",
                talker_config={"spk_id": {"serena": 0}})
    assert generation._conditioning_refusal(QwenCUDABackend, instruct="Cheerful.") is None
    # Inventing a timbre still needs a design-capable engine.
    assert "can't design" in generation._conditioning_refusal(
        QwenCUDABackend, instruct="Cheerful.", design_recipe="female, low pitch")

    _checkpoint(tmp_path, monkeypatch, tts_model_type="base")
    assert "can't design" in generation._conditioning_refusal(QwenCUDABackend, instruct="Cheerful.")


def test_qwen_cuda_rereads_a_config_rewritten_within_one_timestamp_tick(tmp_path, monkeypatch):
    """A rewrite that keeps the old modification time must not serve stale capabilities."""
    import os

    from services.qwen_cuda import checkpoint_variant

    folder = _checkpoint(tmp_path, monkeypatch, tts_model_type="base")
    config = folder / "config.json"
    mtime = config.stat().st_mtime_ns
    assert checkpoint_variant() == "base"
    _checkpoint(tmp_path, monkeypatch, tts_model_type="voice_design")
    os.utime(config, ns=(mtime, mtime))
    assert checkpoint_variant() == "voice_design"


def test_non_cloning_qwen_rejects_saved_reference(tmp_path, monkeypatch):
    from services.qwen_cuda import QwenCUDABackend, TTSInputError

    for variant in ("voice_design", "custom_voice"):
        _checkpoint(tmp_path, monkeypatch, tts_model_type=variant)
        with pytest.raises(TTSInputError, match="Base"):
            next(QwenCUDABackend().stream_audio("hello", ref_audio="a.wav", ref_text="a", instruct="warm"))


def test_small_custom_voice_has_no_direction_even_after_equal_size_rewrite(tmp_path, monkeypatch):
    import os
    from services.qwen_cuda import QwenCUDABackend, TTSInputError

    config = _checkpoint(tmp_path, monkeypatch, tts_model_type="custom_voice", tts_model_size="1b7") / "config.json"
    stamp = config.stat().st_mtime_ns
    assert QwenCUDABackend.instruct_directs_delivery
    _checkpoint(tmp_path, monkeypatch, tts_model_type="custom_voice", tts_model_size="0b6")
    os.utime(config, ns=(stamp, stamp))
    assert not QwenCUDABackend.instruct_directs_delivery
    from api.routers import generation

    _checkpoint(tmp_path, monkeypatch, tts_model_type="custom_voice", tts_model_size="0b6",
                talker_config={"spk_id": {"serena": 0}})
    assert "delivery direction" in generation._conditioning_refusal(QwenCUDABackend, instruct="warm")
    with pytest.raises(TTSInputError, match="direction"):
        next(QwenCUDABackend().stream_audio("hi", instruct="warm"))


def test_configured_qwen_invalid_metadata_is_not_base(tmp_path, monkeypatch):
    from services.qwen_cuda import QwenCUDABackend, checkpoint_variant

    monkeypatch.setenv("VOICESTUDIO_QWEN_CUDA_MODEL", str(tmp_path))
    config = tmp_path / "config.json"
    for content in (None, "{", "[]", "null"):
        if content is not None:
            config.write_text(content, encoding="utf-8")
        assert checkpoint_variant() is None
        assert not QwenCUDABackend.supports_cloning
        assert not QwenCUDABackend.is_available()[0]
        assert QwenCUDABackend.display_name == "Qwen3-TTS"
    config.write_text("{}", encoding="utf-8")
    assert checkpoint_variant() == "base"


def test_qwen_reloads_on_checkpoint_change_and_rejects_invalid_config(tmp_path, monkeypatch):
    import sys
    from services.qwen_cuda import QwenCUDABackend
    from services.tts_backend import TTSInputError

    loads = []
    calls = []

    def load(path, *, local_files_only):
        assert local_files_only
        loads.append(path)
        return SimpleNamespace(
            model=SimpleNamespace(model=SimpleNamespace()),
            generate_voice_design_streaming=_streaming("design", calls),
            generate_custom_voice_streaming=_streaming("custom", calls),
        )

    monkeypatch.setitem(sys.modules, "faster_qwen3_tts", SimpleNamespace(
        FasterQwen3TTS=SimpleNamespace(from_pretrained=load),
    ))
    engine = QwenCUDABackend()
    folder = _checkpoint(tmp_path, monkeypatch, tts_model_type="voice_design")
    engine.generate("Hi.", instruct="Warm")
    engine.generate("Hello.", instruct="Warm")
    engine._prompts["old"] = object()
    _checkpoint(tmp_path, monkeypatch, tts_model_type="custom_voice",
                talker_config={"spk_id": {"ryan": 1}})
    engine.generate("Hello.", voice="ryan")
    assert loads == [str(folder), str(folder)]
    assert not engine._prompts
    (folder / "config.json").write_text("{", encoding="utf-8")
    with pytest.raises(TTSInputError, match="checkpoint"):
        engine.generate("Hi.", ref_audio="invalid.wav", ref_text="Hi.")
    assert len(calls) == 3


def test_blended_prompt_interpolates_two_native_speaker_vectors(tmp_path):
    from services.qwen_cuda import QwenCUDABackend

    first, second = tmp_path / "a.wav", tmp_path / "b.wav"
    sf.write(first, np.full(24000, .1, dtype=np.float32), 24000)
    sf.write(second, np.full(24000, .3, dtype=np.float32), 24000)
    encodes = []
    prompts = []

    def encode(*, ref_audio, x_vector_only_mode):
        assert x_vector_only_mode
        samples, rate = ref_audio
        assert rate == 24000
        emb = torch.tensor([1., 3.]) if samples.mean() < .2 else torch.tensor([5., 7.])
        encodes.append(emb)
        return [SimpleNamespace(ref_spk_embedding=emb)]

    def stream(**kwargs):
        prompts.append(kwargs["voice_clone_prompt"])
        yield np.array([.1, .2], dtype=np.float32), 24000, {}

    engine = QwenCUDABackend()
    engine._loaded_checkpoint = _current_checkpoint()
    engine._model = SimpleNamespace(model=SimpleNamespace(create_voice_clone_prompt=encode),
                                    generate_voice_clone_streaming=stream)
    kwargs = {"ref_audio": first, "blend_ref_audio": second}
    engine.generate("Words", **kwargs, blend_weight=.25)
    engine.generate("Other words", **kwargs, blend_weight=.75)
    assert len(encodes) == 2
    torch.testing.assert_close(prompts[0]["ref_spk_embedding"][0], torch.tensor([2., 4.]))
    torch.testing.assert_close(prompts[1]["ref_spk_embedding"][0], torch.tensor([4., 6.]))
    assert prompts[0]["ref_code"] == [None] and prompts[0]["icl_mode"] == [False]
