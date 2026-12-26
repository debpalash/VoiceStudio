"""MCP catalogue, dub-prep and job tools, resources, prompts and annotations.

The backend is a stub FastAPI app (no GPU, no models); the tools reach it
in-process exactly as they do when mounted."""
import asyncio
import json
import os
import threading

import pytest

pytest.importorskip("mcp")


def _text(reply):
    blocks = reply[0] if isinstance(reply, tuple) else reply
    return blocks[0].text


def _call(server, tool, **arguments):
    return json.loads(_text(asyncio.run(server.call_tool(tool, arguments))))


@pytest.fixture
def stub(monkeypatch):
    from fastapi import FastAPI, File, Form, HTTPException, UploadFile
    from fastapi.responses import JSONResponse
    import mcp_server

    seen = {"uploads": [], "queries": []}
    backend = FastAPI()

    @backend.get("/engines")
    async def engines():
        return {"tts": {"active": "omnivoice"}, "asr": {}, "llm": {}}

    @backend.get("/gallery/voices")
    async def gallery(search: str | None = None, category: str | None = None, limit: int = 50):
        seen["queries"].append({"search": search, "category": category, "limit": limit})
        return [{"id": "g1", "name": "Ada", "audio_path": "C:\\Users\\alice\\voices\\g1.wav"}]

    @backend.get("/projects")
    async def projects():
        return [{"id": f"p{i}", "name": f"P{i}"} for i in range(5)]

    @backend.get("/projects/{project_id}")
    async def project(project_id: str):
        if project_id == "big":
            return {"id": "big", "state_json": "x", "state": {"blob": "y" * 30_000}}
        if project_id != "p1":
            raise HTTPException(404, "Project not found")
        return {"id": "p1", "state_json": "{}", "state": {"tracks": 2}}

    @backend.get("/history")
    async def history(text_limit: int | None = None):
        seen["queries"].append({"text_limit": text_limit})
        return [{"id": f"h{i}", "text": "hi"} for i in range(30)]

    @backend.get("/history/{history_id}")
    async def one_history(history_id: str):
        if history_id == "gone":
            raise HTTPException(404, "That take no longer exists.")
        return {"id": history_id, "text": "full text"}

    @backend.get("/dub/history")
    async def dub_history():
        return [{"id": "d1", "filename": "a.mp4"}]

    @backend.post("/dub/upload")
    async def dub_upload(
        video: UploadFile = File(...),
        input_type: str = Form("video"),
        source_lang: str | None = Form(None),
        separate_background: bool = Form(True),
    ):
        seen["uploads"].append({
            "name": video.filename, "bytes": await video.read(),
            "input_type": input_type, "source_lang": source_lang,
            "separate_background": separate_background,
        })
        return JSONResponse(
            {"job_id": "j1", "task_id": "prep_j1", "filename": video.filename}, status_code=202,
        )

    @backend.get("/jobs")
    async def jobs(status: str | None = None, limit: int = 100):
        seen["queries"].append({"status": status, "limit": limit})
        return [{"id": "prep_j1", "type": "prep", "project_id": None, "status": "running",
                 "created_at": 1.0, "updated_at": 2.0, "finished_at": None, "error": None,
                 "meta_json": "{\"secret\": 1}"}]

    @backend.get("/jobs/{job_id}")
    async def job(job_id: str):
        if job_id != "prep_j1":
            raise HTTPException(404, "No such job.")
        return {"id": "prep_j1", "type": "prep", "project_id": None, "status": "failed",
                "created_at": 1.0, "updated_at": 2.0, "finished_at": 3.0,
                "error": "ffmpeg failed in C:\\Users\\alice\\job", "meta_json": "{\"n\": 1}"}

    @backend.get("/profiles")
    async def profiles():
        return [{"id": "v1", "name": "Morgan"}]

    monkeypatch.delenv("OMNIVOICE_API_URL", raising=False)
    monkeypatch.delenv("OMNIVOICE_MCP_BASE_PATH", raising=False)
    return mcp_server.create_mcp_server(app=backend), seen


def test_new_surface_is_listed(stub):
    server, _ = stub
    tools = {t.name for t in asyncio.run(server.list_tools())}
    assert tools >= {
        "list_engines", "search_gallery_voices", "list_projects", "get_project",
        "list_history", "get_generation", "list_dub_history", "start_dub_prep",
        "list_jobs", "get_job_status",
    }
    resources = {str(r.uri) for r in asyncio.run(server.list_resources())}
    assert resources >= {"voices://all", "languages://popular", "engines://installed",
                         "projects://recent"}
    prompts = {p.name for p in asyncio.run(server.list_prompts())}
    assert prompts == {"narrate_script", "dub_video", "clone_voice_from_sample"}


def test_every_tool_declares_annotations_and_title(stub):
    server, _ = stub
    for tool in asyncio.run(server.list_tools()):
        assert tool.annotations is not None, tool.name
        assert tool.annotations.openWorldHint is False, tool.name
        assert tool.annotations.destructiveHint is False, tool.name
        assert tool.title, tool.name
        assert tool.description, tool.name


