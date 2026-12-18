"""Discovery contract for VoiceStudio's local speech platform.

Interfaces should discover this document instead of hard-coding whichever
dictation route the desktop happens to use.  Endpoint URLs are relative so the
same response works on loopback, a tailnet GPU host, and a reverse proxy.
"""
from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from core.version import APP_VERSION
from services.expression import native_reaction_tags_by_engine
from services.ssml_lite import EMPHASIS_SPEED, FAST_SPEED, SLOW_SPEED

router = APIRouter(tags=["Speech Platform"])
logger = logging.getLogger("omnivoice.speech_platform")

SPEECH_PROTOCOL = "voicestudio.speech.v1"
STREAM_PATH = "/v1/audio/transcriptions/stream"


class EndpointCapability(BaseModel):
    path: str
    transport: Literal["http", "websocket", "mcp-streamable-http", "mcp-stdio"]
    method: str | None = None
    protocol: str | None = None


class StreamInputCapability(BaseModel):
    framing: Literal["binary"] = "binary"
    formats: list[str]
    default_format: str
    sample_rate_query: str = "sr"
    end_control: dict[str, str]


class StreamOutputCapability(BaseModel):
    framing: Literal["json"] = "json"
    events: list[str]
    final_kinds: list[str]


class InlineTagCapabilities(BaseModel):
    # The OpenAI-compatible synthesis path is not a Generate markup contract.
    applies_to: list[str] = Field(default_factory=lambda: [
        "POST /generate", "MCP generate_speech",
    ])
    common: list[str] = Field(default_factory=lambda: [
        "[pause]", "[pause Nms]", "[pause Ns]",
        "[slow]…[/slow]", "[fast]…[/fast]", "[emphasis]…[/emphasis]",
        "[spell]…[/spell]",
    ])
    speed_multipliers: dict[str, float] = Field(default_factory=lambda: {
        "slow": SLOW_SPEED, "fast": FAST_SPEED, "emphasis": EMPHASIS_SPEED,
    })
    native_reactions_by_engine: dict[str, list[str]] = Field(
        default_factory=native_reaction_tags_by_engine,
    )
    unknown: Literal["passed_through"] = "passed_through"


class SpeechFeatureCapabilities(BaseModel):
    batch_transcription: bool = True
    streaming_transcription: bool = True
    partial_transcripts: bool = True
    utterance_finals: bool = True
    session_summary: bool = True
    word_timestamps: bool = True
    local_refinement: bool = True
    acoustic_echo_cancellation: bool = True
    native_dictation_control: bool = False
    inline_tags: InlineTagCapabilities = Field(default_factory=InlineTagCapabilities)


class SpeechAuthCapabilities(BaseModel):
    loopback: Literal["none"] = "none"
    remote: Literal["bearer"] = "bearer"
    header: str = "Authorization: Bearer <OMNIVOICE_API_KEY>"
    browser_session_endpoint: str = "/api/auth/session"
    websocket_ticket_endpoint: str = "/api/auth/ws-ticket"
    websocket_ticket_query_parameter: Literal["ws_ticket"] = "ws_ticket"


class InlineTagDialect(BaseModel):
    """What an engine does with tags typed into the text (#4693).

    Span tags and pauses apply to /generate and MCP generate_speech.
    The OpenAI speech route does not plan these spans. Unknown tags differ
    from recognized tags whose controls the selected engine refuses.
    """

    pause: bool = Field(
        default=True,
        description="[pause], [pause 500ms], [pause 1.5s]: silence planned by VoiceStudio.",
    )
    markup: list[str] = Field(
        description="VoiceStudio span tags this engine accepts, e.g. \"slow\" for [slow]…[/slow].",
    )
    reactions: list[str] = Field(
        description="Reaction tags the engine's own tokenizer renders where typed, e.g. \"[laughter]\".",
    )
    unknown: Literal["spoken"] = "spoken"
    semantics: dict[str, str]


TTSMode = Literal["clone", "design", "instruct", "emotion", "preset_voices", "voice_conversion"]


