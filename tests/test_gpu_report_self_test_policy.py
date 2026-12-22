"""A failed ROCm self-test demotes only the engines whose loader reads it (#4899)."""
import pytest

from core.gpu_report_rules import _engine_entry


def _row(**extra):
    return {"id": "engine", "display_name": "Engine", "available": True, "gpu_compat": ("rocm", "cpu"),
            "routing_status": "accelerated", "effective_device": "rocm", **extra}


@pytest.mark.parametrize("ignores, failed, device", [
    (True, True, "rocm"),    # FunASR: never reads the verdict
    (False, True, "cpu"),    # the loader falls back to the CPU
    (True, False, "cpu"),    # the build itself has no usable device
])
def test_self_test_verdict_applies_only_to_engines_that_read_it(ignores, failed, device):
    entry = _engine_entry(_row(ignores_self_test=ignores), "asr", "amd_rocm_no_device",
                          self_test_failed=failed)
    assert entry["device"] == device


def test_the_report_marks_engines_by_their_own_policy():
    from services.asr_backend import _REGISTRY
    from services.engine_routing import parent_self_test_policy

    assert parent_self_test_policy(_REGISTRY["funasr"]) == "independent"
    assert parent_self_test_policy(_REGISTRY["whisperx"]) != "independent"
