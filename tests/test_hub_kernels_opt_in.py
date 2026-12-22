"""#4849: the USE_HUB_KERNELS=1 opt-in survives the TTS model leaving CUDA (#4686).

The fakes mirror what Transformers and `kernels` do: a bound layer gets an
instance ``forward`` that only runs on CUDA, and ``_kernel_repo``.
"""
import logging
from types import SimpleNamespace

import pytest

from services import hub_kernels


class Layer:
    def __init__(self, model):
        self.model = model

    def forward(self):
        return "plain"


def _kernel_forward(self):
    if self.model.device != "cuda":
        raise NotImplementedError("only available for these backends: [CUDA]")
    return "kernel"


class Model:
    """Stands in for the PreTrainedModel root of the TTS model."""

    def __init__(self, device="cuda"):
        self.device = device
        self.layer = Layer(self)
        self.lookup_error = self.move_error = None
        self._use_kernels = False

    def set_use_kernels(self, use_kernels):
        if use_kernels:
            self.layer.forward = _kernel_forward.__get__(self.layer)
            self.layer._kernel_repo = "repo"
            if self.lookup_error:  # fails with a layer already replaced
                raise self.lookup_error
        self._use_kernels = use_kernels

    def reset_kernels(self):
        self.layer.__dict__.pop("forward", None)
        self.layer.__dict__.pop("_kernel_repo", None)
        self._use_kernels = False

    def modules(self):
        return [self, self.layer]

    def parameters(self):
        return iter([SimpleNamespace(device=SimpleNamespace(type=self.device, index=None))])

    def to(self, device):
        kind = str(device).split(":")[0]
        if kind == "cuda" and self.move_error:
            raise self.move_error
        self.device = kind
        return self


@pytest.fixture
def opted_in(monkeypatch):
    monkeypatch.setenv("USE_HUB_KERNELS", "1")


def test_automatic_binding_is_blocked_and_ours_is_not(opted_in):
    class Gated(Model):
        pass

    hub_kernels.install_gate(Gated)
    model = Gated()
    model.set_use_kernels(True)  # what from_pretrained does for every model
    assert model.layer.forward() == "plain"
    hub_kernels.bind(model)
    assert model.layer.forward() == "kernel"


@pytest.mark.parametrize("value", [None, "0"])
def test_without_the_opt_in_nothing_changes(monkeypatch, value):
    monkeypatch.delenv("USE_HUB_KERNELS", raising=False)
    if value is not None:
        monkeypatch.setenv("USE_HUB_KERNELS", value)

    class Untouched(Model):
        pass

    hub_kernels.install_gate(Untouched)
    assert Untouched.set_use_kernels is Model.set_use_kernels
    model = Untouched()
    hub_kernels.bind(model)
    assert model.layer.forward() == "plain"


@pytest.mark.parametrize("device", ["cpu", "mps", "xpu"])
def test_binds_only_on_cuda(opted_in, device):
    model = Model(device)
    hub_kernels.bind(model)
    assert model.layer.forward() == "plain"


@pytest.mark.parametrize("error", [ConnectionError("offline"), ValueError("no build for this GPU")])
def test_a_failed_lookup_keeps_the_plain_layers_and_says_why(opted_in, caplog, error):
    model = Model()
    model.lookup_error = error
    with caplog.at_level(logging.WARNING, logger="omnivoice.hub_kernels"):
        hub_kernels.bind(model)
    assert model.layer.forward() == "plain"
    assert str(error) in caplog.text


def test_layers_are_restored_even_when_reset_fails(opted_in, monkeypatch):
    model = Model()
    hub_kernels.bind(model)

    def broken():
        raise RuntimeError("reset failed")

    monkeypatch.setattr(model, "reset_kernels", broken)
    hub_kernels.release(model)
    assert model.layer.forward() == "plain"


def test_a_transformers_that_cannot_unbind_is_never_bound(opted_in, monkeypatch):
    monkeypatch.setattr(Model, "reset_kernels", None)
    model = Model()
    hub_kernels.bind(model)
    assert model.layer.forward() == "plain"


def test_offload_then_failed_restore_still_generates(opted_in, monkeypatch):
    """The #4686 sequence, through the real offload and restore paths."""
    from services import model_manager as mm

    model = Model()
    hub_kernels.bind(model)
    monkeypatch.setattr(mm, "model", model)
    monkeypatch.setattr(mm, "_ram_offload", None)
    monkeypatch.setattr(mm, "free_vram", lambda: None)
    monkeypatch.setattr(mm, "_has_dedicated_vram", lambda: True)

    assert mm.offload_tts_to_ram() is True
    assert model.layer.forward() == "plain"  # on CPU
    model.move_error = RuntimeError("CUDA out of memory")
    assert mm.ensure_tts_on_device() is False
    assert (model.device, model.layer.forward()) == ("cpu", "plain")
    model.move_error = None
    assert mm.ensure_tts_on_device() is True
    assert (model.device, model.layer.forward()) == ("cuda", "kernel")
