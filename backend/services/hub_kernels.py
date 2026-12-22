"""The ``USE_HUB_KERNELS=1`` opt-in, limited to the shared TTS model (#4849).

Hub kernels are code downloaded from the Hugging Face Hub, built for one
accelerator. Transformers would bind them to every model it loads, at load
time, and a model that then moved to the CPU failed every generate (#4686).
With the opt-in set, automatic binding is therefore switched off and the TTS
model is bound here: only while it is really on CUDA, and back to the plain
layers before it moves anywhere else. A kernel that cannot be fetched or bound
never fails a load or a render; the plain layers are used and the reason is
logged. Without the opt-in every function here does nothing.
"""
from __future__ import annotations

import logging
import os
import threading

logger = logging.getLogger("omnivoice.hub_kernels")

_ENV = "USE_HUB_KERNELS"
# The values Transformers itself reads as "on".
_ON = {"1", "ON", "YES", "TRUE"}
_binding = threading.local()


def opted_in() -> bool:
    return os.environ.get(_ENV, "").upper() in _ON


def install_gate(model_cls=None) -> None:
    """Stop Transformers binding kernels on its own. Call before any model load."""
    if not opted_in():
        return
    try:
        if model_cls is None:
            from transformers.modeling_utils import PreTrainedModel as model_cls
        original = model_cls.set_use_kernels

        def gated(self, use_kernels, *args, **kwargs):
            if use_kernels and not getattr(_binding, "active", False):
                self._use_kernels = False
                return None
            return original(self, use_kernels, *args, **kwargs)

        model_cls.set_use_kernels = gated
    except Exception as exc:  # noqa: BLE001 — never block startup on an opt-in
        os.environ[_ENV] = "0"
        logger.warning("Hub kernels stay off: this Transformers cannot be gated (%s).", exc)


def _device_type(model) -> str | None:
    try:
        return next(iter(model.parameters())).device.type
    except Exception:  # noqa: BLE001 — unknown device: never bind
        return None


def bind(model) -> None:
    """Bind kernels to ``model`` if the user opted in and it is on CUDA."""
    if not opted_in() or _device_type(model) != "cuda":
        return
    if not callable(getattr(model, "reset_kernels", None)):
        logger.warning("Hub kernels stay off: this Transformers cannot unbind them again.")
        return
    _binding.active = True
    try:
        model.set_use_kernels(True)
        logger.info("Hub kernels bound to the TTS model.")
    except Exception as exc:  # noqa: BLE001 — speed opt-in: keep the plain layers
        logger.warning(
            "Hub kernels not used, the plain layers are (%s: %s).", type(exc).__name__, exc
        )
        release(model)
    finally:
        _binding.active = False


def release(model) -> None:
    """Restore the plain layers, so ``model`` runs on any device."""
    if not opted_in():
        return
    reset = getattr(model, "reset_kernels", None)
    if not callable(reset):
        return
    try:
        reset()
    except Exception as exc:  # noqa: BLE001 — the sweep below still restores the layers
        logger.warning("Hub kernel reset failed (%s); restoring the layers directly.", exc)
    modules = getattr(model, "modules", None)
    for module in modules() if callable(modules) else ():
        # What `kernels` sets on a replaced layer: an instance `forward`
        # and the repository it came from.
        if module.__dict__.pop("_kernel_repo", None) is not None:
            module.__dict__.pop("forward", None)
