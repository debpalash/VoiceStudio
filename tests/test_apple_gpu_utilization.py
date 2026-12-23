"""/sysinfo reports macOS's system-wide GPU utilization, read from ioreg."""

from types import SimpleNamespace
import pytest

IOREG = "/usr/sbin/ioreg"


def _accelerator(stats):
    return (
        "+-o AGXAccelerator  <class AGXAccelerator>\n"
        f'    {{\n      "PerformanceStatistics" = {{{stats}}}\n    }}\n'
    )


def _device(percent):
    return _accelerator(
        f'"In use system memory"=998096896,"Device Utilization %"={percent},'
        '"Renderer Utilization %"=5'
    )


@pytest.fixture
def host(monkeypatch):
    """A Mac with MPS and no GPU work; every subprocess is faked."""
    from api.routers import system

    state = SimpleNamespace(
        now=100.0,
        system=system,
        calls=[],
        ioreg_output=_device(6),
        ioreg_returncode=0,
        ioreg_error=None,
    )

    monkeypatch.setattr(system, "_apple_gpu_sample", None)
    monkeypatch.setattr(system, "time", SimpleNamespace(monotonic=lambda: state.now))

    def fake_run(args, *_args, **kwargs):
        state.calls.append((args, kwargs))
        if "ioreg" in str(args):
            if state.ioreg_error:
                raise state.ioreg_error
            returncode, stdout = state.ioreg_returncode, state.ioreg_output
        else:
            returncode, stdout = 0, "42, 1024, 12288\n"
        if kwargs.get("check") and returncode:
            raise system.subprocess.CalledProcessError(returncode, args, stdout)
        if not any(kwargs.get(k) for k in ("text", "universal_newlines", "encoding", "errors")):
            stdout = stdout.encode()
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stdout[:0])

    def no_popen(args, *_args, **_kwargs):
        raise AssertionError(f"unfaked process: {args}")

    monkeypatch.setattr(system.subprocess, "run", fake_run)
    monkeypatch.setattr(system.subprocess, "Popen", no_popen)
    monkeypatch.setattr(system.sys, "platform", "darwin")
    for flag, value in (("_is_mac", True), ("_is_cuda", False), ("_is_xpu", False), ("_is_npu", False)):
        monkeypatch.setattr(system, flag, value)
    for name in ("current_allocated_memory", "driver_allocated_memory"):
        monkeypatch.setattr(system.torch.mps, name, lambda: 0, raising=False)
    return state


def _sysinfo(state):
    from api.schemas import SysinfoResponse

    payload = state.system.get_sys_info()
    SysinfoResponse.model_validate(payload)
    return payload


def _ioreg_calls(state):
    return [(args, kwargs) for args, kwargs in state.calls if "ioreg" in str(args)]


@pytest.mark.parametrize(
    "output, expected",
    [
        pytest.param(_device(6), 6, id="busy"),
        pytest.param(_device(0), 0, id="idle-is-zero-not-null"),
        pytest.param(_device(100), 100, id="saturated"),
        pytest.param(
            _accelerator(
                '"Renderer Utilization %"=55,"Tiler Utilization %"=77,"Device Utilization %"=9'
            ),
            9,
            id="other-utilization-keys-first",
        ),
        pytest.param(_device(101), 100, id="above-range"),
        pytest.param(_device(250), 100, id="far-above-range"),
        pytest.param(_device(12) + _device(73), 73, id="busiest-last"),
        pytest.param(_device(73) + _device(12), 73, id="busiest-first"),
    ],
)
def test_mac_reports_device_utilization(host, output, expected):
    host.ioreg_output = output

    value = _sysinfo(host)["gpu_utilization"]

    assert isinstance(value, (int, float)) and not isinstance(value, bool), value
    assert value == expected


