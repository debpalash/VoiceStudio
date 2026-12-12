"""Speech discovery advertises the same TTS capabilities the catalogue uses."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_speech_discovery_links_to_tts_matrix():
    from api.routers import speech_platform

    app = FastAPI()
    app.include_router(speech_platform.router)
    with TestClient(app) as client:
        for path in ("/v1/audio/capabilities", "/.well-known/voicestudio-speech"):
            response = client.get(path)
            assert response.status_code == 200
            assert response.json()["endpoints"]["tts_engine_capabilities"] == {
                "path": "/engines/tts",
                "transport": "http",
                "method": "GET",
                "protocol": "voicestudio.tts-engine-capabilities.v1",
            }


def test_tts_row_derives_capabilities_without_treating_unknowns_as_support():
    from api.public_engine_metadata import tts_engine_capabilities

    metadata = tts_engine_capabilities({
        "id": "test", "supports_cloning": None, "supports_voice_design": True,
        "supports_voice_conversion": True, "expression_caps": {
            "emotion": "direction", "tags": ["[breath]"],
        },
        "gpu_compat": ["cuda", "cpu"], "min_vram_gb": 6.0,
        "isolation_mode": "subprocess", "catalogue_language_codes": ["en", "pt"],
    })
    assert metadata == {
        "language_codes": ["en", "pt"],
        "modes": ["design", "instruct", "voice_conversion"],
        "jobs": ["voice_design", "expressive", "cpu"],
        "native_reaction_tags": ["[breath]"],
        "platforms": ["cuda", "cpu"], "isolation_mode": "subprocess",
        "recommended_vram_gb": 6.0, "quantizations_endpoint": None,
        "docs_url": None,
    }


def test_tts_matrix_keeps_missing_floors_and_dynamic_languages_unknown():
    from api.public_engine_metadata import tts_engine_capabilities

    metadata = tts_engine_capabilities({"id": "omnivoice-gguf"})
    assert metadata["quantizations_endpoint"] == "/engines/omnivoice-gguf/quants"
    assert metadata["recommended_vram_gb"] is None
    assert metadata["language_codes"] is None
    assert metadata["modes"] == []
    assert metadata["jobs"] == []


def test_catalogue_route_serves_the_descriptor_without_exposing_internal_fields(monkeypatch):
    from api.routers import engines
    from services import tts_backend

    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "test")
    monkeypatch.setattr(tts_backend, "list_backends", lambda: [
        {
            "id": "test", "reason": "not installed",
            "supports_cloning": True, "gpu_compat": ["cpu"],
            "catalogue_language_codes": ["en"],
        },
    ])
    monkeypatch.setattr(tts_backend, "output_sample_rate", lambda _id: None)
    monkeypatch.setattr(tts_backend, "language_options", lambda _id: None)
    monkeypatch.setattr(tts_backend, "rendered_dialects", lambda _id: None)
    app = FastAPI()
    app.include_router(engines.router)
    with TestClient(app) as client:
        response = client.get("/engines/tts")
    assert response.status_code == 200
    (row,) = response.json()["backends"]
    assert row["capabilities"]["language_codes"] == ["en"]
    assert row["capabilities"]["jobs"] == ["voice_cloning", "cpu"]
    assert "catalogue_language_codes" not in row



@pytest.mark.parametrize(("engine_id", "module_name", "native_name", "sidecar_name"), [
    ("voxcpm2", "voxcpm2_subprocess", "VoxCPM2Backend", "VoxCPM2SubprocessBackend"),
    ("moss-tts-nano", "moss_tts_nano_subprocess", "MossTTSNanoBackend", "MossTTSNanoSubprocessBackend"),
    ("cosyvoice", "cosyvoice_subprocess", "CosyVoiceBackend", "CosyVoiceSubprocessBackend"),
])
def test_installed_sidecar_catalogue_preserves_finite_language_support(
    monkeypatch, tmp_path, engine_id, module_name, native_name, sidecar_name,
):
    from importlib import import_module

    from api.routers import engines
    from services import tts_backend

    module = import_module("engines." + module_name)
    native = getattr(tts_backend, native_name)
    sidecar = getattr(module, sidecar_name)
    # Select the installed sidecar via production adapter routing but do not
    # start a subprocess or acquire any model weights.
    monkeypatch.setattr(module, "own_venv_python", lambda: tmp_path / "fake-python")
    monkeypatch.setattr(tts_backend, "_REGISTRY", {engine_id: native})
    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: engine_id)
    assert tts_backend.get_backend_class(engine_id) is sidecar

    app = FastAPI()
    app.include_router(engines.router)
    with TestClient(app) as client:
        response = client.get("/engines/tts")
    assert response.status_code == 200
    (row,) = response.json()["backends"]
    assert row["capabilities"]["isolation_mode"] == "subprocess"
    assert row["capabilities"]["language_codes"] == list(native.catalogue_language_codes)
    assert row["supported_language_names"], "runtime language lookup must also work"
    instance = sidecar()
    try:
        # This is the property the sidecar's real language gate reads.
        assert instance.supported_languages == list(native.catalogue_language_codes)
        assert instance._check_language("en") == "en"
    finally:
        instance.shutdown()


def test_cosyvoice_gguf_matrix_exposes_actual_instructions_and_languages(monkeypatch):
    from api.routers import engines
    from engines.cosyvoice_gguf import CosyVoiceGGUFBackend
    from services import tts_backend

    # No server process, weights, or network: use the real class with a
    # disabled availability fixture, as the normal uninstalled row would.
    monkeypatch.setattr(engines, "LICENSE_GATED_ENGINES", set())
    monkeypatch.setattr(tts_backend, "_REGISTRY", {"cosyvoice-gguf": CosyVoiceGGUFBackend})
    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "none")
    monkeypatch.setattr(CosyVoiceGGUFBackend, "is_available", classmethod(lambda cls: (False, "not installed")))
    monkeypatch.setattr(CosyVoiceGGUFBackend, "runtime_compute_profile", None)
    app = FastAPI()
    app.include_router(engines.router)
    with TestClient(app) as client:
        response = client.get("/engines/tts")
    assert response.status_code == 200
    (row,) = response.json()["backends"]
    assert row["capabilities"]["language_codes"] == ["zh", "en", "ja", "ko", "yue", "de", "es", "fr", "it"]
    assert "instruct" in row["capabilities"]["modes"]
    assert "expressive" in row["capabilities"]["jobs"]
    assert row["expression_caps"]["emotion"] == "none"
