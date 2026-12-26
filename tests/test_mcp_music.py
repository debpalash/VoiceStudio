"""MCP music generation tool: wraps /music/generate and hands back WAV audio."""
import asyncio
import base64
import json
from pathlib import Path

import pytest

pytest.importorskip("mcp")

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00"


def _call(server, tool, **arguments):
    reply = asyncio.run(server.call_tool(tool, arguments))
    blocks = reply[0] if isinstance(reply, tuple) else reply
    return json.loads(blocks[0].text)


@pytest.fixture
def stub(monkeypatch):
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse, Response
    import mcp_server

    backend = FastAPI()
    seen = {"body": None, "audio_paths": [], "status": 200, "detail": None, "backend": backend}

    # The music router is mounted under /api/music, unlike the speech routes
    # that MCP calls at the app root. Registering the real path catches a
    # missing prefix (the tool used to POST /music/generate and get HTTP 405).
    @backend.post("/api/music/generate")
    async def generate(body: dict):
        seen["body"] = body
        if seen["detail"]:
            return JSONResponse({"detail": seen["detail"]}, status_code=seen["status"])
        return {
            "id": "music-take-abc123",
            "audio_url": "/audio/music-take-abc123.wav",
            "duration_s": float(body["duration"]),
            "seed": body.get("seed", 42),
        }

    @backend.get("/audio/{filename}")
    async def audio(filename: str):
        seen["audio_paths"].append(filename)
        return Response(content=WAV, media_type="audio/wav")

    for name in (
        "OMNIVOICE_API_URL", "OMNIVOICE_MCP_OUTPUT_MODE", "OMNIVOICE_MCP_BASE_PATH",
        "OMNIVOICE_MCP_TIMEOUT_S",
    ):
        monkeypatch.delenv(name, raising=False)
    return mcp_server.create_mcp_server(app=backend), seen


def test_music_tool_is_listed_and_creates(stub):
    server, _ = stub
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    assert "generate_music" in tools
    tool = tools["generate_music"]
    assert tool.annotations is not None
    assert tool.annotations.readOnlyHint is False
    assert tool.annotations.destructiveHint is False
    assert tool.annotations.openWorldHint is False
    assert tool.title and "music" in tool.description.lower()


def test_generate_music_shapes_request_and_returns_wav(stub):
    server, seen = stub
    result = _call(
        server, "generate_music",
        prompt="  Warm jazz trio  ",
        lyrics="[Verse]\nRain",
        duration=15,
        seed=7,
        score=True,
        direction={"genre": "jazz", "bpm": 92, "mood": "  "},
    )
    assert seen["body"] == {
        "prompt": "Warm jazz trio",
        "lyrics": "[Verse]\nRain",
        "duration": 15,
        "score": True,
        "seed": 7,
        "direction": {"genre": "jazz", "bpm": "92"},
    }
    assert seen["audio_paths"] == ["music-take-abc123.wav"]
    assert result["id"] == "music-take-abc123"
    assert result["audio_id"] == "music-take-abc123"
    assert result["seed"] == 7
    assert result["audio_duration_s"] == 15.0
    assert result["format"] == "wav" and result["output_mode"] == "resources"
    assert base64.b64decode(result["wav_base64"]) == WAV
    assert "audio_url" not in result and "output_path" not in result


@pytest.mark.parametrize("override, proxy, prefix, base", [
    (None, {}, "", "http://192.168.1.50:3901"),
    ("https://gpu.example/voicestudio", {}, "", "https://gpu.example/voicestudio"),
    # An HTTPS proxy reaching Docker over plain HTTP, and one serving a sub-path.
    (None, {"X-Forwarded-Proto": "https"}, "", "https://192.168.1.50:3901"),
    (None, {}, "/studio", "http://192.168.1.50:3901/studio"),
])
def test_the_audio_link_opens_from_the_agents_own_computer(
    stub, monkeypatch, override, proxy, prefix, base,
):
    """It was always built on 127.0.0.1, which on another computer is that computer."""
    from contextlib import asynccontextmanager

    import mcp_server
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    _, seen = stub
    monkeypatch.setenv("OMNIVOICE_MCP_OUTPUT_MODE", "files")
    monkeypatch.setenv("OMNIVOICE_MCP_ALLOWED_HOSTS", "192.168.1.50:3901")
    server = mcp_server.create_mcp_server(app=seen["backend"])
    transport = server.streamable_http_app()

    @asynccontextmanager
    async def lifespan(_app):
        async with server.session_manager.run():
            yield

    app = FastAPI(lifespan=lifespan)
    app.mount("/mcp", transport)
    headers = {"Accept": "application/json, text/event-stream", **proxy}

    def send(client, method, params, number=None):
        body = {"jsonrpc": "2.0", "method": method, "params": params}
        reply = client.post(prefix + "/mcp/", headers=headers, json=body if number is None else {**body, "id": number})
        headers.setdefault("Mcp-Session-Id", reply.headers.get("mcp-session-id", ""))
        data = [line[5:] for line in reply.text.splitlines() if line.startswith("data:")]
        return json.loads(data[-1])["result"] if data else None

    with TestClient(app, base_url="http://192.168.1.50:3901",
                    client=("192.168.1.7", 50000), root_path=prefix) as client:
        send(client, "initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                    "clientInfo": {"name": "agent", "version": "1"}}, 1)
        send(client, "notifications/initialized", {})
        if override:
            # The operator's own address wins; the calls it redirects are not under test.
            monkeypatch.setenv("OMNIVOICE_API_URL", override)
            import httpx
            real = httpx.AsyncClient
            monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real(
                transport=httpx.ASGITransport(app=seen["backend"]), base_url="http://backend"))
        reply = send(client, "tools/call",
                     {"name": "generate_music", "arguments": {"prompt": "Ambient", "duration": 5}}, 2)
    result = json.loads(reply["content"][0]["text"])
    assert result["audio_url"] == base + "/audio/music-take-abc123.wav"


