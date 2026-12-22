"""The non-commercial MLX weights are accepted before they download, never after."""
import pytest

pytest.importorskip("fastapi")

REPO = "mlx-community/OmniVoice-bf16"


@pytest.mark.model_licence_gate
@pytest.mark.asyncio
async def test_install_is_refused_until_the_terms_are_accepted(monkeypatch):
    import huggingface_hub
    from api.routers.setup import download
    from services import model_acceptance

    def fetched(*_args, **_kwargs):
        raise AssertionError("downloaded before the terms were accepted")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fetched)
    monkeypatch.setattr(
        model_acceptance, "status",
        lambda repo: {"repo_id": repo, "required": True, "accepted": False, "license": "CC-BY-NC",
                      "category": "noncommercial", "fingerprint": "f"},
    )
    with pytest.raises(model_acceptance.ModelLicenceNotAccepted) as refused:
        await download.install_model(download.InstallModelRequest(repo_id=REPO))
    assert [m["repo_id"] for m in refused.value.models] == [REPO]
    assert REPO not in download._active_installs


def test_the_recorded_terms_are_non_commercial_and_pinned():
    from services import hf_revisions, model_licenses

    row = model_licenses.disclosure(REPO, model_licenses.load_registry(model_licenses.REGISTRY_PATH))
    assert row["license_category"] != "commercial"
    assert hf_revisions.revision_for(REPO) == "8fb0b754cad788aaefec690cd55c207e8a628f85"
