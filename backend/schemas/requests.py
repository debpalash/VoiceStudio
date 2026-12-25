from pydantic import BaseModel, Field, field_validator, model_validator
from typing import List, Literal, Optional

from services.audio_dsp import EFFECT_PRESETS

class ExportRequest(BaseModel):
    source_filename: str
    authorization: str
    mode: str = "history"

class ExportRecordRequest(BaseModel):
    filename: str
    destination_path: str = "~/Downloads"
    mode: str = "file"

class RevealRequest(BaseModel):
    path: str

class DubSegment(BaseModel):
    source_ids: Optional[List[str]] = None  # Original subtitle cues linked to a narration block.
    start: float
    end: float
    text: str
    instruct: str = ""       # Per-segment voice override
    profile_id: str = ""     # Per-segment voice profile
    speed: Optional[float] = None
    gain: Optional[float] = None  # Per-segment volume (0.0 - 2.0, default 1.0)
    target_lang: Optional[str] = None  # Per-segment language override (ISO code)
    # Phase 4.2 free-form directorial note ("urgent, whispered…"). The client
    # has always sent this; without the field pydantic silently dropped it,
    # so directions never reached TTS and never entered the regen
    # fingerprint (#281).
    direction: Optional[str] = None
    effect_preset: str = "broadcast"   # NEW: DSP preset id (default: broadcast)
    # Echo of the segment's imported caption source id (`webvtt_source.id` /
    # `srt_source.id`) while its text is still that import's text. Without
    # it the job forgets the imported cue markup (#2295).
    cue_source_id: Optional[str] = None

    @field_validator("effect_preset")
    @classmethod
    def validate_effect_preset(cls, v: str) -> str:
        if v not in EFFECT_PRESETS:
            raise ValueError(
                f"Unknown effect preset: {v!r}. "
                f"Valid: {list(EFFECT_PRESETS.keys())}"
            )
        return v

class FitOptions(BaseModel):
    """Optional knob overrides for the `smart_fit` timing strategy.

    All fields default to None — the server fills in the canonical
    defaults (services.fit_planner.FitParams) so old clients and sparse
    payloads behave identically to a fully-populated default payload.
    """
    max_audio_only_rate: Optional[float] = Field(default=None, ge=1, allow_inf_nan=False)  # default 1.2
    audio_rate_cap: Optional[float] = Field(default=None, ge=1, allow_inf_nan=False)       # default 1.5
    video_slow_cap: Optional[float] = Field(default=None, ge=1, allow_inf_nan=False)       # default 2.0
    gap_guard_s: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)          # default 0.05
    # Floor for slowing a short line toward its slot; 1.0 turns the fill off.
    # Default is the server's OMNIVOICE_UNDERRUN_MIN_RATE (0.85).
    min_audio_rate: Optional[float] = Field(default=None, ge=0.5, le=1.0, allow_inf_nan=False)
    allow_video_retime: Optional[bool] = None    # default True

