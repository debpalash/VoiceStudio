"""Run the documented Stop hook without a model, network access or audio output."""

import http.client
import io
import json
import re
import runpy
import sqlite3
import subprocess
import sys
import wave
from contextlib import closing
from pathlib import Path

import pytest


@pytest.mark.parametrize("port", [3900, 3912])
def test_stop_hook_plays_long_replies_under_one_lock(tmp_path, monkeypatch, port):
    monkeypatch.delenv("OMNIVOICE_PORT", raising=False)
    if port != 3900:
        monkeypatch.setenv("OMNIVOICE_PORT", str(port))
    guide = (Path(__file__).resolve().parents[1] / "docs/mcp.md").read_text(encoding="utf-8")
    section = guide.split("## Claude Code: speak the final reply", 1)[1].split("\n## ", 1)[0]
    script = tmp_path / "speak.py"
    script.write_text(section.split("```python\n", 1)[1].split("```", 1)[0], encoding="utf-8")
    settings = json.loads(re.search(r"```json\n(.+?)```", section, re.S)[1])
    hook = settings["hooks"]["Stop"][0]["hooks"][0]
    assert hook["async"] and script.name in hook["command"]

    message = "a" * 4095 + "🌍" + "b" * 10
    payload = json.dumps({"last_assistant_message": message}).encode()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(payload)))
    monkeypatch.setenv("OMNIVOICE_API_KEY", "local-test")
    audio = io.BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", ""))
        wav.writeframes(bytes(2 * 8000 * 185))
    events = []

    def request(self, method, path, body, headers):
        assert (self.host, self.port, method, path) == ("127.0.0.1", port, "POST", "/v1/audio/speech")
        assert self.timeout > 1800
        assert headers["Authorization"] == "Bearer local-test"
        data = json.loads(body)
        assert data["response_format"] == "wav"
        assert 0 < len(data["input"]) <= 4096
        events.append(data["input"])

    def play(command, *, input, timeout, check):
        assert command[0] == "ffplay" and check
        assert input == audio.getvalue() and 185 < timeout < 300
        with closing(sqlite3.connect(script.with_suffix(".lock"), timeout=0)) as other:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("BEGIN IMMEDIATE")
        events.append("played")

    class Response:
        status = 200

        def read(self):
            return audio.getvalue()

    monkeypatch.setattr(http.client.HTTPConnection, "request", request)
    monkeypatch.setattr(http.client.HTTPConnection, "getresponse", lambda self: Response())
    monkeypatch.setattr(subprocess, "run", play)
    runpy.run_path(str(script), run_name="__main__")
    assert events == [message[:4096], "played", message[4096:], "played"]
    with closing(sqlite3.connect(script.with_suffix(".lock"), timeout=0)) as next_session:
        next_session.execute("BEGIN IMMEDIATE")
