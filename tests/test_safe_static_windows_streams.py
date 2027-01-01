"""Windows NTFS alternate-data-stream names must not reach through the gates.

``OutputMediaFiles`` decides from the URL's final path component whether a
request is for a private music take (which needs a consumer credential) or
for a staging file (which must never be served at all). On Windows a path
component may carry an NTFS stream suffix (``song.wav::$DATA``): the name the
gate inspects still ends in the suffix while the lookup opens the base stream
and serves the file bytes. Reproduced on a Windows host:
``/audio/music-take-<32hex>.wav::$DATA`` answered 200 without a credential,
where the plain name answers 403.

A stream-suffixed request must be refused before the filesystem is consulted
at all: on POSIX a colon path would 404 from a missing file anyway, so the
lookup spy below is what makes the test fail before the fix on every host.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

REMOTE = ("192.0.2.50", 50000)
MUSIC_TAKE = "music-take-" + "a" * 32 + ".wav"


@pytest.fixture
def outputs(tmp_path, monkeypatch):
    from core.safe_static import OutputMediaFiles

    (tmp_path / "1234abcd.wav").write_bytes(b"speech")
    (tmp_path / MUSIC_TAKE).write_bytes(b"song")
    staging = tmp_path / "stage"
    staging.mkdir()
    (staging / "track.wav").write_bytes(b"pending")
    media = OutputMediaFiles(directory=tmp_path)
    looked_up = []
    lookup = media.lookup_path

    def recording_lookup(path):
        looked_up.append(path)
        return lookup(path)

    monkeypatch.setattr(media, "lookup_path", recording_lookup)
    app = FastAPI()
    app.mount("/audio", media)
    return TestClient(app, client=REMOTE), looked_up


def test_plain_names_keep_their_gates(outputs):
    client, looked_up = outputs
    assert client.get("/audio/1234abcd.wav").content == b"speech"
    assert client.get("/audio/" + MUSIC_TAKE).status_code == 403
    assert client.get("/audio/stage/track.wav").status_code == 404
    # The spy is live: the ordinary name went through to the filesystem.
    assert "1234abcd.wav" in looked_up


@pytest.mark.parametrize("suffix", ["::$DATA", ":$DATA", ":Zone.Identifier", ":stream"])
def test_stream_suffix_cannot_read_a_gated_music_take(outputs, suffix):
    client, looked_up = outputs
    response = client.get("/audio/" + MUSIC_TAKE + suffix)
    assert response.status_code == 404
    assert response.content != b"song"
    assert looked_up == []


@pytest.mark.parametrize("suffix", ["::$DATA", ":Zone.Identifier"])
def test_stream_suffix_cannot_read_staging_track(outputs, suffix):
    client, looked_up = outputs
    response = client.get("/audio/stage/track.wav" + suffix)
    assert response.status_code == 404
    assert response.content != b"pending"
    assert looked_up == []