class DubRequest(BaseModel):
    # An empty request has no speech to render; publishing it would replace
    # the language's track with silence.
    segments: List[DubSegment] = Field(min_length=1)
    caption_segments: Optional[List[DubSegment]] = None
    caption_segment_ids: Optional[List[str]] = None
    language: str = "Auto"
    language_code: str = "und"  # ISO 639-1 for ffmpeg metadata (e.g. "es", "fr", "de")
    instruct: str = ""
    # None means "use the shared performance profile". An explicit value is
    # still authoritative for Production overrides and existing API clients.
    num_step: Optional[int] = None
    guidance_scale: float = 2.0
    speed: float = 1.0
    # Phase 4.1 — partial regen. Parallel lists by index with `segments`.
    # When `regen_only` is set, only listed segment ids re-run TTS; others
    # reuse their on-disk seg_N.wav. `segment_ids` lets the client bind
    # each segment to a stable id across regen cycles.
    segment_ids: Optional[List[str]] = None
    regen_only: Optional[List[str]] = None
    # Fast-preview mode for interactive edits. When true, TTS runs at
    # num_step=8 (~2× faster, ~10-20% quality drop). Client is responsible
    # for re-rendering preview segs with the explicit override or shared
    # performance profile before final export.
    preview: Optional[bool] = False
    # How to handle segs whose TTS audio is longer than its slot (the
    # "ghost lang" overlap bug otherwise). Options:
    #   "time_stretch" — phase-vocoder stretch to fit, preserves pitch (default).
    #   "trim"         — hard-clip to slot length + fade out (cheap, may cut mid-word).
    #   "off"          — no fit; mix layers with += (legacy behaviour, may overlap).
    # Legacy knob. When `timing_strategy` is set, it takes precedence and this is ignored.
    slot_fit: Optional[str] = "time_stretch"

    # High-level timing strategy. Replaces the audio-compression default that
    # produced chipmunk/alien artefacts on high-density target languages
    # (Bengali, Hindi, Arabic…). Three modes:
    #   "concise"       — never compress TTS audio by default. Synthesize at
    #                     a natural rate and use available cue/gap space; if
    #                     it still overflows, fail without replacing the
    #                     current track. Opting in to auto_fit_overflow
    #                     rescues the take with pitch-preserving compression.
    #                     DEFAULT.
    #   "stretch_video" — never compress TTS audio. Re-lay the timeline so
    #                     each segment's video portion is stretched (via
    #                     ffmpeg setpts) to fit the natural-rate dub audio.
    #                     Audio plays at 1.0×; total video duration grows.
    #   "smart_fit"     — dub-length fitting v2: split the burden between a
    #                     mild pitch-preserving audio speed-up (≤1.2× alone,
    #                     ≤1.5× in hybrid) and a mild per-segment video
    #                     slow-down (≤2.0×), per services/fit_planner.py.
    #                     Residual overflow fails without discarding words
    #                     unless auto_fit_overflow is opted in.
    #   "strict_slot"   — pitch-preserving fit of the complete speech to
    #                     the original start/end; may sound faster or slower.
    timing_strategy: Optional[Literal["concise", "stretch_video", "strict_slot", "smart_fit", "narration"]] = "concise"

    # Opt-in (default off): if natural speech exceeds Concise/Smart Fit
    # limits, fit the entire take with pitch-preserving audio compression
    # instead of failing. Off keeps the blocking timing error.
    auto_fit_overflow: bool = False

    # Per-job slip budget for "concise" mode. Overflow fails once gap
    # absorption + this much extra time has been consumed.
    overflow_budget_s: Optional[float] = 0.0

    # Knob overrides for `smart_fit` (ignored by other strategies). Omitted
    # fields default server-side to fit_planner.FitParams values.
    fit_options: Optional[FitOptions] = None

    # Voice-identity control for auto-clone bindings (owner report: each dub
    # line clones from a reference cut from ITS OWN source audio — great
    # prosody match, but the voice identity drifts line to line, and
    # heuristic-diarized jobs have no pooled speaker clones to anchor it).
    #   "per_line"   — Wave 3.2 behaviour, DEFAULT: an `auto:` binding prefers
    #                  this segment's own clip, per-speaker clone as fallback.
    #   "consistent" — ONE reference per speaker for the whole dub: the pooled
    #                  per-speaker clone, or — when none exists (heuristic
    #                  diarization skips speaker-clone extraction entirely) —
    #                  a deterministic pick among that speaker's segment clips
    #                  (longest clip ≥3 s, tie-break lowest segment id),
    #                  reused for every segment. Explicit `auto-seg:` cross
    #                  bindings still honour their clip.
    #   "source_slice" — explicitly require each spoken cue's own prepared
    #                    reference; override assigned voices without changing them.
    verify_speech: bool = False
    voice_match: Optional[Literal["per_line", "consistent", "source_slice"]] = "per_line"

    @model_validator(mode="after")
    def validate_narration(self):
        if self.timing_strategy != "narration":
            if self.caption_segments is not None or self.caption_segment_ids is not None:
                raise ValueError("Separate captions require narration timing")
            return self
        import math
        if not self.caption_segments or not self.caption_segment_ids:
            raise ValueError("Narration requires the original subtitle cues and IDs")
        for rows, ids in ((self.caption_segments, self.caption_segment_ids), (self.segments, self.segment_ids)):
            if not ids or len(rows) != len(ids) or len(set(ids)) != len(ids):
                raise ValueError("Narration cues require unique matching IDs")
            if any(not math.isfinite(row.start) or not math.isfinite(row.end) or row.start < 0 or row.end <= row.start for row in rows):
                raise ValueError("Narration times must be finite positive intervals")
            if any(rows[i].start < rows[i-1].start for i in range(1, len(rows))):
                raise ValueError("Narration cues must be in chronological order")
        caption_ids = set(self.caption_segment_ids)
        if any(s.source_ids and not set(s.source_ids).issubset(caption_ids) for s in self.segments):
            raise ValueError("Narration blocks must reference existing subtitle cues")
        by_id = dict(zip(self.caption_segment_ids, self.caption_segments))
        for row in self.segments:
            if row.source_ids:
                cues = [by_id[sid] for sid in row.source_ids]
                if abs(row.start - min(c.start for c in cues)) > .001 or abs(row.end - max(c.end for c in cues)) > .001:
                    raise ValueError("Restore narration block windows from the original SRT before generating")
        if any(self.segments[i].start < self.segments[i-1].end - 1e-6 for i in range(1, len(self.segments))):
            raise ValueError("Narration block windows must not overlap")
        return self

