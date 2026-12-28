"""Model downloads fall back to the computer's proxy (services.hub_proxy).

A real local proxy stands in for the company one; the "hub" is a host name that
only the proxy can reach, so a request that arrives proves the route.
"""
from __future__ import annotations

import asyncio
import http.server
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

HUB = "http://hub.invalid"  # never resolves, so a direct request always fails


@pytest.fixture(autouse=True)
def _live_modules():
    # Resolved per test: other tests replace service modules in sys.modules.
    global endpoint_race, hub_proxy
    endpoint_race = importlib.import_module("services.endpoint_race")
    hub_proxy = importlib.import_module("services.hub_proxy")


@pytest.fixture
def proxy(monkeypatch, tmp_path):
    seen: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *_args):
            pass

    from core import prefs
    from huggingface_hub.utils import _http

    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    for name in ("HF_ENDPOINT", "OMNIVOICE_HF_ENDPOINT_MODE", "http_proxy", "https_proxy",
                 "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    # CI runs the suite offline; these requests only reach the local proxy below.
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", False)
    monkeypatch.setattr(hub_proxy.urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(hub_proxy, "_active", False)
    monkeypatch.setattr(hub_proxy, "_installed", False)
    monkeypatch.setattr(endpoint_race, "_FAILOVER_ATTEMPTED", set())
    factory = _http._GLOBAL_CLIENT_FACTORY
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv(hub_proxy.PROXY_ENV, f"http://127.0.0.1:{server.server_port}")
    yield seen
    _http.set_client_factory(factory)
    server.shutdown()
    server.server_close()


def fetch() -> int:
    from huggingface_hub.utils import get_session

    return get_session().get(f"{HUB}/x").status_code


def probe(endpoint: str):
    try:
        reachable = fetch() == 200
    except Exception:  # noqa: BLE001
        reachable = False
    return endpoint_race.ProbeResult(endpoint, reachable, 5.0 if reachable else None)


def test_a_blocked_hub_is_reached_through_the_computers_proxy(proxy):
    decision = endpoint_race.ensure_decision(force=True, prober=probe)
    assert decision["reachable"] and decision["via_proxy"]
    assert hub_proxy.in_use()
    assert fetch() == 200 and proxy[-1] == f"{HUB}/x"


def test_a_working_direct_connection_never_uses_it(proxy):
    seen_routes = []

    def direct_works(endpoint):
        seen_routes.append(hub_proxy._through_proxy())
        return endpoint_race.ProbeResult(endpoint, True, 5.0)

    decision = endpoint_race.ensure_decision(force=True, prober=direct_works)
    assert "via_proxy" not in decision and not hub_proxy.in_use()
    assert seen_routes == [False, False] and proxy == []


def test_the_route_goes_back_to_direct_when_that_works_again(proxy):
    endpoint_race.ensure_decision(force=True, prober=probe)
    assert hub_proxy.in_use()
    endpoint_race.ensure_decision(
        force=True, prober=lambda e: endpoint_race.ProbeResult(e, not hub_proxy._through_proxy(), 5.0))
    assert not hub_proxy.in_use()
    with pytest.raises(Exception):  # noqa: B017 -- any connection failure: no proxy in between
        fetch()


def test_a_trial_does_not_change_other_requests(proxy):
    with hub_proxy.trial(True):
        assert fetch() == 200
        with ThreadPoolExecutor(1) as pool, pytest.raises(Exception):  # noqa: B017
            pool.submit(fetch).result()


def test_a_failed_download_is_retried_when_only_the_route_changed(proxy, monkeypatch):
    monkeypatch.setattr(endpoint_race, "probe_endpoint", probe)
    assert endpoint_race.reselect_after_failure("some/model", "Connection timed out")
    assert endpoint_race.effective_endpoint() is None and hub_proxy.in_use()


def test_the_remembered_route_survives_a_restart(proxy, monkeypatch):
    endpoint_race.ensure_decision(force=True, prober=probe)
    monkeypatch.setattr(hub_proxy, "_active", False)  # a new process
    endpoint_race.restore_proxy()
    assert hub_proxy.in_use()


def test_a_remembered_route_without_its_proxy_is_checked_again(proxy, monkeypatch):
    endpoint_race.ensure_decision(force=True, prober=probe)
    monkeypatch.setattr(hub_proxy, "_active", False)
    monkeypatch.delenv(hub_proxy.PROXY_ENV)
    endpoint_race.restore_proxy()
    decision = endpoint_race.ensure_decision(prober=lambda e: endpoint_race.ProbeResult(e, True, 5.0))
    assert "via_proxy" not in decision


@pytest.mark.parametrize("address", ["", "socks4://p.test:1080", "nonsense", "http://p.test:99999"])
def test_an_unusable_address_is_ignored(proxy, monkeypatch, address):
    monkeypatch.setenv(hub_proxy.PROXY_ENV, address)
    assert hub_proxy.candidate() is None
    assert not endpoint_race.ensure_decision(force=True, prober=probe)["reachable"]


def test_a_proxy_the_user_set_wins(proxy, monkeypatch):
    monkeypatch.setattr(hub_proxy.urllib.request, "getproxies", lambda: {"https": "http://mine.test:1"})
    assert hub_proxy.candidate() is None


@pytest.mark.parametrize(("bypass", "usable"), [
    ("*", False), ("localhost,huggingface.co", False), ("localhost,nas.local", True)])
def test_a_host_kept_off_proxies_stays_off(proxy, monkeypatch, bypass, usable):
    monkeypatch.setenv("NO_PROXY", bypass)
    assert (hub_proxy.candidate() is not None) is usable
    assert bool(endpoint_race.ensure_decision(force=True, prober=probe).get("via_proxy")) is usable


def test_engine_processes_get_it_only_while_in_use(proxy, monkeypatch):
    env = {"NO_PROXY": "nas.local"}
    hub_proxy.child_env(env)
    assert env == {"NO_PROXY": "nas.local"}
    endpoint_race.ensure_decision(force=True, prober=probe)
    hub_proxy.child_env(env)
    assert env["HTTPS_PROXY"].startswith("http://127.0.0.1:")
    assert env["NO_PROXY"] == "nas.local,localhost,127.0.0.1,::1"


def test_a_proxy_saved_later_replaces_it_at_once(proxy, monkeypatch):
    endpoint_race.ensure_decision(force=True, prober=probe)
    assert fetch() == 200
    system = importlib.import_module("api.routers.system")
    monkeypatch.setattr(system, "prefs_set", lambda *_a: None)
    monkeypatch.setattr(hub_proxy.urllib.request, "getproxies", lambda: {"http": "http://127.0.0.1:9"})
    monkeypatch.setenv("HTTP_PROXY", "placeholder")  # restored after the test
    asyncio.run(system.set_env_var({"key": "HTTP_PROXY", "value": "http://127.0.0.1:9"}))
    seen = len(proxy)
    with pytest.raises(Exception):  # noqa: B017 -- the user's proxy, closed here, was asked
        fetch()
    assert len(proxy) == seen and not hub_proxy.in_use()


def test_choosing_a_download_server_ends_it(proxy, monkeypatch):
    endpoint_race.ensure_decision(force=True, prober=probe)
    settings = importlib.import_module("api.routers.settings")
    monkeypatch.setenv("HF_ENDPOINT", "placeholder")
    monkeypatch.setattr("core.user_env.set_user_env", lambda *_a: None)
    monkeypatch.setattr(settings, "_hf_mirror_url_problem", lambda _url: None)
    settings.set_hf_mirror(settings._HFMirrorBody(url="https://models.intranet.test"))
    assert not hub_proxy.in_use()


def test_a_choice_made_during_a_check_wins(proxy):
    def user_acts_meanwhile(endpoint):
        found = probe(endpoint)
        if found.reachable:
            hub_proxy.user_choice_changed()
        return found

    endpoint_race.ensure_decision(force=True, prober=user_acts_meanwhile)
    assert not hub_proxy.in_use()


def test_an_inherited_empty_setting_does_not_hide_it(proxy):
    endpoint_race.ensure_decision(force=True, prober=probe)
    env = {"https_proxy": "", "http_proxy": ""}
    hub_proxy.child_env(env)
    assert env["https_proxy"] == env["http_proxy"] == env["HTTPS_PROXY"] != ""


def test_only_what_an_engine_was_given_counts(proxy, monkeypatch):
    env: dict = {}
    assert hub_proxy.child_env(env) is False and not env
    endpoint_race.ensure_decision(force=True, prober=probe)
    assert hub_proxy.child_env(env) is True and env["HTTP_PROXY"]


def test_an_engine_started_without_it_is_restarted_once_it_is_needed(proxy, monkeypatch):
    from services.subprocess_backend import SubprocessBackend

    monkeypatch.setattr(endpoint_race, "probe_endpoint", probe)
    class Engine(SubprocessBackend):
        id = "hub-proxy-test"
        is_available = sample_rate = supported_languages = None

    engine = Engine.__new__(Engine)
    engine._spawn_hf_endpoint = endpoint_race.CANONICAL_ENDPOINT
    engine._spawn_hub_proxied = False
    reaped = []
    engine._reap_unusable_process = reaped.append
    failure = {"message": "Connection timed out"}
    assert engine._retry_changed_download_endpoint("child", failure)
    assert reaped == ["child"]
    engine._spawn_hub_proxied = True
    assert not engine._retry_changed_download_endpoint("child", failure)


def test_the_parallel_downloader_stands_aside(proxy):
    """Its pinned connections are direct, so installs use the routed one."""
    import inspect

    from api.routers.setup import download

    source = inspect.getsource(download)
    gate = source[source.index("not _segmented_disabled\n"):]
    assert "and not hub_proxy.in_use()" in gate[:gate.index("):")]
    # and what it left behind is freed, as the space check has already counted it.
    assert "if _handed_over or _segmented_disabled or hub_proxy.in_use():" in source


@pytest.mark.parametrize("saved_proxy", [None, "http://mine.test:1"])
def test_a_restart_restores_it_after_the_users_settings(tmp_path, saved_proxy):
    """A fresh process: huggingface_hub fixes its settings when first imported."""
    data = tmp_path / "data"
    data.mkdir()
    prefs = {endpoint_race._DECISION_PREF: {
        "endpoint": endpoint_race.CANONICAL_ENDPOINT, "reachable": True,
        "via_proxy": True, "checked_at": time.time()}}
    if saved_proxy:
        prefs["env.HTTPS_PROXY"] = saved_proxy
    (data / "prefs.json").write_text(json.dumps(prefs), encoding="utf-8")
    script = """
import sys
import main

class Stop(Exception): pass
steps = []
def begin_step(name):
    steps.append(name)
    if len(steps) > 1: raise Stop  # only the settings step, not the heavy imports
main._startup_progress.begin_step = begin_step
try: main._phase_a_build()
except Stop: pass
from services import hub_proxy
from huggingface_hub import constants
print("RESULT", hub_proxy.in_use(), constants.HF_HUB_CACHE, constants.HF_HUB_DISABLE_XET,
      constants.HF_HUB_DOWNLOAD_TIMEOUT)
"""
    env = {k: v for k, v in os.environ.items()
           if not k.lower().endswith("_proxy") and not k.startswith(("HF_", "PYTEST", "OMNIVOICE"))}
    cache = str(tmp_path / "models")
    env.update(OMNIVOICE_DATA_DIR=str(data), OMNIVOICE_CACHE_DIR=cache, PYTHONUTF8="1",
               OMNIVOICE_ENV_FILE=str(tmp_path / "none"), OMNIVOICE_SYSTEM_PROXY="http://p.test:3128",
               PYTHONPATH=str(Path(__file__).resolve().parents[1] / "backend"))
    done = subprocess.run([sys.executable, "-c", script], env=env, cwd=tmp_path,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    result = [line for line in done.stdout.splitlines() if line.startswith("RESULT")]
    assert result == [f"RESULT {saved_proxy is None} {cache} True 30"], done.stderr[-2000:]