def test_ioreg_is_called_by_absolute_path_with_a_timeout(host):
    _sysinfo(host)

    calls = _ioreg_calls(host)
    assert calls, "ioreg was not run"
    for args, kwargs in calls:
        assert args[0] == IOREG
        assert "IOAccelerator" in args
        assert not kwargs.get("shell")
        assert 0 < kwargs.get("timeout", 0) <= 10


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param({"ioreg_error": FileNotFoundError(IOREG)}, id="missing"),
        pytest.param({"ioreg_error": PermissionError(IOREG)}, id="os-error"),
        pytest.param({"ioreg_error": "timeout"}, id="timeout"),
        pytest.param({"ioreg_returncode": 1}, id="non-zero-exit"),
        pytest.param({"ioreg_output": ""}, id="empty-output"),
        pytest.param(
            {"ioreg_output": _accelerator('"Renderer Utilization %"=55,"Tiler Utilization %"=77')},
            id="key-absent",
        ),
    ],
)
def test_no_reading_is_null_and_sysinfo_still_succeeds(host, failure):
    for name, value in failure.items():
        if value == "timeout":
            value = host.system.subprocess.TimeoutExpired(IOREG, 1)
        setattr(host, name, value)

    payload = _sysinfo(host)

    assert _ioreg_calls(host), "ioreg was not run"
    assert payload["gpu_utilization"] is None
    assert payload["total_ram"] > 0
    assert (payload["vram"], payload["total_vram"], payload["gpu_active"]) == (0, 0, False)


@pytest.mark.parametrize("allocated_gib, active", [(0, False), (2, True)])
def test_utilization_does_not_change_mac_memory_or_activity(
    host, monkeypatch, allocated_gib, active
):
    monkeypatch.setattr(
        host.system.torch.mps, "driver_allocated_memory", lambda: allocated_gib * 1024**3
    )
    host.ioreg_output = _device(90)

    payload = _sysinfo(host)

    assert (payload["vram"], payload["total_vram"], payload["gpu_active"]) == (
        allocated_gib,
        0,
        active,
    )
    assert payload["gpu_utilization"] == 90


@pytest.mark.parametrize(
    "platform",
    [
        pytest.param("linux", id="linux"),
        pytest.param("win32", id="windows"),
        pytest.param("darwin", id="cpu-pinned-mac"),
    ],
)
def test_ioreg_is_not_run_without_mac_acceleration(host, monkeypatch, platform):
    monkeypatch.setattr(host.system.sys, "platform", platform)
    monkeypatch.setattr(host.system, "_is_mac", False)

    payload = _sysinfo(host)

    assert not _ioreg_calls(host)
    assert payload["gpu_utilization"] is None


def test_cuda_host_keeps_nvidia_readings(host, monkeypatch):
    monkeypatch.setattr(host.system.sys, "platform", "linux")
    monkeypatch.setattr(host.system, "_is_mac", False)
    monkeypatch.setattr(host.system, "_is_cuda", True)
    monkeypatch.setattr(host.system, "find_nvidia_smi", lambda: "nvidia-smi")

    payload = _sysinfo(host)

    assert not _ioreg_calls(host)
    assert (
        payload["gpu_utilization"],
        payload["vram"],
        payload["total_vram"],
        payload["gpu_active"],
    ) == (42, 1, 12, True)


def test_overlapping_polls_do_not_start_more_ioreg_processes(host, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    assert host.system._apple_gpu_utilization() == 6
    host.ioreg_output = _device(17)
    assert host.system._apple_gpu_utilization() == 6
    assert len(_ioreg_calls(host)) == 1
    host.now += 2
    started, finish = Event(), Event()
    run = host.system.subprocess.run

    def slow_run(*args, **kwargs):
        if not started.is_set():
            started.set()
            assert finish.wait(5)
        return run(*args, **kwargs)

    monkeypatch.setattr(host.system.subprocess, "run", slow_run)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(host.system._apple_gpu_utilization)
        try:
            assert started.wait(5)
            assert _sysinfo(host)["gpu_utilization"] == 6
            host.now += 5
            assert _sysinfo(host)["gpu_utilization"] is None
        finally:
            finish.set()
        assert first.result() == 17
    assert len(_ioreg_calls(host)) == 2
    assert _sysinfo(host)["gpu_utilization"] == 17