def test_generate_music_files_and_both_modes(stub, monkeypatch, tmp_path):
    server, seen = stub
    monkeypatch.setenv("OMNIVOICE_MCP_OUTPUT_MODE", "files")
    monkeypatch.setenv("OMNIVOICE_MCP_BASE_PATH", str(tmp_path))
    result = _call(server, "generate_music", prompt="Ambient", duration=5)
    assert result["output_mode"] == "files"
    assert result["audio_url"].endswith("/audio/music-take-abc123.wav")
    assert "wav_base64" not in result
    output = Path(result["output_path"])
    assert output == tmp_path / "music-take-abc123.wav"
    assert output.read_bytes() == WAV
    assert seen["body"]["duration"] == 5 and "seed" not in seen["body"]

    monkeypatch.setenv("OMNIVOICE_MCP_OUTPUT_MODE", "both")
    monkeypatch.setenv("OMNIVOICE_MCP_BASE_PATH", str(tmp_path / "both"))
    both = _call(server, "generate_music", prompt="Ambient", duration=5)
    assert base64.b64decode(both["wav_base64"]) == WAV
    assert Path(both["output_path"]) == tmp_path / "both" / "music-take-abc123.wav"
    assert Path(both["output_path"]).read_bytes() == WAV
    assert both["audio_url"].endswith("/audio/music-take-abc123.wav")


def test_generate_music_files_without_base_path_notes_it(stub, monkeypatch):
    server, _ = stub
    monkeypatch.setenv("OMNIVOICE_MCP_OUTPUT_MODE", "files")
    result = _call(server, "generate_music", prompt="Ambient", duration=5)
    assert "output_path" not in result
    assert "OMNIVOICE_MCP_BASE_PATH" in result["note"]


def test_generate_music_reports_backend_refusal(stub):
    from mcp.server.fastmcp.exceptions import ToolError

    server, seen = stub
    seen["status"] = 409
    seen["detail"] = "Install ACE Music v1 Flash in Music first."
    with pytest.raises(ToolError, match="Install ACE Music v1 Flash in Music first."):
        asyncio.run(server.call_tool("generate_music", {"prompt": "Jazz"}))


@pytest.mark.parametrize(("arguments", "message"), [
    ({"prompt": "   "}, "prompt cannot be blank"),
    ({"prompt": "Jazz", "duration": 601}, "duration must be between 1 and 600"),
    ({"prompt": "Jazz", "seed": -1}, "seed must be"),
])
def test_generate_music_validates_arguments(stub, arguments, message):
    from mcp.server.fastmcp.exceptions import ToolError

    server, _ = stub
    with pytest.raises(ToolError, match=message):
        asyncio.run(server.call_tool("generate_music", arguments))


def test_music_timeout_follows_the_backend_budget(monkeypatch):
    import mcp_server

    monkeypatch.delenv("OMNIVOICE_MCP_TIMEOUT_S", raising=False)
    monkeypatch.delenv("OMNIVOICE_GPU_QUEUE_TIMEOUT_S", raising=False)
    assert mcp_server._backend_budget_s("music", duration_s=30) == 1800 + 900 + 15 * 30
    assert mcp_server._post_timeout_s("music", duration_s=30) >= 1800 + 900 + 15 * 30
    monkeypatch.setenv("OMNIVOICE_GPU_QUEUE_TIMEOUT_S", "60")
    assert mcp_server._backend_budget_s("music", duration_s=600) == 60 + 900 + 15 * 600