def test_read_only_hint_matches_side_effects(stub):
    server, _ = stub
    hints = {t.name: t.annotations.readOnlyHint for t in asyncio.run(server.list_tools())}
    for name in ("list_voices", "list_engines", "list_jobs", "get_job_status",
                 "search_gallery_voices", "check_health", "transcribe"):
        assert hints[name] is True, name
    for name in ("generate_speech", "clone_voice", "design_voice", "start_dub_prep"):
        assert hints[name] is False, name


def test_engines_projects_history_and_dub_history(stub):
    server, seen = stub
    assert _call(server, "list_engines")["tts"]["active"] == "omnivoice"
    assert len(_call(server, "list_projects", limit=2)) == 2
    assert _call(server, "get_project", project_id="p1")["state"] == {"tracks": 2}
    assert "state_json" not in _call(server, "get_project", project_id="p1")
    assert len(_call(server, "list_history", limit=3)) == 3
    assert {"text_limit": 500} in seen["queries"]
    assert _call(server, "get_generation", history_id="h9")["text"] == "full text"
    assert _call(server, "list_dub_history")[0]["id"] == "d1"


def test_oversized_project_state_is_omitted(stub):
    server, _ = stub
    result = _call(server, "get_project", project_id="big")
    assert "state" not in result and "state_omitted" in result


def test_missing_items_and_bad_ids_become_structured_errors(stub):
    server, _ = stub
    assert "not found" in _call(server, "get_project", project_id="nope")["error"].lower()
    assert "no longer exists" in _call(server, "get_generation", history_id="gone")["error"]
    assert "error" in _call(server, "get_project", project_id="../etc")
    assert "error" in _call(server, "get_job_status", job_id="a/b")


def test_gallery_search_forwards_filters_clamps_and_scrubs(stub):
    server, seen = stub
    out = _call(server, "search_gallery_voices", query="ada", category="x", limit=9999)
    assert seen["queries"][-1] == {"search": "ada", "category": "x", "limit": 100}
    assert "alice" not in json.dumps(out)


def test_jobs_are_summarised_and_validated(stub):
    server, seen = stub
    listed = _call(server, "list_jobs", status="active")
    assert "meta_json" not in listed[0] and listed[0]["status"] == "running"
    assert seen["queries"][-1]["status"] == "active"
    assert "error" in _call(server, "list_jobs", status="bogus")

    status = _call(server, "get_job_status", job_id="prep_j1")
    assert status["status"] == "failed" and status["meta"] == {"n": 1}
    assert "alice" not in status["error"]
    assert "error" in _call(server, "get_job_status", job_id="missing")


def test_dub_prep_streams_a_confined_file(stub, monkeypatch, tmp_path):
    server, seen = stub
    monkeypatch.setenv("OMNIVOICE_MCP_BASE_PATH", str(tmp_path))
    (tmp_path / "clip.mp4").write_bytes(b"VIDEO-BYTES")

    result = _call(server, "start_dub_prep", media_path="clip.mp4",
                   source_lang="en", separate_background=False)
    assert result["job_id"] == "j1" and result["task_id"] == "prep_j1"
    upload = seen["uploads"][0]
    assert upload["bytes"] == b"VIDEO-BYTES" and upload["name"] == "clip.mp4"
    assert upload["source_lang"] == "en" and upload["separate_background"] is False


def test_dub_prep_refuses_paths_outside_or_without_base(stub, monkeypatch, tmp_path):
    server, seen = stub
    assert "OMNIVOICE_MCP_BASE_PATH is not set" in _call(
        server, "start_dub_prep", media_path=str(tmp_path / "a.mp4"))["error"]

    base = tmp_path / "base"
    base.mkdir()
    (tmp_path / "secret.mp4").write_bytes(b"x")
    monkeypatch.setenv("OMNIVOICE_MCP_BASE_PATH", str(base))
    for attempt in ("../secret.mp4", str(tmp_path / "secret.mp4")):
        assert "outside" in _call(server, "start_dub_prep", media_path=attempt)["error"]
    assert "no such file" in _call(server, "start_dub_prep", media_path="gone.mp4")["error"]
    (base / "sub").mkdir()
    # A directory is refused as an error reply, never an unhandled exception
    # (Windows cannot open it at all; POSIX opens it and must say not regular).
    reply = _call(server, "start_dub_prep", media_path="sub")
    assert "error" in reply
    if os.name == "posix":
        assert "not a regular file" in reply["error"]
    (base / "empty.mp4").write_bytes(b"")
    assert "empty" in _call(server, "start_dub_prep", media_path="empty.mp4")["error"]
    assert "input_type" in _call(server, "start_dub_prep", media_path="a", input_type="gif")["error"]
    assert seen["uploads"] == []


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs are POSIX-only")
def test_file_paths_refuse_a_fifo_without_blocking(stub, monkeypatch, tmp_path):
    """A FIFO with no writer must be refused at once, not block the open."""
    import mcp_server

    server, seen = stub
    monkeypatch.setenv("OMNIVOICE_MCP_BASE_PATH", str(tmp_path))
    os.mkfifo(tmp_path / "pipe")
    results = {}

    def run():
        results["dub"] = _call(server, "start_dub_prep", media_path="pipe")
        results["audio"] = mcp_server._read_input_audio(None, "pipe")

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout=10)
    assert not worker.is_alive(), "opening a FIFO blocked"
    assert "not a regular file" in results["dub"]["error"]
    assert results["audio"][0] is None
    assert "not a regular file" in results["audio"][1]
    assert seen["uploads"] == []


