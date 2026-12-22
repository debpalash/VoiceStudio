"""core.diagnose — self-check suite behind /system/diagnose and --diagnose."""
import pytest

from core import diagnose
from core.diagnose import OK, WARN, FAIL, run_diagnostics, format_text, format_console_text


@pytest.fixture()
def report():
    # include_network=False: the suite must come back instantly offline —
    # that's the contract the CLI and tests rely on.
    return run_diagnostics(include_network=False)


def test_report_shape(report):
    assert set(report) == {"app_version", "platform", "checks", "engine_execution", "summary"}
    ids = [c["id"] for c in report["checks"]]
    assert len(ids) == len(set(ids)), "check ids must be unique"
    for c in report["checks"]:
        assert c["status"] in (OK, WARN, FAIL)
        assert c["label"] and isinstance(c["detail"], str)


def test_network_check_skippable(report):
    assert "network" not in [c["id"] for c in report["checks"]]


def test_summary_consistent(report):
    s = report["summary"]
    statuses = [c["status"] for c in report["checks"]]
    assert s["passed"] == statuses.count(OK)
    assert s["warnings"] == statuses.count(WARN)
    assert s["failures"] == statuses.count(FAIL)
    assert s["ok"] == (s["failures"] == 0)


def test_core_checks_present(report):
    ids = {c["id"] for c in report["checks"]}
    assert {"python", "device", "ffmpeg", "hf_token", "disk", "data_dir", "ram", "engines"} <= ids


def test_low_disk_fails(monkeypatch):
    class FakeUsage:
        free = 1 * 1024 ** 3  # 1 GB — below the 2 GB fail line
    monkeypatch.setattr(diagnose.shutil, "disk_usage", lambda _p: FakeUsage())
    check = diagnose._check_disk()
    assert check["status"] == FAIL


def test_unwritable_data_dir_fails(monkeypatch, tmp_path):
    missing = tmp_path / "definitely" / "not" / "there"
    monkeypatch.setattr(diagnose, "DATA_DIR", str(missing))
    check = diagnose._check_data_dir()
    assert check["status"] == FAIL
    assert check["hint"]  # actionable hint required on failure


def test_details_are_scrubbed(monkeypatch, tmp_path):
    # A DATA_DIR under the user's home must come out as ~/… in the report.
    import os
    home_dir = os.path.join(os.path.expanduser("~"), ".omnivoice-test-probe")
    monkeypatch.setattr(diagnose, "DATA_DIR", home_dir)
    check = diagnose._check_disk()
    assert os.path.expanduser("~") not in check["detail"]


def test_format_text_ascii_and_exit_signal(report):
    text = format_text(report)
    # Real Unicode is kept; main.py --diagnose escapes it at the console.
    text.encode("utf-8")
    assert "VoiceStudio self-check" in text
    assert ("looks healthy" in text) == report["summary"]["ok"]


def test_asr_evidence_failure_does_not_drop_tts_evidence(monkeypatch):
    from services import asr_backend, tts_backend

    evidence = {
        "evidence_state": "loaded",
        "actual_execution_provider": "cpu",
        "actual_execution_device": "cpu",
        "precision_or_quantization": "float32",
        "cpu_fallback_reason": None,
        "cpu_fallback_stage": None,
        "runtime_versions": {"python": "3.11"},
        "parent_memory_observable": True,
    }
    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "tts-ok")
    monkeypatch.setattr(
        tts_backend,
        "list_backends",
        lambda **kwargs: [
            {"id": "tts-ok", "available": True, "execution_evidence": evidence}
        ],
    )
    monkeypatch.setattr(asr_backend, "active_backend_id", lambda: "asr-broken")
    def fail_asr_registry():
        raise RuntimeError("registry failed")

    monkeypatch.setattr(asr_backend, "list_backends", fail_asr_registry)

    result = run_diagnostics(include_network=False)
    rows = {row["family"]: row for row in result["engine_execution"]}
    assert rows["tts"]["engine_id"] == "tts-ok"
    assert rows["tts"]["evidence_state"] == "loaded"
    assert rows["asr"]["engine_id"] == "asr-broken"
    assert rows["asr"]["evidence_state"] == "collection_failed"


