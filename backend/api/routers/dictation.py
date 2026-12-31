"""
Local speech model selection, installation status and dictation preferences.

Exposes the available local dictation models and the dictation prefs the
frontend dictation UI binds to.

    GET  /dictation/models   → available models + install state (frontend model list)
    GET  /dictation/prefs    → { enabled, mode, model_id, prompt }
    POST /dictation/prefs    → persist any subset of those prefs

Install state reuses the same HF-cache check the model store uses, so a model
shown "installed" here is the same snapshot the backend will load.

Prefs are stored in the shared ``prefs.json`` store under the ``dictation.*``
namespace (``dictation.enabled``, ``dictation.mode``, ``dictation.model_id``),
mirroring how the ASR/TTS engine picks persist.

``dictation.prompt`` is an optional vocabulary hint (names, jargon, preferred
spellings). Whisper-style engines receive it on the live dictation socket and
on ``/transcribe`` calls that opt in; engines that cannot take a prompt never
see it, and the silent-model rescue decodes without it. It is read for every
transcription, so changing it never reloads the capture engine.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from typing import Literal, Optional

from api.dependencies import has_direct_desktop_authority, require_local
from api.public_engine_metadata import public_unavailability
from core import prefs
from services import speech_gguf
from services import sherpa_dictation as sd
from services.asr_vocabulary import PREF_KEY as VOCABULARY_KEY, Vocabulary, local_prompt, parse_vocabulary

router = APIRouter()
logger = logging.getLogger("omnivoice.dictation")

# Pref keys (the binding contract — the frontend writes exactly these).
PREF_ENABLED = "dictation.enabled"
PREF_MODE = "dictation.mode"
PREF_MODEL_ID = "dictation.model_id"
PREF_PROMPT = "dictation.prompt"

_DEFAULT_ENABLED = True
_DEFAULT_MODE = "toggle"
_VALID_MODES = ("toggle", "hold")
# Bound on the stored hint text (characters; not a token budget).
MAX_PROMPT_CHARS = 1000


def dictation_prompt() -> str:
    value = prefs.get(PREF_PROMPT, "")
    if not isinstance(value, str):
        return ""
    return value.strip()[:MAX_PROMPT_CHARS]


def dictation_transcribe_kwargs(backend, *, vocabulary: Vocabulary | None = None) -> dict:
    from services.asr_backend import transcribe_request_kwargs

    saved_hint = local_prompt(backend, vocabulary) if vocabulary else ""
    hint = ", ".join(filter(None, (dictation_prompt(), saved_hint)))
    return transcribe_request_kwargs(backend, {"initial_prompt": hint[:MAX_PROMPT_CHARS] or None})


def _read_prefs(*, include_vocabulary: bool = False) -> dict:
    mid = prefs.get(PREF_MODEL_ID)
    if not sd.is_sherpa_model(mid):
        mid = sd.picker_default()
    mode = prefs.get(PREF_MODE, _DEFAULT_MODE)
    if mode not in _VALID_MODES:
        mode = _DEFAULT_MODE
    result = {
        "enabled": bool(prefs.get(PREF_ENABLED, _DEFAULT_ENABLED)),
        "mode": mode,
        "model_id": mid,
        "prompt": dictation_prompt(),
    }
    if include_vocabulary:
        raw = prefs.get(VOCABULARY_KEY, "")
        result["asr_vocabulary"] = raw if isinstance(raw, str) else ""
    return result


@router.get("/dictation/models", dependencies=[Depends(require_local)])
def list_dictation_models():
    """Available dictation models + install state.

    Each entry: id, repo_id, label, tag ("offline"|"streaming"), recommended,
    size_gb, languages, kind, and install state (installed/installing). The
    ``installed`` flag is computed from the same HF cache the model store reads,
    so it matches the model-store row state.
    """
    available, reason = sd.sherpa_available()
    out = []
    # Language choices can share one pack. Probe each pack once per request.
    installed = {}
    for spec in sd.picker_specs():
        if spec.repo_id not in installed:
            installed[spec.repo_id] = sd.is_installed(spec)
        out.append({
            "id": spec.id,
            "repo_id": spec.repo_id,
            "label": spec.label,
            "tag": spec.tag,
            "recommended": spec.recommended,
            "size_gb": spec.size_gb,
            "languages": spec.languages,
            "kind": spec.kind,
            "installed": installed[spec.repo_id],
        })
    return {
        "models": out,
        "can_import": speech_gguf.executable().is_file(),
        "engine_available": available,
        "engine_reason": None if available else public_unavailability(reason),
        "default_model_id": sd.picker_default(),
    }


@router.get("/dictation/readiness", dependencies=[Depends(require_local)])
def dictation_readiness(
    model_id: str | None = None,
    purpose: Literal["dictation", "transcribe", "narration"] = "dictation",
) -> dict:
    """Check a selected ASR path without loading or downloading weights."""
    from services.asr_backend import asr_model_missing_error

    missing = asr_model_missing_error(
        purpose="transcribe" if purpose == "narration" else purpose,
        **({"require_installed": True} if purpose == "narration" else {}),
        sherpa_model_id=(model_id or _read_prefs()["model_id"])
        if purpose == "dictation"
        else None,
    )
    return {"ready": missing is None, "missing": missing}


@router.get("/dictation/prefs", dependencies=[Depends(require_local)])
def get_dictation_prefs(request: Request):
    return _read_prefs(include_vocabulary=has_direct_desktop_authority(request))


class DictationPrefsUpdate(BaseModel):
    enabled: Optional[bool] = None
    mode: Optional[str] = None
    model_id: Optional[str] = None
    prompt: Optional[str] = None
    asr_vocabulary: Optional[str] = None


@router.post("/dictation/prefs", dependencies=[Depends(require_local)])
def set_dictation_prefs(req: DictationPrefsUpdate, request: Request = None):
    """Persist any subset of the dictation prefs. Validates the values so a
    bad one can't wedge the capture engine."""
    canonical = None
    local = has_direct_desktop_authority(request)
    if req.asr_vocabulary is not None:
        if not local:
            raise HTTPException(status_code=403, detail="desktop origin required")
        try:
            parse_vocabulary(req.asr_vocabulary)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if req.mode is not None:
        if req.mode not in _VALID_MODES:
            raise HTTPException(
                status_code=400,
                detail=f"mode must be one of {_VALID_MODES}",
            )
    prompt = None
    if req.prompt is not None:
        prompt = req.prompt.strip()
        if len(prompt) > MAX_PROMPT_CHARS:
            raise HTTPException(
                status_code=400,
                detail=f"prompt must be at most {MAX_PROMPT_CHARS} characters",
            )
    if req.model_id is not None:
        spec = sd.get_spec(req.model_id)
        if spec is None:
            raise HTTPException(
                status_code=400,
                detail=f"unknown dictation model_id {req.model_id!r}",
            )
        # Normalise to the canonical dictation id (accept repo_id too).
        canonical = spec.id
        if canonical.startswith("custom-") and not local:
            raise HTTPException(status_code=403, detail="desktop origin required")

    # Reset before persisting: if the capture service is unavailable, the
    # request fails without claiming that settings which are not active were
    # saved. A reset is safe even when a later preference write fails; the old
    # persisted selection is simply loaded again on next capture.
    # The prompt is read per transcription, so only the other prefs need a reset.
    if (req.enabled, req.mode, req.model_id) != (None, None, None):
        try:
            from services import asr_backend

            asr_backend._capture_backend = None
            asr_backend._capture_backend_key = None
        except Exception as exc:
            logger.warning("Dictation capture backend could not be reset")
            raise HTTPException(
                status_code=503,
                detail="Dictation settings could not be applied. Retry after the capture service is ready.",
            ) from exc

    if req.mode is not None:
        prefs.set_(PREF_MODE, req.mode)
    if canonical is not None:
        prefs.set_(PREF_MODEL_ID, canonical)
        # Explicitly choosing a model clears any auto-demotion: the user is in
        # charge, and a sherpa upgrade may well have fixed the decoder that
        # produced no text last time. Without this, a demoted model could never
        # be re-selected from the UI.
        sd.clear_demotion(canonical)
    if req.enabled is not None:
        prefs.set_(PREF_ENABLED, bool(req.enabled))
    if prompt is not None:
        prefs.set_(PREF_PROMPT, prompt)
    if req.asr_vocabulary is not None:
        prefs.set_(VOCABULARY_KEY, req.asr_vocabulary.strip())
    return _read_prefs(include_vocabulary=local)


@router.post("/dictation/import", dependencies=[Depends(require_local)])
async def import_dictation_model(request: Request):
    """Store a compatible local model without accepting arbitrary host paths."""
    import asyncio
    import hashlib
    import tempfile
    from pathlib import Path

    if not has_direct_desktop_authority(request):
        raise HTTPException(403, "desktop origin required")
    if not speech_gguf.executable().is_file():
        raise HTTPException(503, "Speech worker unavailable")
    directory = speech_gguf.folder()
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".part.gguf", delete=False) as out:
        path = Path(out.name)
    try:
        with path.open("wb") as target:
            async for chunk in request.stream():
                if target.tell() + len(chunk) > speech_gguf.MAX_BYTES:
                    raise HTTPException(413, "Model file too large")
                digest.update(chunk)
                await asyncio.to_thread(target.write, chunk)
        if not await asyncio.to_thread(speech_gguf.validate_file, path):
            raise HTTPException(422, "Unsupported or damaged GGUF speech model")
        mid = "custom-" + digest.hexdigest()
        path.replace(directory / (mid + ".gguf"))
        return {"id": mid}
    finally:
        path.unlink(missing_ok=True)
