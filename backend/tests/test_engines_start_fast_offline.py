"""With no internet, an engine must load its own files without asking the hub.

Each question to the hub was retried for about 20 seconds, so the first speech
took four minutes instead of eleven seconds.
"""
import importlib
import socket
import sys
import urllib.request
from pathlib import Path

import pytest

from services import endpoint_race
from services.subprocess_backend import SubprocessBackend

# Answers with 10 samples in offline mode and 20 otherwise, so the test can tell.
ENGINE = '''
import base64, json, os, struct, sys
def send(o):
    b = json.dumps(o).encode(); sys.stdout.buffer.write(struct.pack("!I", len(b)) + b); sys.stdout.buffer.flush()
send({"op": "ready"})
offline = os.environ.get("HF_HUB_OFFLINE") == "1"
while True:
    head = sys.stdin.buffer.read(4)
    if len(head) < 4: break
    m = json.loads(sys.stdin.buffer.read(struct.unpack("!I", head)[0]))
    if m["op"] == "shutdown": break
    if m["text"] == "always fails" or (m["text"] == "needs a file" and offline):
        send({"op": "error", "stage": "load", "message": "offline mode" if offline else "the real reason"})
        continue
    n = 10 if offline else 20
    send({"op": "audio", "audio_pcm_b64": base64.b64encode(bytes(2 * n)).decode(), "sample_rate": 24000, "n_samples": n})
'''


@pytest.fixture
def engine(tmp_path, monkeypatch):
    script = tmp_path / "main.py"
    script.write_text(ENGINE, encoding="utf-8")
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)

    class Engine(SubprocessBackend):
        id = "_offline"
        display_name = "Offline (test)"
        sample_rate = 24000
        supported_languages = ["en"]
        asks_hub_when_loading = True
        venv_python = classmethod(lambda cls: Path(sys.executable))
        sidecar_script = classmethod(lambda cls: script)
        is_available = classmethod(lambda cls: (True, "ready"))

    made = Engine()
    yield made
    made.shutdown()


def _internet(monkeypatch, working):
    looked_up = []
    monkeypatch.setattr(endpoint_race, "hub_unreachable", lambda url: looked_up.append(url) or not working)
    return looked_up


def test_without_internet_the_engine_uses_its_own_files(engine, monkeypatch):
    _internet(monkeypatch, working=False)
    assert engine.generate("hello").shape[-1] == 10


def test_with_internet_nothing_changes(engine, monkeypatch):
    _internet(monkeypatch, working=True)
    assert engine.generate("hello").shape[-1] == 20


def test_a_missing_file_gets_the_usual_try_and_the_usual_error(engine, monkeypatch):
    _internet(monkeypatch, working=False)
    assert engine.generate("needs a file").shape[-1] == 20
    engine.shutdown()
    with pytest.raises(RuntimeError, match="the real reason"):
        engine.generate("always fails")


def test_the_retry_is_for_that_start_only(engine, monkeypatch):
    _internet(monkeypatch, working=False)
    engine.generate("needs a file")
    engine.shutdown()
    assert engine.generate("hello").shape[-1] == 10


def test_a_loaded_engine_is_kept_when_a_later_request_fails(engine, monkeypatch):
    _internet(monkeypatch, working=False)
    engine.generate("hello")
    loaded = engine._proc
    with pytest.raises(RuntimeError, match="offline mode"):
        engine.generate("always fails")
    assert engine._proc is loaded


@pytest.mark.parametrize("message", [
    "Cannot reach https://huggingface.co/a/b: offline mode is enabled.",
    "Cannot find an appropriate cached snapshot folder and outgoing traffic has been disabled.",
    "We couldn't connect to 'https://huggingface.co' to load the files",
])
def test_a_loaded_engine_may_still_fetch_another_language(engine, monkeypatch, message):
    _internet(monkeypatch, working=False)
    engine.sidecar_script().write_text(ENGINE.replace('"offline mode"', repr(message)), encoding="utf-8")
    engine.generate("hello")
    loaded = engine._proc
    assert engine.generate("needs a file").shape[-1] == 20
    assert engine._proc is not loaded


def test_a_retry_that_never_started_is_forgotten(engine, monkeypatch):
    _internet(monkeypatch, working=False)
    spawn = type(engine)._spawn

    def refuse_the_retry(self):
        if getattr(self, "_retry_with_hub", False):
            raise RuntimeError("licence no longer accepted")
        return spawn(self)

    monkeypatch.setattr(type(engine), "_spawn", refuse_the_retry)
    with pytest.raises(RuntimeError, match="licence"):
        engine.generate("needs a file")
    assert engine._retry_with_hub is False  # a health check may start it next
    assert engine.generate("hello").shape[-1] == 10


def test_a_working_mirror_is_still_tried_after_the_offline_start(engine, monkeypatch):
    _internet(monkeypatch, working=False)
    asked = []

    def switch(self, proc, reply):
        asked.append(reply["message"])
        self._reap_unusable_process(proc)
        return True

    monkeypatch.setattr(type(engine), "_retry_changed_download_endpoint", switch)
    with pytest.raises(RuntimeError, match="the real reason"):
        engine.generate("always fails")
    assert asked == ["the real reason"]  # after the offline start failed, and only once


def test_an_engine_that_does_not_ask_the_hub_causes_no_lookup(engine, monkeypatch):
    looked_up = _internet(monkeypatch, working=False)
    type(engine).asks_hub_when_loading = False
    assert engine.generate("hello").shape[-1] == 20 and looked_up == []


def test_the_users_own_setting_is_left_alone(engine, monkeypatch):
    looked_up = _internet(monkeypatch, working=False)
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    assert engine.generate("hello").shape[-1] == 20 and looked_up == []


def _look_up(monkeypatch, answer, proxies=None):
    hosts = []

    def getaddrinfo(host, *args, **kwargs):
        hosts.append(host)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(urllib.request, "getproxies", lambda: proxies or {})
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return hosts


def test_only_a_failed_lookup_means_no_internet(monkeypatch):
    hosts = _look_up(monkeypatch, socket.gaierror(8, "not known"))
    assert endpoint_race.hub_unreachable(None) is True
    assert endpoint_race.hub_unreachable("https://hf-mirror.com") is True
    assert hosts == ["huggingface.co", "hf-mirror.com"]
    _look_up(monkeypatch, [])
    assert endpoint_race.hub_unreachable(None) is False
    _look_up(monkeypatch, OSError("something else"))
    assert endpoint_race.hub_unreachable(None) is False


def test_a_proxy_looks_names_up_itself(monkeypatch):
    hosts = _look_up(monkeypatch, socket.gaierror(8, "not known"), {"https": "http://proxy:3128"})
    assert endpoint_race.hub_unreachable(None) is False and hosts == []


@pytest.mark.parametrize("module,name", [
    ("confucius4", "Confucius4Backend"),
    ("dots_tts", "DotsTTSBackend"),
    ("indextts", "IndexTTS2Backend"),
    ("moss_sfx", "MossSfxBackend"),
    ("moss_tts_nano_subprocess", "MossTTSNanoSubprocessBackend"),
    ("pockettts", "PocketTTSBackend"),
    ("supertonic3.backend", "Supertonic3Backend"),
])
def test_the_engines_that_ask_the_hub_say_so(module, name):
    assert getattr(importlib.import_module(f"engines.{module}"), name).asks_hub_when_loading