def test_engine_list_is_short_enough_for_an_agent():
    """The full inventory was about 86 KB in every ``list_engines`` answer."""
    import mcp_server

    engine = {
        "id": "omnivoice", "display_name": "OmniVoice", "available": False,
        "reason": "Not installed.", "hint": None, "supports_cloning": True,
        "supports_emotion": False, "license_required": True, "license_accepted": False,
        "install_hint": "pip install omnivoice",
        "expression_caps": {"emotion": "none", "tags": ["[sigh]"]},
        "capabilities": {"language_codes": ["en", "zh"], "modes": ["clone", "instruct"], "platforms": ["cpu"]},
        "disk_usage": {"estimate": {"model_download_bytes": 1}},
        "execution_evidence": {"runtime_versions": {"python": "3.11"}},
        "supported_language_names": ["English"] * 600,
    }
    many = {"id": "b", "available": True,
            "capabilities": {"language_codes": [str(n) for n in range(600)]}}
    short = mcp_server._engine_inventory({
        "tts": {"active": "omnivoice", "active_model": "m", "backends": [engine, many]},
        "llm": {"active": None, "backends": []},
    })
    assert short["tts"]["active"] == "omnivoice" and short["tts"]["active_model"] == "m"
    assert short["tts"]["backends"] == [
        {"id": "omnivoice", "display_name": "OmniVoice", "available": False,
         "reason": "Not installed.", "supports_cloning": True, "license_required": True,
         "license_accepted": False, "expression_tags": ["[sigh]"],
         "modes": ["clone", "instruct"], "languages": ["en", "zh"]},
        {"id": "b", "available": True, "languages": "600 languages"},
    ]
    assert short["llm"] == {"active": None, "backends": []}


def test_an_engine_that_only_takes_directions_says_so():
    import mcp_server
    from api.public_engine_metadata import tts_engine_capabilities

    engine = {"id": "voxcpm2", "available": True,
              "expression_caps": {"emotion": "direction", "tags": []}}
    engine["capabilities"] = tts_engine_capabilities(engine)
    short = mcp_server._engine_inventory({"tts": {"backends": [engine]}})
    assert short["tts"]["backends"][0]["modes"] == ["instruct"]


def test_list_engines_and_its_resource_send_the_short_list(stub, monkeypatch):
    import mcp_server

    server, _ = stub
    monkeypatch.setattr(mcp_server, "_engine_inventory", lambda data: {"short": sorted(data)})
    assert "short" in _call(server, "list_engines")
    contents = asyncio.run(server.read_resource("engines://installed"))
    assert "short" in json.loads(next(iter(contents)).content)


def test_the_server_reports_the_apps_version(stub):
    from core.version import APP_VERSION

    server, _ = stub
    assert server._mcp_server.create_initialization_options().server_version == APP_VERSION


def test_resources_return_json(stub):
    server, _ = stub

    def read(uri):
        contents = asyncio.run(server.read_resource(uri))
        return json.loads(next(iter(contents)).content)

    assert read("voices://all")[0]["id"] == "v1"
    assert read("languages://popular")["total"] == 646
    assert read("engines://installed")["tts"]["active"] == "omnivoice"
    assert len(read("projects://recent")) == 5


def test_prompts_reference_real_tools(stub):
    server, _ = stub
    tool_names = {t.name for t in asyncio.run(server.list_tools())}

    def render(prompt, **args):
        result = asyncio.run(server.get_prompt(prompt, args))
        return "\n".join(m.content.text for m in result.messages)

    narrate = render("narrate_script", script="Hello world", voice="Morgan", style="calm")
    assert "Hello world" in narrate and "Morgan" in narrate and "generate_speech" in narrate
    dub = render("dub_video", media_path="a.mp4", target_language="es")
    assert "start_dub_prep" in dub and "get_job_status" in dub
    clone = render("clone_voice_from_sample", sample_path="me.wav", name="Me")
    assert "clone_voice" in clone and "transcribe" in clone
    for text in (narrate, dub, clone):
        for word in ("start_dub_prep", "get_job_status", "generate_speech", "list_voices",
                     "clone_voice", "transcribe", "check_health", "list_dub_history"):
            if word in text:
                assert word in tool_names
