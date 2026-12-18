"""Shared model and recognition contracts for Sherpa and GGUF dictation."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class SherpaModelSpec:
    """One downloadable sherpa-onnx dictation model.

    ``files`` maps a logical role (encoder/decoder/joiner/tokens) to the EXACT
    asset filename in the HF repo. ``kind`` selects the recognizer factory:
    ``offline-transducer`` | ``offline-whisper`` | ``online-transducer`` |
    ``online-paraformer``. ``tag`` is the frontend-facing "offline"/"streaming".
    """
    id: str
    repo_id: str
    label: str
    tag: str            # "offline" | "streaming"
    kind: str           # recognizer factory selector
    size_gb: float     # on-disk download size, measured — see _MODELS header
    languages: str
    files: dict[str, str]
    recommended: bool = False
    heavy: bool = False             # 0.6B-class: more decode threads (_threads_for)
    model_type: str = ""           # offline transducer only (nemo_transducer)
    extra: dict = field(default_factory=dict)

    @property
    def streaming(self) -> bool:
        return self.tag == "streaming"


def _usable_model_file(path: str) -> bool:
    try:
        return os.path.isfile(path) and os.path.getsize(path) > 0
    except OSError:
        return False


def _live_hub_cache_dir() -> str:
    """The effective hub root, evaluated after Settings restores the env."""
    direct = os.environ.get("HF_HUB_CACHE") or os.environ.get("HUGGINGFACE_HUB_CACHE")
    if direct:
        return os.path.expanduser(direct)
    home = os.environ.get("HF_HOME") or os.path.expanduser("~/.cache/huggingface")
    return os.path.join(os.path.expanduser(home), "hub")


def _installed_snapshot(spec: SherpaModelSpec) -> str | None:
    """Complete snapshot for the recorded revision in the live cache."""
    from services.hf_revisions import installed_revision

    cache_dir = _live_hub_cache_dir()
    revision = installed_revision(spec.repo_id, cache_dir)
    snapshot = os.path.join(
        cache_dir,
        "models--" + spec.repo_id.replace("/", "--"),
        "snapshots",
        revision,
    )
    if all(
        _usable_model_file(os.path.join(snapshot, filename))
        for filename in spec.files.values()
    ):
        return snapshot
    return None


def _sherpa_result(text: str, samples, sr) -> dict:
    """Normalise a sherpa decode to VoiceStudio's ``{chunks, segments, language,
    text}`` contract. sherpa gives plain text (no VAD split), so emit a single
    segment spanning the buffer — same shape Moonshine uses."""
    text = (text or "").strip()
    try:
        duration = round(len(samples) / float(sr), 3)
    except Exception:
        duration = None
    segments = []
    if text:
        segments.append({"text": text, "start": 0.0, "end": duration, "words": []})
    chunks = [{"text": s["text"], "timestamp": (s["start"], s["end"])} for s in segments]
    return {"chunks": chunks, "segments": segments, "language": "auto", "text": text,
            "timestamps_available": False}