class TranslateSegment(BaseModel):
    id: str
    text: str
    target_lang: Optional[str] = None
    # Free-form delivery direction ("urgent, whispering") — feeds the
    # cinematic reflect/adapt prompts. The frontend has sent this since
    # Phase 4.2 but pydantic silently dropped it as an undeclared extra,
    # so the per-segment direction hint never reached the LLM.
    direction: Optional[str] = None
    # Available time slot (end - start, seconds) for rate-ratio prediction
    # and the cinematic slot-fit pass. Same silent-drop fix as `direction`.
    slot_seconds: Optional[float] = None
    # Timeline position (seconds) — lets the duration planner borrow silence
    # from the gap to the NEXT segment when classifying fits/tight/impossible
    # (services/duration_planner.py). Optional: old clients that only send
    # slot_seconds still get rate_ratio badges, just no plan verdicts.
    start: Optional[float] = None
    end: Optional[float] = None
    # The voice that will speak this line, so Autofit only uses speaking rates
    # measured from that voice.
    profile_id: Optional[str] = None

class TranslateRequest(BaseModel):
    segments: List[TranslateSegment]
    target_lang: str  # ISO 639-1 code like "es", "fr"
    provider: Optional[str] = None
    source_lang: Optional[str] = None  # ISO 639-1; overrides job detection
    job_id: Optional[str] = None  # Dub job id, used to resolve detected source_lang
    quality: Optional[str] = "fast"  # fast | cinematic | autofit | agent (measured render/rewrite loop)
    glossary: Optional[List[dict]] = None  # [{"source": "...", "target": "...", "note": "..."}]
    # Optional regional dialect (BCP-47, e.g. "es-AR", "pt-BR") — #280 item 2.
    # Applied by LLM-backed paths (provider="openai" or quality="cinematic"):
    # the prompt asks for that region's vocabulary/grammar (e.g. Argentinian
    # voseo: "vos sos" instead of "tú eres"). Non-LLM providers (Argos, NLLB,
    # Google) can't honor it; the response then carries dialect_applied=false.
    dialect: Optional[str] = None
    translation_instructions: Optional[str] = Field(default=None, max_length=5000)
    # Two-stage LLM translation quality (provider="openai" only; MT engines
    # ignore both). None = default ON for the LLM engine.
    #   auto_glossary — one up-front LLM pass over the full transcript extracts
    #     a theme summary + terminology map, merged with `glossary` (user
    #     entries win) and injected into every per-segment prompt.
    #   reflect — per-segment critique→rewrite polish after the direct
    #     translation (2 extra LLM calls per segment; failures silently keep
    #     the direct translation).
    auto_glossary: Optional[bool] = None
    reflect: Optional[bool] = None
    # Opt-in LLM condensation (default OFF): for segments the duration
    # planner classifies "impossible", ask the configured LLM for a shorter
    # meaning-preserving rewrite and attach it as plan.suggested_text — a
    # per-segment suggestion the user applies manually, never auto-applied.
    # No LLM configured / LLM failure → silently no suggestion.
    condense: Optional[bool] = False


class AgentFitSegment(BaseModel):
    """One rendered translation and its measured timing evidence."""

    id: str
    text: str
    source_text: Optional[str] = None
    context_before: Optional[str] = None
    context_after: Optional[str] = None
    slot_seconds: float
    measured_seconds: float