class TTSEngineCapability(BaseModel):
    """Static description of one text-to-speech engine (#4693, #4696).

    Declared metadata only: it never probes, installs or loads the engine.
    ``GET /engines/tts`` reports whether it is installed and usable on this
    computer.
    """

    display_name: str
    languages: list[str] | None = Field(
        description='ISO codes; ["multi"] for a many-language model; null when it depends on the model loaded.',
    )
    modes: list[TTSMode]
    emotion: Literal["graded", "direction", "preset", "none"]
    inline_tags: InlineTagDialect
    platforms: list[str] = Field(description="Compute families the engine can use: cuda, rocm, mps, vulkan, cpu…")
    min_vram_gb: float | None = Field(
        description="Comfortable dedicated VRAM; a guide, never enforced (null: no meaningful floor).",
    )
    isolation: Literal["in-process", "subprocess"]
    docs_url: str | None = None


class SpeechCapabilities(BaseModel):
    schema_: Literal["voicestudio.speech-capabilities"] = Field(
        default="voicestudio.speech-capabilities",
        serialization_alias="schema",
    )
    protocol: Literal["voicestudio.speech.v1"] = SPEECH_PROTOCOL
    protocol_version: Literal["1.0"] = "1.0"
    service: str = "VoiceStudio"
    service_version: str = APP_VERSION
    local_first: bool = True
    endpoints: dict[str, EndpointCapability]
    stream_input: StreamInputCapability
    stream_output: StreamOutputCapability
    features: SpeechFeatureCapabilities
    authentication: SpeechAuthCapabilities
    tts_engines: dict[str, TTSEngineCapability] = Field(default_factory=dict)


def _static_languages(cls) -> list[str] | None:
    """The engine's declared language codes, read without constructing it.

    ``supported_languages`` is a property on most engines; calling its getter
    on a bare instance skips ``__init__`` (which can register sidecar exit
    handlers). An engine whose answer needs a loaded model reports None.
    """
    declared = getattr(cls, "supported_languages", None)
    if isinstance(declared, property) and declared.fget is not None:
        try:
            declared = declared.fget(object.__new__(cls))
        except Exception:  # noqa: BLE001 - model-dependent: unknown here
            return None
    if not isinstance(declared, (list, tuple)) or not declared:
        return None
    codes = [code for code in declared if isinstance(code, str)]
    return codes or None


def _tts_engine_capability(bid: str, cls) -> TTSEngineCapability:
    from services import ssml_lite
    from services.expression import expression_caps
    from services.tts_backend import MLXAudioBackend, _engine_docs_url, preset_voices_of, voice_design_support

    modes: list[str] = []
    cloning = getattr(cls, "supports_cloning", True) is True
    design = voice_design_support(cls) is True
    presets = bool(preset_voices_of(cls))
    languages = _static_languages(cls)
    if cls is MLXAudioBackend:
        key = cls.curated_key_for(cls.configured_identity())
        cloning = key in cls.cloning_model_keys
        design = key == "qwen3-tts"
        presets = key == "kokoro"
        languages = list(cls.CURATED_MODEL_LANGUAGES.get(key, ())) or None
    if cloning:
        modes.append("clone")
    if design:
        modes.append("design")
    if getattr(cls, "instruct_directs_delivery", False) is True:
        modes.append("instruct")
    if getattr(cls, "supports_emotion", False) is True:
        modes.append("emotion")
    if presets:
        modes.append("preset_voices")
    if getattr(cls, "supports_voice_conversion", False) is True:
        modes.append("voice_conversion")
    caps = expression_caps(cls)
    speed = getattr(cls, "honours_speed", True) is not False
    markup = (["slow", "fast", "emphasis"] if speed else []) + ["spell"]
    semantics = {
        "pause": "the requested silence, plus any line or paragraph gap",
        "spell": "the letters are spoken one by one",
    }
    if speed:
        semantics.update(
            slow=f"{ssml_lite.SLOW_SPEED}x speed for the span",
            fast=f"{ssml_lite.FAST_SPEED}x speed for the span",
            emphasis=f"{ssml_lite.EMPHASIS_SPEED}x speed for the span",
        )
    floor = float(getattr(cls, "min_vram_gb", 0.0) or 0.0)
    name = getattr(cls, "display_name", bid)
    return TTSEngineCapability(
        display_name=name if isinstance(name, str) else bid,
        languages=languages,
        modes=modes,
        emotion=caps["emotion"],
        inline_tags=InlineTagDialect(markup=markup, reactions=caps["tags"], semantics=semantics),
        platforms=[str(p) for p in getattr(cls, "gpu_compat", ("cpu",))],
        min_vram_gb=floor or None,
        isolation="subprocess" if (
            getattr(cls, "_is_subprocess_isolated", False) or getattr(cls, "runs_out_of_process", False)
        ) else "in-process",
        docs_url=_engine_docs_url(bid),
    )