def test_diagnostics_name_the_runner_that_serves_omnivoice(monkeypatch):
    from services import omnivoice_runner, tts_backend

    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "omnivoice")
    monkeypatch.setattr(omnivoice_runner, "effective_engine_id", lambda _id: "omnivoice-mlx")
    monkeypatch.setattr(tts_backend, "list_backends", lambda **_kw: [
        {"id": "omnivoice", "available": False, "execution_evidence": {"evidence_state": "wrong"}},
        {"id": "omnivoice-mlx", "available": True, "execution_evidence": {"evidence_state": "loaded"}},
    ])
    assert diagnose._check_engines()["detail"].startswith("active: omnivoice-mlx")
    rows = {row["family"]: row for row in run_diagnostics(include_network=False)["engine_execution"]}
    assert (rows["tts"]["engine_id"], rows["tts"]["evidence_state"]) == ("omnivoice-mlx", "loaded")


# ── Deep synthesis check (mocked — no real model load in CI) ─────────────


def test_deep_off_by_default(report):
    assert "deep_synth" not in [c["id"] for c in report["checks"]]


def test_deep_check_success(monkeypatch):
    class FakeBackend:
        id = "omnivoice-mlx"  # what ran, not the setting it was chosen through
        sample_rate = 24000
        def generate(self, text, **kw):
            import torch
            return torch.zeros(1, 24000)  # exactly 1s
    import services.tts_backend as tb
    monkeypatch.setattr(tb, "get_active_tts_backend", lambda model=None: FakeBackend())
    monkeypatch.setattr(tb, "active_backend_id", lambda: "fake")
    check = diagnose._check_deep_synthesis()
    assert check["status"] == OK
    assert "1.0s of audio" in check["detail"]
    assert "omnivoice-mlx" in check["detail"]


def test_deep_check_timeout_cancels_the_worker(monkeypatch):
    """#4228: a hung deep synthesis must not keep a sidecar (and the engine
    lock and GPU worker it holds) alive once the verdict has shipped."""
    import threading

    from services.inference_cancellation import current_cancellation

    entered = threading.Event()
    seen = []
    release = threading.Event()

    class HungBackend:
        sample_rate = 24000

        def generate(self, text, **kw):
            seen.append(current_cancellation())
            entered.set()
            release.wait(10)
            raise RuntimeError("cancelled")

    import services.tts_backend as tb
    monkeypatch.setattr(tb, "get_active_tts_backend", lambda model=None: HungBackend())
    monkeypatch.setattr(tb, "active_backend_id", lambda: "fake")
    monkeypatch.setattr(diagnose, "_DEEP_TIMEOUT_S", 0.5)
    try:
        check = diagnose._check_deep_synthesis()
        assert entered.wait(5)
        assert check["status"] == FAIL
        assert seen[0] is not None and seen[0].cancelled.is_set()
    finally:
        release.set()


def test_deep_check_engine_failure(monkeypatch):
    import services.tts_backend as tb
    def _boom(model=None):
        raise RuntimeError("weights corrupted at /home/eve/cache")
    monkeypatch.setattr(tb, "get_active_tts_backend", _boom)
    check = diagnose._check_deep_synthesis()
    assert check["status"] == FAIL
    assert "/home/eve" not in check["detail"]  # scrubbed
    assert check["hint"]


def test_deep_check_skips_during_model_load(monkeypatch):
    import services.model_manager as mm
    monkeypatch.setattr(mm, "get_model_status", lambda: {"status": "loading"})
    check = diagnose._check_deep_synthesis()
    assert check["status"] == WARN
    assert "skipped" in check["detail"]


def test_unicode_diagnostics_write_to_ascii_console_without_mutating_report():
    import copy
    import io

    report = {
        "app_version": "0.5.7", "platform": "Host café",
        "checks": [{"status": WARN, "label": "Device", "detail": "GPU — unavailable", "hint": "Choose café"}],
        "engine_execution": [{"family": "tts", "engine_id": "example", "gpu_name": "GPU café", "cpu_fallback_reason": "unavailable — retry"}],
        "summary": {"passed": 0, "warnings": 1, "failures": 0, "ok": False},
    }
    original = copy.deepcopy(report)
    text = format_console_text(report)
    output = io.BytesIO()
    console = io.TextIOWrapper(output, encoding="ascii", errors="strict")
    console.write(text)
    console.flush()
    assert b"\\u2014" in output.getvalue()
    assert b"\\xe9" in output.getvalue()
    assert "needs attention" in text
    assert report == original


def test_format_text_keeps_unicode_for_bundle_files(report):
    custom = dict(report, checks=[dict(report["checks"][0], detail="caf\u00e9 \u4e2d\u6587")])
    assert "caf\u00e9 \u4e2d\u6587" in format_text(custom)