class AgentFitRequest(BaseModel):
    """Revise only rendered lines that missed their exact timeline slot."""

    translation_instructions: Optional[str] = Field(default=None, max_length=5000)
    segments: List[AgentFitSegment]
    target_lang: str

class ProsodyMirrorSegment(BaseModel):
    """One timed source line to measure for the prosody mirror."""

    id: str = Field(min_length=1, max_length=128)
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(ge=0, allow_inf_nan=False)
    speaker_id: Optional[str] = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def _end_after_start(self):
        if self.end <= self.start:
            raise ValueError("segment end must be later than its start")
        return self



class TranscriptSegment(BaseModel):
    id: Optional[str] = Field(default=None, max_length=200)
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    text: str = Field(max_length=20000)
    # Source-language line when ``text`` is an unspoken translation, so dual
    # subtitles still stack the original under it.
    text_original: Optional[str] = Field(default=None, max_length=20000)
    # Same echo as DubSegment.cue_source_id: imported cue markup survives
    # only while the line is still that import's text (#2295).
    cue_source_id: Optional[str] = Field(default=None, max_length=200)


class TranscriptSyncRequest(BaseModel):
    """The editor's transcript, stored before any dub exists so exports of
    the original audio with subtitles use the edited lines (#3393)."""

    segments: List[TranscriptSegment] = Field(min_length=1, max_length=20000)


class DubAttachStemsRequest(BaseModel):
    """WAV filenames in a prepared job's directory."""

    vocals: str = Field(min_length=1, max_length=240)
    no_vocals: str | None = Field(default=None, min_length=1, max_length=240)


class DubForkRequest(BaseModel):
    """The id of the new job that will share a prepared job's media."""

    job_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class DubForkResponse(BaseModel):
    """The new job, the job it was forked from and the shared media's length."""

    job_id: str
    forked_from: str
    duration: float | None = None


class CleanupSegmentsRequest(BaseModel):
    """The editor's current segments; without them the stored copy is cleaned."""

    segments: List[dict] = Field(max_length=20000)

    @field_validator("segments")
    @classmethod
    def _segments_have_timing_and_text(cls, value):
        for segment in value:
            missing = [key for key in ("start", "end", "text") if key not in segment]
            if missing:
                raise ValueError("each segment needs start, end and text")
        return value


class ProsodyMirrorRequest(BaseModel):
    segments: List[ProsodyMirrorSegment] = Field(min_length=1, max_length=20000)

    @field_validator("segments")
    @classmethod
    def _unique_ids(cls, value):
        ids = [segment.id for segment in value]
        if len(set(ids)) != len(ids):
            raise ValueError("segment ids must be unique")
        return value

class ParseSubtitleTextRequest(BaseModel):
    """Raw pasted subtitle text (SRT/VTT-ish) to be parsed into timed cues.

    Used by the "paste translation from an external source" flow: the user
    pastes what ChatGPT/DeepL/a human gave them and the client needs the
    SAME lenient cue parsing the .srt import path uses — parsing it here
    keeps `services.srt_parser` the single source of truth instead of
    growing a second, subtly-different implementation in JavaScript.
    """
    text: str


class DubIngestUrlRequest(BaseModel):
    url: str
    job_id: Optional[str] = None
    source_lang: Optional[str] = None
    # When true and the URL is a caption-bearing host (YouTube, Vimeo, TED…),
    # ask yt-dlp to also download the original-language + any additional
    # sub_langs as VTT. The UI uses this to seed a transcript without running
    # Whisper, and optionally to skip the Translate step for languages that
    # YouTube auto-translates for us.
    fetch_subs: Optional[bool] = False
    sub_langs: Optional[List[str]] = None
    # Explicit, per-import Netscape cookie export. This is never populated
    # automatically: browser cookie stores contain unrelated login secrets and
    # VoiceStudio must not inspect them without a deliberate user action.
    cookie_file: Optional[str] = None

class ProjectSaveRequest(BaseModel):
    name: str
    video_path: Optional[str] = None
    audio_path: Optional[str] = None
    duration: Optional[float] = None
    state: dict  # Full JSON blob: segments, settings, tracks, etc.
