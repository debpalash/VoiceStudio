"""The suite's guard against two live copies of one backend module (see conftest)."""
import types

from conftest import align_package_attributes


def test_a_stale_package_attribute_is_realigned(monkeypatch):
    import services
    import services.model_manager as current

    monkeypatch.setattr(services, "model_manager", types.ModuleType("services.model_manager"))
    align_package_attributes()

    import services.model_manager as seen
    assert seen is current
