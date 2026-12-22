"""A preset-voice engine points to its preset voices, never to cloning (#4907)."""
import pytest

from services import tts_backend


PRESET_ONLY = [
    tts_backend.KittenTTSBackend,
    tts_backend.Caramel2Backend,
    tts_backend.SherpaOnnxBackend,
]


@pytest.mark.parametrize("cls", PRESET_ONLY)
def test_design_refusal_points_to_preset_voices(cls, monkeypatch):
    from api.routers import generation

    monkeypatch.setattr(tts_backend, "preset_voices_of", lambda _cls: ["voice"])
    refusal = generation._conditioning_refusal(cls, instruct="a warm old man")

    assert "preset voice picker" in refusal
    assert "clone" not in refusal.lower() and "reference clip" not in refusal


@pytest.mark.parametrize("cls", PRESET_ONLY)
def test_reference_refusal_points_to_preset_voices(cls, monkeypatch):
    from api.routers import generation

    monkeypatch.setattr(tts_backend, "preset_voices_of", lambda _cls: ["voice"])
    refusal = generation._conditioning_refusal(cls, has_ref_audio=True)

    assert "preset voice picker" in refusal


def test_an_engine_without_presets_is_not_sent_to_the_picker():
    from api.routers import generation

    class Fixed:
        id = "fixed"
        supports_cloning = False
        supports_voice_design = False

    for kwargs in ({"instruct": "low"}, {"has_ref_audio": True}):
        refusal = generation._conditioning_refusal(Fixed, **kwargs)
        assert "picker" not in refusal and "clone a voice" not in refusal