def tts_engine_capabilities() -> dict[str, TTSEngineCapability]:
    """Every registered TTS engine's declared capabilities, keyed by engine id.

    An engine whose module cannot be imported here is left out rather than
    failing the whole discovery document.
    """
    from services.tts_backend import _REGISTRY

    engines: dict[str, TTSEngineCapability] = {}
    for bid in list(_REGISTRY):
        try:
            engines[bid] = _tts_engine_capability(bid, _REGISTRY[bid])
        except Exception:  # noqa: BLE001 - optional metadata never fails discovery
            logger.debug("No capability entry for TTS engine %s", bid, exc_info=True)
    return engines


def speech_capabilities() -> SpeechCapabilities:
    """Return the stable, side-effect-free integration contract."""
    endpoints = {
        "capabilities": EndpointCapability(
            path="/.well-known/voicestudio-speech",
            transport="http",
            method="GET",
        ),
        "tts_engine_capabilities": EndpointCapability(
            path="/engines/tts",
            transport="http",
            method="GET",
            protocol="voicestudio.tts-engine-capabilities.v1",
        ),
        "batch_transcription": EndpointCapability(
            path="/v1/audio/transcriptions",
            transport="http",
            method="POST",
            protocol="openai.audio.transcriptions",
        ),
        "streaming_transcription": EndpointCapability(
            path=STREAM_PATH,
            transport="websocket",
            protocol=SPEECH_PROTOCOL,
        ),
        "mcp": EndpointCapability(
            path="/mcp",
            transport="mcp-streamable-http",
            method="POST",
            protocol="mcp",
        ),
        "tts_engines": EndpointCapability(
            path="/engines/tts",
            transport="http",
            method="GET",
        ),
        "mcp_stdio": EndpointCapability(
            path="python -m backend.mcp_shim",
            transport="mcp-stdio",
            protocol="mcp",
        ),
    }
    return SpeechCapabilities(
        endpoints=endpoints,
        stream_input=StreamInputCapability(
            formats=[
                "audio/pcm;encoding=s16le;channels=1",
                "audio/webm;codecs=opus",
            ],
            default_format="audio/webm;codecs=opus",
            end_control={"type": "input_audio.end"},
        ),
        stream_output=StreamOutputCapability(
            events=["session.started", "status", "partial", "final", "error"],
            final_kinds=["utterance", "summary"],
        ),
        # Native dictation control was served by the retired Tauri shell;
        # the field stays in the v1 schema and is always false.
        features=SpeechFeatureCapabilities(native_dictation_control=False),
        authentication=SpeechAuthCapabilities(),
        tts_engines=tts_engine_capabilities(),
    )


@router.get(
    "/.well-known/voicestudio-speech",
    response_model=SpeechCapabilities,
    response_model_by_alias=True,
)
@router.get(
    "/v1/audio/capabilities",
    response_model=SpeechCapabilities,
    response_model_by_alias=True,
)
def get_speech_capabilities() -> SpeechCapabilities:
    """Advertise batch, streaming, and agent-facing speech transports.

    A plain ``def`` so FastAPI runs it in its threadpool: the first call
    imports every TTS engine module for the ``tts_engines`` matrix.
    """
    return speech_capabilities()
