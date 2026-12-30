"""Unit tests for dub_translate — no network, pure helpers + monkeypatched translator."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


def test_translate_codes_cover_popular_iso():
    from api.routers.dub_translate import TRANSLATE_CODES
    popular = ['en', 'es', 'fr', 'de', 'it', 'pt', 'ru', 'zh', 'ja', 'ko', 'ar', 'hi']
    for code in popular:
        assert code in TRANSLATE_CODES, f"{code} missing from TRANSLATE_CODES"


_ARGOS_CASES = {
    "plain codes": [("en", "en"), ("zh", "zh"), ("ja", "ja")],
    "region or script tags": [("pt-BR", "pt"), ("zh-CN", "zh"), ("cmn-Hans", "zh"), ("EN-gb", "en")],
    "ui names": [("Chinese", "zh"), ("chinese (simplified)", "zh"), ("MANDARIN", "zh")],
    "iso 639-3": [("zho", "zh"), ("cmn", "zh")],
    "retired codes": [("in", "id"), ("iw", "he"), ("fil", "tl")],
    "padding": [(" de ", "de"), ("\tfr\n", "fr"), ("\n es-MX \t", "es")],
}


@pytest.mark.parametrize(
    "raw,want",
    [pair for group in _ARGOS_CASES.values() for pair in group],
)
def test_argos_lang_code_maps_to_base_code(raw, want):
    from services.translation_engines import argos_lang_code

    assert argos_lang_code(raw) == want


@pytest.mark.parametrize("raw", ["", " \t\n", "Chinese (", "q", "12", "en us", "english!"])
def test_argos_lang_code_rejects_what_is_not_a_language(raw):
    from services.translation_engines import argos_lang_code

    with pytest.raises(ValueError) as caught:
        argos_lang_code(raw)
    assert str(caught.value) == "Choose a valid source and target language"


def test_flores_codes_cover_core_languages():
    from api.routers.dub_translate import FLORES_CODES
    for code in ('en', 'de', 'es', 'fr', 'hi', 'ja'):
        assert code in FLORES_CODES


@pytest.mark.parametrize('code,expected', [
    ('zh-TW', 'zho_Hant'), ('cmn-Hant', 'zho_Hant'), ('bn', 'ben_Beng'),
    ('tam', 'tam_Taml'), ('zho_Hant', 'zho_Hant'), ('xx', None), ('kas', None),
])
def test_nllb_language_resolution(code, expected):
    from api.routers.dub_translate import _nllb_language
    assert _nllb_language(code) == expected


def test_nllb_batching_scales_with_large_cuda_memory(monkeypatch):
    from api.routers import dub_translate
    import torch

    monkeypatch.delenv("OMNIVOICE_NLLB_BATCH_SIZE", raising=False)
    monkeypatch.setattr(dub_translate, "_nllb_device", "cuda")
    monkeypatch.setattr(torch.cuda, "mem_get_info", lambda: (20 * 1024**3, 24 * 1024**3))

    assert dub_translate._nllb_batch_size() == 24
    assert dub_translate._nllb_hypothesis_budget() == 64


def test_nllb_stays_warm_only_with_safe_cuda_headroom(monkeypatch):
    from api.routers import dub_translate
    import torch

    monkeypatch.delenv("OMNIVOICE_UNLOAD_NLLB", raising=False)
    monkeypatch.setattr(dub_translate, "_nllb_device", "cuda")
    monkeypatch.setattr(torch.cuda, "mem_get_info", lambda: (18 * 1024**3, 24 * 1024**3))
    assert dub_translate._should_unload_nllb() is False

    monkeypatch.setattr(torch.cuda, "mem_get_info", lambda: (6 * 1024**3, 24 * 1024**3))
    assert dub_translate._should_unload_nllb() is True

    monkeypatch.setenv("OMNIVOICE_UNLOAD_NLLB", "1")
    assert dub_translate._should_unload_nllb() is True


@pytest.mark.asyncio
async def test_nllb_rejects_unsupported_segment_before_loading(monkeypatch):
    from api.routers.dub_translate import dub_translate
    from schemas.requests import TranslateRequest
    from services import translation_engines
    monkeypatch.setattr(translation_engines, 'is_installed', lambda _: True)
    monkeypatch.setattr(translation_engines, 'is_ready', lambda _: True)
    request = TranslateRequest(provider='nllb', source_lang='en', target_lang='de',
        segments=[{'id': '1', 'text': 'Hello', 'target_lang': 'unsupported'}])
    response = await dub_translate(request)
    assert response.status_code == 400
    assert b'unsupported_translation_language' in response.body


@pytest.mark.asyncio
async def test_nllb_batches_segments_by_target_language(monkeypatch):
    """NLLB pays one forward pass per batch while preserving row order/targets."""
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest
    from services import translation_engines

    class FakeTokenizer:
        src_lang = None

        def __call__(self, texts, **kwargs):
            assert kwargs["padding"] is True
            return {"input_ids": list(texts)}

        def convert_tokens_to_ids(self, target):
            return target

        def batch_decode(self, tokens, **kwargs):
            return list(tokens)

    class FakeModel:
        def __init__(self):
            self.calls = []

        def generate(self, *, input_ids, forced_bos_token_id, **kwargs):
            self.calls.append((list(input_ids), forced_bos_token_id))
            special = {"one": "That's an error.", "five": ""}
            return [special.get(text, f"{forced_bos_token_id}:{text}") for text in input_ids]

    model = FakeModel()
    monkeypatch.setattr(dub_translate, "_nllb_tokenizer", FakeTokenizer())
    monkeypatch.setattr(dub_translate, "_nllb_model", model)
    monkeypatch.setattr(dub_translate, "_nllb_device", "cpu")
    monkeypatch.setattr(translation_engines, "is_installed", lambda _: True)
    monkeypatch.setattr(translation_engines, "is_ready", lambda _: True)
    monkeypatch.setenv("OMNIVOICE_NLLB_BATCH_SIZE", "2")
    monkeypatch.setenv("OMNIVOICE_UNLOAD_NLLB", "0")

    request = TranslateRequest(
        provider="nllb",
        source_lang="en",
        target_lang="de",
        quality="fast",
        segments=[
            {"id": "1", "text": "one"},
            {"id": "2", "text": "two"},
            {"id": "3", "text": "tres", "target_lang": "es"},
            {"id": "4", "text": "four"},
            {"id": "5", "text": "five"},
        ],
    )

    response = await dub_translate.dub_translate(request)

    assert len(model.calls) == 3  # two German batches + one Spanish batch
    assert [row["id"] for row in response["translated"]] == ["1", "2", "3", "4", "5"]
    assert response["translated"][0] == {"id": "1", "text": "That's an error."}
    assert response["translated"][2]["text"].startswith("spa_Latn:")
    assert response["translated"][4] == {"id": "5", "text": "five", "error": "empty translation", "error_cause": "empty"}


@pytest.mark.asyncio
async def test_nllb_mps_fallback_releases_the_old_allocator(monkeypatch):
    from unittest.mock import Mock

    import torch
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest
    from services import model_manager, translation_engines

    class Tensor:
        def __init__(self, values):
            self.values = values

        def to(self, device):
            return self

    class Tokenizer:
        def __call__(self, texts, **kwargs):
            return {"input_ids": Tensor(texts)}

        def convert_tokens_to_ids(self, target):
            return target

        def batch_decode(self, tokens, **kwargs):
            return tokens

    class Model:
        def __init__(self):
            self.device = "mps"

        def to(self, device):
            self.device = device
            return self

        def generate(self, *, input_ids, **kwargs):
            if self.device == "mps":
                raise RuntimeError("MPS allocation failed")
            return [f"translated:{text}" for text in input_ids.values]

    flushed = Mock()
    monkeypatch.setattr(model_manager, "release_device_cache", flushed)
    monkeypatch.setattr(dub_translate, "_nllb_tokenizer", Tokenizer())
    monkeypatch.setattr(dub_translate, "_nllb_model", Model())
    monkeypatch.setattr(dub_translate, "_nllb_device", "mps")
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: True)
    monkeypatch.setattr(translation_engines, "is_installed", lambda _: True)
    monkeypatch.setattr(translation_engines, "is_ready", lambda _: True)
    monkeypatch.setenv("OMNIVOICE_UNLOAD_NLLB", "0")

    response = await dub_translate.dub_translate(
        TranslateRequest(
            provider="nllb", source_lang="en", target_lang="de",
            segments=[{"id": "1", "text": "hello"}],
        )
    )
    assert response["translated"][0]["text"] == "translated:hello"
    assert dub_translate._nllb_device == "cpu"
    flushed.assert_called_once_with(device="mps")

def test_resolve_source_lang_priority(monkeypatch):
    from api.routers import dub_translate

    class Req:
        def __init__(self, src=None, jid=None):
            self.source_lang = src
            self.job_id = jid

    # Explicit source_lang wins
    assert dub_translate._resolve_source_lang(Req(src='fr')) == 'fr'

    # Fall through to job-detected source_lang
    monkeypatch.setattr(
        dub_translate, '_get_job',
        lambda jid: {'source_lang': 'de'} if jid == 'j1' else None,
    )
    assert dub_translate._resolve_source_lang(Req(jid='j1')) == 'de'

    # No job, no explicit → default en
    assert dub_translate._resolve_source_lang(Req()) == 'en'
    assert dub_translate._resolve_source_lang(Req(jid='missing')) == 'en'


def test_source_language_request_and_job_precedence(monkeypatch):
    from api.routers import dub_translate

    job = {
        'source_lang_override': 'pt',
        'source_lang': 'de',
        'source_lang_detection_missing': True,
    }
    monkeypatch.setattr(dub_translate, '_get_job', lambda _: job)

    request = SimpleNamespace(source_lang=None, job_id='dub-1', segments=[])
    assert dub_translate._resolve_source_lang(request) == 'pt'
    request.source_lang = 'fr'
    assert dub_translate._resolve_source_lang(request) == 'fr'

    request.source_lang = None
    job['source_lang_override'] = None
    job['source_lang'] = None
    assert dub_translate._resolve_source_lang(request) is None


@pytest.mark.parametrize(
    'text, expected',
    [
        ('\u304b\u306a\u4ea4\u3058\u308a', 'ja'),
        ('\ud55c\uae00 \ubb38\uc7a5', 'ko'),
        ('\u4e2d\u6587\u53e5\u5b50', 'zh'),
        ('Пример текста', 'ru'),
        ('نص عربي', 'ar'),
        ('ordinary Latin words', 'en'),
    ],
)
def test_source_language_script_fallback(text, expected):
    from api.routers import dub_translate

    request = SimpleNamespace(segments=[SimpleNamespace(text=text)])
    assert dub_translate._resolve_source_lang(request) == expected


def test_source_language_guess_checks_only_first_eight_segments():
    from api.routers import dub_translate

    request = SimpleNamespace(
        segments=[SimpleNamespace(text='plain') for _ in range(8)]
        + [SimpleNamespace(text='Кириллица')]
    )
    assert dub_translate._resolve_source_lang(request) == 'en'
    request.segments = []
    assert dub_translate._resolve_source_lang(request) == 'en'


class _FakeSeg:
    def __init__(self, sid, text, target_lang=None):
        self.id = sid
        self.text = text
        self.target_lang = target_lang


class _FakeReq:
    def __init__(self, segments, target_lang, provider='google', source_lang=None):
        self.segments = segments
        self.target_lang = target_lang
        self.provider = provider
        self.source_lang = source_lang
        self.job_id = None


@pytest.mark.asyncio
async def test_google_path_passes_correct_target_code(monkeypatch):
    """GoogleTranslator constructed with the expected src/tgt codes for German."""
    from api.routers import dub_translate

    calls = []

    class FakeTranslator:
        def __init__(self, source=None, target=None, **kwargs):
            calls.append({'source': source, 'target': target})
        def translate(self, text):
            return f"[{calls[-1]['target']}]{text}"

    class FakeModule:
        GoogleTranslator = FakeTranslator
        DeepL = FakeTranslator
        MyMemoryTranslator = FakeTranslator
        MicrosoftTranslator = FakeTranslator

    monkeypatch.setitem(__import__('sys').modules, 'deep_translator', FakeModule)

    req = _FakeReq(
        segments=[_FakeSeg('s1', 'Hello'), _FakeSeg('s2', 'World')],
        target_lang='de',
        provider='google',
        source_lang='en',
    )
    resp = await dub_translate.dub_translate(req)
    assert resp['target_lang'] == 'de'
    assert resp['source_lang'] == 'en'
    texts = {t['id']: t['text'] for t in resp['translated']}
    assert texts['s1'] == '[de]Hello'
    assert texts['s2'] == '[de]World'
    # Each segment built a translator with de as target
    assert all(c['target'] == 'de' for c in calls)
    # Source came through as "en"
    assert any(c['source'] == 'en' for c in calls)


@pytest.mark.asyncio
async def test_google_path_uses_seg_target_lang_override(monkeypatch):
    from api.routers import dub_translate

    class FakeTranslator:
        def __init__(self, source=None, target=None, **kwargs):
            self.target = target
        def translate(self, text):
            return f"[{self.target}]{text}"

    class FakeModule:
        GoogleTranslator = FakeTranslator

    monkeypatch.setitem(__import__('sys').modules, 'deep_translator', FakeModule)

    req = _FakeReq(
        segments=[
            _FakeSeg('s1', 'Hi', target_lang='bn'),  # per-segment override
            _FakeSeg('s2', 'Ok'),
        ],
        target_lang='de',
        provider='google',
        source_lang='en',
    )
    resp = await dub_translate.dub_translate(req)
    texts = {t['id']: t['text'] for t in resp['translated']}
    assert texts['s1'] == '[bn]Hi'
    assert texts['s2'] == '[de]Ok'


@pytest.mark.asyncio
async def test_google_retries_then_falls_back_to_auto(monkeypatch):
    """Transient failure → retry → still fails → fall back to auto source."""
    from api.routers import dub_translate

    attempts = []

    class FakeTranslator:
        def __init__(self, source=None, target=None, **kwargs):
            self.source = source
            self.target = target
        def translate(self, text):
            attempts.append(self.source)
            if self.source != 'auto':
                raise RuntimeError('transient google error')
            return f"[auto:{self.target}]{text}"

    class FakeModule:
        GoogleTranslator = FakeTranslator

    monkeypatch.setitem(__import__('sys').modules, 'deep_translator', FakeModule)

    req = _FakeReq(
        segments=[_FakeSeg('s1', 'Hello')],
        target_lang='de', provider='google', source_lang='en',
    )
    resp = await dub_translate.dub_translate(req)
    assert resp['translated'][0]['text'] == '[auto:de]Hello'
    assert 'error' not in resp['translated'][0]
    # explicit src tried at least once before auto
    assert attempts[0] == 'en'
    assert attempts[-1] == 'auto'


@pytest.mark.asyncio
async def test_google_reports_error_when_all_attempts_fail(monkeypatch):
    from api.routers import dub_translate

    class FakeTranslator:
        def __init__(self, **kwargs): pass
        def translate(self, text): raise RuntimeError('total failure')

    class FakeModule:
        GoogleTranslator = FakeTranslator

    monkeypatch.setitem(__import__('sys').modules, 'deep_translator', FakeModule)

    req = _FakeReq(
        segments=[_FakeSeg('s1', 'Hello')],
        target_lang='de', provider='google', source_lang='en',
    )
    resp = await dub_translate.dub_translate(req)
    seg = resp['translated'][0]
    assert seg['text'] == 'Hello', 'original text preserved on failure'
    assert 'error' in seg
    assert 'total failure' in seg['error']


@pytest.mark.asyncio
async def test_empty_text_skipped(monkeypatch):
    from api.routers import dub_translate

    class FakeTranslator:
        def __init__(self, **kwargs): pass
        def translate(self, text): return '[xx]' + text

    class FakeModule:
        GoogleTranslator = FakeTranslator

    monkeypatch.setitem(__import__('sys').modules, 'deep_translator', FakeModule)

    req = _FakeReq(
        segments=[_FakeSeg('s1', '  '), _FakeSeg('s2', 'hi')],
        target_lang='de', provider='google', source_lang='en',
    )
    resp = await dub_translate.dub_translate(req)
    texts = {t['id']: t['text'] for t in resp['translated']}
    assert texts['s1'].strip() == ''  # untouched
    assert texts['s2'] == '[xx]hi'


@pytest.mark.asyncio
async def test_empty_translation_preserves_original(monkeypatch):
    from api.routers import dub_translate

    class FakeTranslator:
        def __init__(self, **kwargs): pass
        def translate(self, text): return ''  # always empty

    class FakeModule:
        GoogleTranslator = FakeTranslator

    monkeypatch.setitem(__import__('sys').modules, 'deep_translator', FakeModule)

    req = _FakeReq(
        segments=[_FakeSeg('s1', 'hi')],
        target_lang='de', provider='google', source_lang='en',
    )
    resp = await dub_translate.dub_translate(req)
    seg = resp['translated'][0]
    assert seg['text'] == 'hi'
    assert 'error' in seg


@pytest.mark.asyncio
async def test_a_failed_google_request_never_logs_the_sentence(monkeypatch, caplog):
    """Its error holds the whole web address, and the sentence is part of that."""
    from api.routers import dub_translate

    class ProxyError(OSError):
        pass

    class FakeTranslator:
        def __init__(self, **kwargs):
            pass

        def translate(self, text):
            raise ProxyError(
                "HTTPSConnectionPool(host='translate.google.com', port=443): Max retries "
                "exceeded with url: /m?tl=de&q=My+secret+line")

    class FakeModule:
        GoogleTranslator = FakeTranslator

    monkeypatch.setitem(__import__('sys').modules, 'deep_translator', FakeModule)
    monkeypatch.setattr(dub_translate.time, 'sleep', lambda _s: None)
    req = _FakeReq(
        segments=[_FakeSeg('s1', 'My secret line')],
        target_lang='de', provider='google', source_lang='en',
    )
    with caplog.at_level('DEBUG'):
        resp = await dub_translate.dub_translate(req)
    assert resp['translated'][0]['error_cause'] == 'network'
    assert 'ProxyError (network)' in caplog.text
    assert 'secret' not in caplog.text


@pytest.mark.parametrize("status, cause", [
    (401, "auth"), (403, "auth"), (429, "rate_limit"), (456, "quota"), (503, "error"),
])
def test_a_paid_provider_refusal_names_its_cause(status, cause):
    from core.public_errors import translation_cause_detail, translation_failure_cause
    from services.translation_apis import TranslationProviderError

    error = TranslationProviderError("deepl", status, "My secret line")
    assert translation_failure_cause(error) == cause
    assert "secret" not in translation_cause_detail(cause)


@pytest.mark.asyncio
async def test_the_cause_survives_the_polished_qualities():
    import asyncio

    from api.routers import dub_translate

    row = {"id": "s1", "text": "hi", "error": "APIConnectionError: x", "error_cause": "network"}
    req = _FakeReq(segments=[_FakeSeg("s1", "hi")], target_lang="de", provider="openai", source_lang="en")
    req.quality = "cinematic"
    result = await dub_translate._maybe_cinematic(
        [row], req, "en", asyncio.get_running_loop(), already_llm=True)
    assert result["translated"][0]["error_cause"] == "network"


@pytest.mark.asyncio
async def test_google_rejects_http_200_error_page(monkeypatch):
    """Provider error HTML must never replace the user's transcript."""
    from api.routers import dub_translate

    attempts = 0

    class FakeTranslator:
        def __init__(self, **kwargs):
            pass

        def translate(self, text):
            nonlocal attempts
            attempts += 1
            return (
                "Error 500 (Server Error)!! That's an error. "
                "There was an error. Please try again later."
            )

    class FakeModule:
        GoogleTranslator = FakeTranslator

    monkeypatch.setitem(__import__('sys').modules, 'deep_translator', FakeModule)

    req = _FakeReq(
        segments=[_FakeSeg('s1', 'Keep this transcript')],
        target_lang='de', provider='google', source_lang='en',
    )
    resp = await dub_translate.dub_translate(req)
    seg = resp['translated'][0]
    assert attempts == 3
    assert seg['text'] == 'Keep this transcript'
    assert seg['error'] == 'translation provider returned invalid output'


# ── P0: Cinematic/Autofit must run on the non-deep_translator engines ────────
# Before this fix the argos/nllb/openai branches returned BEFORE
# _maybe_cinematic, so picking Cinematic/Autofit on the DEFAULT Argos engine
# silently produced plain Fast output (no quality_used/refine/rate badges).


def _install_fake_argos(monkeypatch):
    """Register a fake `argostranslate` package that translates en→es to
    `[es]<text>` with a pre-installed package, so the argos branch runs offline."""
    import sys
    import types

    class _Pkg:
        from_code = "en"
        to_code = "es"

    pkg = types.ModuleType("argostranslate.package")
    pkg.get_installed_packages = lambda: [_Pkg()]
    pkg.update_package_index = lambda: None
    pkg.get_available_packages = lambda: []
    pkg.install_from_path = lambda p: None
    tr = types.ModuleType("argostranslate.translate")
    tr.translate = lambda text, frm, to: f"[{to}]{text}"
    root = types.ModuleType("argostranslate")
    root.package = pkg
    root.translate = tr
    monkeypatch.setitem(sys.modules, "argostranslate", root)
    monkeypatch.setitem(sys.modules, "argostranslate.package", pkg)
    monkeypatch.setitem(sys.modules, "argostranslate.translate", tr)


@pytest.mark.asyncio
async def test_argos_cinematic_refines_with_llm(monkeypatch):
    """DEFAULT engine + Cinematic + a usable LLM → refine actually runs and the
    response carries quality_used=='cinematic' plus the literal/critique fields."""
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest, TranslateSegment
    _install_fake_argos(monkeypatch)

    async def fake_refine_many(pairs, **kw):
        return [
            {"id": sid, "text": f"CINE:{lit}", "literal": lit, "critique": "crit"}
            for sid, _src, lit in pairs
        ]

    monkeypatch.setattr(dub_translate, "cinematic_available", lambda: True)
    monkeypatch.setattr(dub_translate, "cinematic_refine_many", fake_refine_many)

    req = TranslateRequest(
        segments=[TranslateSegment(id="s1", text="Hello")],
        target_lang="es", provider="argos", source_lang="en", quality="cinematic",
    )
    resp = await dub_translate.dub_translate(req)
    assert resp["quality_used"] == "cinematic"
    row = resp["translated"][0]
    assert row["literal"] == "[es]Hello"      # the argos literal is preserved
    assert row["text"] == "CINE:[es]Hello"    # and it was actually refined
    assert row["critique"] == "crit"


@pytest.mark.asyncio
async def test_argos_cinematic_skipped_without_llm(monkeypatch):
    """DEFAULT engine + Cinematic + NO LLM → degrades to Fast with an explicit
    cinematic_skipped flag (not a silent success)."""
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest, TranslateSegment
    _install_fake_argos(monkeypatch)
    monkeypatch.setattr(dub_translate, "cinematic_available", lambda: False)

    req = TranslateRequest(
        segments=[TranslateSegment(id="s1", text="Hello")],
        target_lang="es", provider="argos", source_lang="en", quality="cinematic",
    )
    resp = await dub_translate.dub_translate(req)
    assert resp["cinematic_skipped"] == "no-llm-configured"
    assert resp["quality_used"] == "fast"
    assert resp["translated"][0]["text"] == "[es]Hello"  # literal kept


@pytest.mark.asyncio
async def test_argos_fast_stamps_rate_ratio(monkeypatch):
    """Fast on the DEFAULT engine still reaches the rate-ratio stamping so the
    UI's seg-rate-badge has data (it used to return before _maybe_cinematic)."""
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest, TranslateSegment
    _install_fake_argos(monkeypatch)

    req = TranslateRequest(
        segments=[TranslateSegment(id="s1", text="Hello", slot_seconds=2.0)],
        target_lang="es", provider="argos", source_lang="en", quality="fast",
    )
    resp = await dub_translate.dub_translate(req)
    assert resp["quality_used"] == "fast"
    assert "rate_ratio" in resp["translated"][0]


def _install_fake_openai(monkeypatch, *, content="hola mundo", raises=None):
    """Register a fake `openai.OpenAI` whose chat.completions.create returns
    `content` (or raises `raises`). Accepts the max_retries kwarg the code adds.

    Also sets TRANSLATE_API_KEY so provider="openai" requests deterministically
    take the legacy env-fallback branch — since the provider-wiring fix, a fully
    unconfigured LLM engine 400s up front instead of reaching a client (the
    skills-resolved path has its own tests below). Returns the recorded
    chat.completions.create kwargs for call-shape assertions."""
    import sys
    import types

    calls = []

    class _Completions:
        def create(self, **kw):
            calls.append(kw)
            if raises is not None:
                raise raises
            msg = type("M", (), {"content": content})
            choice = type("C", (), {"message": msg})
            return type("R", (), {"choices": [choice]})

    class _Chat:
        completions = _Completions()

    class _FakeClient:
        def __init__(self, **kw):
            pass
        chat = _Chat()

    mod = types.ModuleType("openai")
    mod.OpenAI = _FakeClient
    monkeypatch.setitem(sys.modules, "openai", mod)
    monkeypatch.setenv("TRANSLATE_API_KEY", "sk-test-env")
    return calls


# ── P1: the Autofit fit pass must be bounded by the cinematic wall-clock ─────


@pytest.mark.asyncio
async def test_agent_fit_forwards_exact_render_measurements(monkeypatch):
    from api.routers import dub_translate
    from schemas.requests import AgentFitRequest, AgentFitSegment
    from services import llm_skills, speech_rate
    from types import SimpleNamespace

    seen = []

    async def _fit_many(items, **_kwargs):
        seen.extend(items)
        return {
            "s1": {
                "text": "Shorter line.",
                "changed": True,
                "measured_seconds": 3.2,
                "target_seconds": 2.0,
                "measured_ratio": 1.6,
            }
        }

    monkeypatch.setattr(speech_rate, "adjust_for_measured_slot_many", _fit_many)
    monkeypatch.setattr(
        llm_skills,
        "resolve_skill",
        lambda _skill_id: SimpleNamespace(ready=True, reason=None),
    )
    result = await dub_translate.dub_agent_fit(
        AgentFitRequest(
            target_lang="en",
            segments=[
                AgentFitSegment(
                    id="s1",
                    text="A line that rendered too long.",
                    source_text="A line that rendered too long.",
                    slot_seconds=2.0,
                    measured_seconds=3.2,
                )
            ],
        )
    )

    assert seen[0][2:4] == (2.0, 3.2)
    assert result["segments"][0]["text"] == "Shorter line."
    assert result["segments"][0]["changed"] is True


@pytest.mark.asyncio
async def test_agent_fit_rejects_an_unavailable_slot_fitting_skill(monkeypatch):
    from api.routers import dub_translate
    from fastapi import HTTPException
    from schemas.requests import AgentFitRequest, AgentFitSegment
    from services import llm_skills, speech_rate
    from types import SimpleNamespace

    fit = AsyncMock()
    monkeypatch.setattr(speech_rate, "adjust_for_measured_slot_many", fit)
    monkeypatch.setattr(
        llm_skills,
        "resolve_skill",
        lambda _skill_id: SimpleNamespace(ready=False, reason="no_provider"),
    )

    with pytest.raises(HTTPException) as caught:
        await dub_translate.dub_agent_fit(
            AgentFitRequest(
                target_lang="es",
                segments=[
                    AgentFitSegment(
                        id="s1",
                        text="Una línea larga.",
                        source_text="A long line.",
                        slot_seconds=1.0,
                        measured_seconds=2.0,
                    )
                ],
            )
        )

    assert caught.value.status_code == 409
    assert caught.value.detail == {
        "error": "llm_skill_unavailable",
        "skill": "slot_fitting",
        "reason": "no_provider",
    }
    fit.assert_not_awaited()


@pytest.mark.asyncio
async def test_openai_autofit_fit_pass_is_budget_bounded(monkeypatch):
    """A slow fit LLM must not spin one adjust_for_slot per segment unbounded:
    the whole translate returns within the budget and unfinished segments
    degrade to their literal (fit-budget) instead of hanging."""
    import time
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest, TranslateSegment
    from services import speech_rate
    _install_fake_openai(monkeypatch, content="hola mundo")

    monkeypatch.setenv("OMNIVOICE_CINEMATIC_BUDGET_S", "0.3")

    def _slow_fit(text, *, slot_seconds, target_lang, source_text=None, strict=False):
        time.sleep(3.0)  # far over the 0.3s budget
        return {"text": "FIT-SHOULD-NOT-WIN", "rate_ratio": 1.0}

    monkeypatch.setattr(speech_rate, "adjust_for_slot", _slow_fit)

    req = TranslateRequest(
        segments=[
            TranslateSegment(id="s1", text="Hello", slot_seconds=1.0),
            TranslateSegment(id="s2", text="World", slot_seconds=1.0),
        ],
        target_lang="es", provider="openai", source_lang="en", quality="autofit",
    )
    t0 = time.time()
    resp = await dub_translate.dub_translate(req)
    dt = time.time() - t0
    assert dt < 2.0, f"fit pass not budget-bounded (took {dt:.1f}s)"
    assert resp["quality_used"] == "autofit"
    for row in resp["translated"]:
        assert row["text"] == "hola mundo"          # degraded to literal, not the slow fit
        assert row.get("rate_error") == "fit-budget"


# ── P2: provider errors on the translate path must be scrubbed ──────────────


@pytest.mark.asyncio
async def test_openai_segment_error_is_scrubbed(monkeypatch):
    """An OpenAI-compatible provider that echoes a key / home path in its error
    body must not leak it into the per-segment error response."""
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest, TranslateSegment
    boom = RuntimeError(
        "401 invalid key sk-LEAKLEAKLEAKLEAKLEAK12345 for user at /Users/bob/proj"
    )
    _install_fake_openai(monkeypatch, raises=boom)

    req = TranslateRequest(
        segments=[TranslateSegment(id="s1", text="Hello")],
        target_lang="es", provider="openai", source_lang="en",
    )
    resp = await dub_translate.dub_translate(req)
    seg = resp["translated"][0]
    assert seg["text"] == "Hello"                 # fell back to source text
    assert "sk-LEAKLEAKLEAKLEAKLEAK12345" not in seg["error"]
    assert "/Users/bob" not in seg["error"]
    assert "***REDACTED***" in seg["error"]


# ── provider="openai" resolves through the LLM Providers/Skills system ───────
# The engine used to read only the TRANSLATE_* env vars, so a provider the user
# configured + tested in Settings → LLM Providers silently didn't power it.


class _RecordingLLMClient:
    """Minimal OpenAI-compatible fake that records create() kwargs."""

    def __init__(self, content):
        self.calls = []
        outer = self

        class _Completions:
            def create(self, **kw):
                outer.calls.append(kw)
                msg = type("M", (), {"content": content})
                choice = type("C", (), {"message": msg})
                return type("R", (), {"choices": [choice]})

        self.chat = type("Chat", (), {"completions": _Completions()})()


@pytest.mark.asyncio
async def test_openai_uses_provider_configured_in_settings(monkeypatch):
    """A ready dub_translation skill (Settings → LLM Providers) powers the
    engine — its client, its model, its timeout — with no env vars set."""
    import types
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest, TranslateSegment
    from services import llm_skills, translation_engines

    for var in ("TRANSLATE_API_KEY", "TRANSLATE_BASE_URL", "TRANSLATE_MODEL"):
        monkeypatch.delenv(var, raising=False)

    fake = _RecordingLLMClient("hallo welt")
    handle = types.SimpleNamespace(
        client=fake, model="provider-model", provider_id="groq", timeout=7.0)
    monkeypatch.setattr(llm_skills, "resolve_skill_client", lambda sid: handle)
    monkeypatch.setattr(translation_engines, "is_ready", lambda provider: True)

    req = TranslateRequest(
        segments=[TranslateSegment(id="s1", text="Hello")],
        target_lang="de", provider="openai", source_lang="en",
    )
    resp = await dub_translate.dub_translate(req)
    assert resp["translated"][0]["text"] == "hallo welt"
    assert fake.calls, "the skills-resolved client was not used"
    assert fake.calls[0]["model"] == "provider-model"
    assert fake.calls[0]["timeout"] == 7.0


@pytest.mark.asyncio
async def test_openai_unconfigured_400_names_llm_providers(monkeypatch):
    """Nothing configured anywhere → an up-front actionable 400 pointing at
    Settings → LLM Providers, not a raw per-segment 401."""
    import types
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest, TranslateSegment
    from services import llm_skills, translation_engines

    for var in ("TRANSLATE_API_KEY", "TRANSLATE_BASE_URL", "TRANSLATE_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(llm_skills, "resolve_skill_client", lambda sid: None)
    monkeypatch.setattr(
        llm_skills, "resolve_skill",
        lambda sid: types.SimpleNamespace(reason="no_provider"))
    # Isolate the branch's actionable response from the registry preflight;
    # registry readiness has its own contract tests.
    monkeypatch.setattr(translation_engines, "is_ready", lambda provider: True)

    req = TranslateRequest(
        segments=[TranslateSegment(id="s1", text="Hello")],
        target_lang="es", provider="openai", source_lang="en",
    )
    resp = await dub_translate.dub_translate(req)
    assert resp.status_code == 400
    assert b"LLM Providers" in resp.body


@pytest.mark.asyncio
async def test_openai_disabled_skill_400_names_llm_skills(monkeypatch):
    """A deliberately disabled dub_translation skill names the Skills page."""
    import types
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest, TranslateSegment
    from services import llm_skills, translation_engines

    for var in ("TRANSLATE_API_KEY", "TRANSLATE_BASE_URL", "TRANSLATE_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(llm_skills, "resolve_skill_client", lambda sid: None)
    monkeypatch.setattr(
        llm_skills, "resolve_skill",
        lambda sid: types.SimpleNamespace(reason="disabled"))
    monkeypatch.setattr(translation_engines, "is_ready", lambda provider: True)

    req = TranslateRequest(
        segments=[TranslateSegment(id="s1", text="Hello")],
        target_lang="es", provider="openai", source_lang="en",
    )
    resp = await dub_translate.dub_translate(req)
    assert resp.status_code == 400
    assert b"LLM Skills" in resp.body


@pytest.mark.asyncio
async def test_openai_env_fallback_still_works(monkeypatch):
    """Legacy env-only setups (no provider in the app) keep working unchanged,
    including TRANSLATE_MODEL selection."""
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest, TranslateSegment
    from services import llm_skills

    calls = _install_fake_openai(monkeypatch, content="hola mundo")
    monkeypatch.setenv("TRANSLATE_MODEL", "env-model")
    monkeypatch.setattr(llm_skills, "resolve_skill_client", lambda sid: None)

    req = TranslateRequest(
        segments=[TranslateSegment(id="s1", text="Hello")],
        target_lang="es", provider="openai", source_lang="en",
    )
    resp = await dub_translate.dub_translate(req)
    assert resp["translated"][0]["text"] == "hola mundo"
    assert calls and calls[0]["model"] == "env-model"

@pytest.mark.asyncio
async def test_argos_native_loader_error_does_not_expose_paths(monkeypatch):
    import builtins
    from core import execstack
    from api.routers.dub_translate import dub_translate
    from schemas.requests import TranslateRequest
    _install_fake_argos(monkeypatch)
    private = '/home/private-user/secrets/native/library.so'
    monkeypatch.setattr(execstack, 'ensure_ctranslate2_loadable', lambda: (False, private))
    original = builtins.__import__
    def fail_native(name, *args, **kwargs):
        if name == 'argostranslate.translate':
            raise OSError(private)
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', fail_native)
    response = await dub_translate(TranslateRequest(provider='argos', source_lang='en', target_lang='es', segments=[{'id':'1','text':'Hello'}]))
    assert response.status_code == 400
    assert private.encode() not in response.body
    assert b'CTranslate2' in response.body and b'reinstall' in response.body
    import json
    assert json.loads(response.body)['detail']['code'] == 'argos_runtime_unavailable'


@pytest.mark.parametrize("raw", [
    "chinese (traditional)", "Chinese (Traditional)", "zh-Hant-TW", "zh_Hant", "ZH-tw",
    "cmn-Hant", "zho-HK", "zh_MO",
])
def test_argos_lang_code_points_traditional_chinese_to_nllb(raw):
    from services.translation_engines import argos_lang_code

    with pytest.raises(ValueError, match="Traditional Chinese.*NLLB"):
        argos_lang_code(raw)


@pytest.mark.parametrize("raw", ["zh_CN", "zh_Hans", "cmn_Hans", "zho_CN"])
def test_argos_lang_code_underscore_simplified_locales_are_chinese(raw):
    from services.translation_engines import argos_lang_code

    assert argos_lang_code(raw) == "zh"


@pytest.mark.asyncio
async def test_argos_batch_retry_reports_unsupported_script(tmp_path, monkeypatch):
    from api.routers import batch
    from services import asr_backend, translation_engines
    from fastapi import HTTPException
    source = tmp_path / "source.mp4"
    source.touch()
    monkeypatch.setattr(batch, "_jobs", {"retry-script": {
        "status": "failed", "video_path": str(source), "source_lang": "en",
        "langs": ["zh-TW"], "translation_provider": "argos",
    }})
    monkeypatch.setattr(batch, "_batch_voice", lambda value: None)
    monkeypatch.setattr(asr_backend, "asr_model_missing_error", lambda: None)
    monkeypatch.setattr(translation_engines, "is_ready", lambda provider: True)
    def packs(source, targets):
        for target in targets:
            translation_engines.argos_lang_code(target)
    monkeypatch.setattr(translation_engines, "argos_pack_status", packs)
    with pytest.raises(HTTPException) as err:
        await batch.retry_batch_job("retry-script")
    assert err.value.status_code == 422
    assert "NLLB" in err.value.detail


# Latin, Hawaiian and Breton have no NLLB-200 language; they must be rejected
# with the "unsupported language" 400 rather than guessed.
_NLLB_UNSUPPORTED = {"la", "haw", "br"}


def _picker_codes() -> set[str]:
    import re
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "electron/src/shared/utils/languages.js").read_text(encoding="utf-8")
    codes = set(re.findall(r"\{ code: '([^']+)'", src))
    assert len(codes) > 80
    return codes


def test_nllb_resolves_every_dub_source_and_target_picker_code():
    from api.routers.dub_core import _DUB_SOURCE_LANG_CODES
    from api.routers.dub_translate import _nllb_language
    from transformers.models.nllb.tokenization_nllb import FAIRSEQ_LANGUAGE_CODES

    codes = set(_DUB_SOURCE_LANG_CODES) | {c.lower() for c in _picker_codes()}
    resolved = {code: _nllb_language(code) for code in codes}
    assert {c for c, v in resolved.items() if v is None} == _NLLB_UNSUPPORTED
    assert all(v in FAIRSEQ_LANGUAGE_CODES for v in resolved.values() if v)


def test_nllb_script_variants_and_aliases():
    from api.routers.dub_translate import _nllb_language

    assert _nllb_language("pa") == "pan_Guru"
    assert _nllb_language("sr") == "srp_Cyrl"
    assert _nllb_language("no") == _nllb_language("nb") == "nob_Latn"
    assert _nllb_language("jw") == "jav_Latn"
    assert _nllb_language("ne") == "npi_Deva"


# ── NLLB half precision on CUDA only ───────────────────────────────────────

class _Tensor:
    def __init__(self, values):
        self.values = values

    def to(self, device):
        return self


class _Tok:
    def __call__(self, texts, **kwargs):
        return {"input_ids": _Tensor(texts)}

    def convert_tokens_to_ids(self, target):
        return target

    def batch_decode(self, tokens, **kwargs):
        return tokens


class _Nllb:
    def __init__(self, dtype, fail_fp16_generate=False, fail_cuda_move=False, fail_float=False,
                 reload_partial_move=False):
        self.fail_float = fail_float
        self.place = "cpu"
        self.partial_move = reload_partial_move
        self.dtype = dtype
        self.fail_fp16_generate = fail_fp16_generate
        self.fail_cuda_move = fail_cuda_move

    def to(self, device):
        if self.fail_cuda_move and device == "cuda":
            raise RuntimeError("fp16 unsupported here")
        if self.partial_move and device == "cuda":
            self.place = "mixed"  # some params moved before the failure
            raise RuntimeError("CUDA out of memory while moving")
        self.place = device
        return self

    def float(self):
        if self.fail_float:
            self.dtype = "mixed"  # half-converted, then OOM
            raise RuntimeError("CUDA out of memory during float()")
        self.dtype = "float32"
        return self

    def generate(self, *, input_ids, **kwargs):
        if self.dtype == "float16" and self.fail_fp16_generate:
            raise RuntimeError("probability tensor contains inf or nan")
        return [f"t:{x}" for x in input_ids.values]


async def _run_nllb(monkeypatch, *, cuda, mps=False, **model_kw):
    import torch
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest
    from services import model_acceptance, translation_engines

    loads = []

    def _load(factory, **kwargs):
        if factory.__name__ == "AutoTokenizer":
            return _Tok()
        loads.append(kwargs)
        # A reload (no dtype) is always a clean model; only the fp16 one is faulty.
        kw = {k: v for k, v in model_kw.items() if k != "reload_partial_move"} if "torch_dtype" in kwargs else {
            k: v for k, v in model_kw.items() if k not in ("fail_float", "fail_fp16_generate")}
        return _Nllb(str(kwargs.get("torch_dtype", "float32")).replace("torch.", ""), **kw)

    monkeypatch.setattr(dub_translate, "_load_nllb_component", _load)
    monkeypatch.setattr(dub_translate, "_nllb_model", None)
    monkeypatch.setattr(dub_translate, "_nllb_tokenizer", None)
    monkeypatch.setattr(dub_translate, "_nllb_device", None)
    monkeypatch.setattr(dub_translate._nllb_state, "fp16", False)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: cuda)
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: mps)
    monkeypatch.setattr(model_acceptance, "ensure_accepted", lambda _: None)
    monkeypatch.setattr(translation_engines, "is_installed", lambda _: True)
    monkeypatch.setattr(translation_engines, "is_ready", lambda _: True)
    monkeypatch.setenv("OMNIVOICE_UNLOAD_NLLB", "0")
    request = TranslateRequest(
        provider="nllb", source_lang="en", target_lang="de",
        segments=[{"id": "1", "text": "hello"}],
    )
    response = await dub_translate.dub_translate(request)
    return response, loads, dub_translate


@pytest.mark.asyncio
async def test_nllb_loads_fp16_on_cuda(monkeypatch):
    import torch

    response, loads, mod = await _run_nllb(monkeypatch, cuda=True)
    assert loads == [{"torch_dtype": torch.float16}]
    assert response["translated"][0]["text"] == "t:hello" and mod._nllb_state.fp16 is True


@pytest.mark.asyncio
@pytest.mark.parametrize("cuda,mps", [(False, True), (False, False)])
async def test_nllb_stays_float32_off_cuda(monkeypatch, cuda, mps):
    response, loads, mod = await _run_nllb(monkeypatch, cuda=cuda, mps=mps)
    assert loads == [{}] and mod._nllb_state.fp16 is False
    assert response["translated"][0]["text"] == "t:hello"


@pytest.mark.asyncio
async def test_nllb_fp16_load_failure_reloads_float32(monkeypatch):
    import torch

    response, loads, mod = await _run_nllb(monkeypatch, cuda=True, fail_cuda_move=True)
    assert loads[0] == {"torch_dtype": torch.float16} and len(loads) == 2
    assert mod._nllb_state.fp16 is False


@pytest.mark.asyncio
async def test_nllb_fp16_generate_failure_retries_float32(monkeypatch):
    response, _loads, mod = await _run_nllb(monkeypatch, cuda=True, fail_fp16_generate=True)
    assert response["translated"][0]["text"] == "t:hello"
    assert mod._nllb_state.fp16 is False


@pytest.mark.asyncio
async def test_nllb_half_converted_model_is_reloaded_clean(monkeypatch):
    response, loads, mod = await _run_nllb(
        monkeypatch, cuda=True, fail_fp16_generate=True, fail_float=True)
    assert response["translated"][0]["text"] == "t:hello"
    assert mod._nllb_state.fp16 is False
    assert mod._nllb_model.dtype == "float32"  # not the "mixed" survivor
    assert len(loads) == 2 and "torch_dtype" not in loads[1]


@pytest.mark.asyncio
async def test_nllb_generation_and_unload_share_one_lock(monkeypatch):
    import threading

    from api.routers import dub_translate as mod

    holder_in = threading.Event()
    release = threading.Event()

    def _work():
        holder_in.set()
        release.wait(5)
        return "done"

    t = threading.Thread(target=mod._locked_nllb(_work))
    t.start()
    assert holder_in.wait(5)
    got = []
    u = threading.Thread(target=lambda: (mod._unload_nllb(), got.append(1)))
    u.start()
    u.join(0.2)
    assert u.is_alive() and not got  # unload waits for the holder
    release.set()
    t.join(5)
    u.join(5)
    assert got == [1]


@pytest.mark.asyncio
async def test_unload_waits_for_nllb_lock_off_the_event_loop(monkeypatch):
    """The post-translation unload must not block the loop on a held lock.

    A worker thread takes ``_nllb_lock`` right when the unload decision is made
    (so the translation itself has already finished); the unload then has to
    wait for it. With a synchronous ``_unload_nllb()`` the loop would freeze
    until the worker lets go, and the heartbeat could not tick meanwhile.
    """
    import threading

    from api.routers import dub_translate as mod

    holding = threading.Event()
    release = threading.Event()
    ticks = []
    at_release = {}

    def _worker():
        with mod._nllb_lock:
            holding.set()
            # Backstop only: a blocked loop (the bug) cannot set `release`.
            release.wait(3)
            at_release["ticks"] = len(ticks)

    def _decide_unload():
        threading.Thread(target=_worker, daemon=True).start()
        assert holding.wait(5)  # lock is now held by the worker
        return True

    async def _heartbeat(enough):
        while True:
            ticks.append(1)
            if len(ticks) >= 50:
                enough.set()
            await asyncio.sleep(0)

    async def _driver():
        enough = asyncio.Event()
        beat = asyncio.ensure_future(_heartbeat(enough))
        try:
            await asyncio.wait_for(enough.wait(), 5)  # loop turns while worker holds the lock
            release.set()
        finally:
            beat.cancel()

    driver = {}

    def _decide_then_drive():
        result = _decide_unload()
        # Heartbeat starts while the worker holds the lock and the unload is pending.
        driver["task"] = asyncio.get_event_loop().create_task(_driver())
        return result

    monkeypatch.setattr(mod, "_should_unload_nllb", _decide_then_drive)
    response, _loads, _mod = await _run_nllb(monkeypatch, cuda=False)
    await driver["task"]
    assert response["translated"][0]["text"] == "t:hello"
    assert at_release["ticks"] >= 50  # loop kept ticking while the lock was held
    assert mod._nllb_model is None   # and the unload completed after release


@pytest.mark.asyncio
async def test_failed_cuda_reload_placement_is_moved_fully_to_cpu(monkeypatch):
    response, _loads, mod = await _run_nllb(
        monkeypatch, cuda=True, fail_fp16_generate=True, fail_float=True,
        reload_partial_move=True)
    assert response["translated"][0]["text"] == "t:hello"
    assert mod._nllb_device == "cpu" and mod._nllb_model.place == "cpu"
    assert mod._nllb_state.fp16 is False


@pytest.mark.asyncio
@pytest.mark.parametrize("env, chosen, used", [
    (None, None, "argos"),
    (None, "nllb", "nllb"),
    ("openai", "nllb", "openai"),
])
async def test_a_request_without_a_translator_uses_the_chosen_one(monkeypatch, env, chosen, used):
    """It used Google, whatever Settings said: the text would leave the computer unasked."""
    from api.routers import dub_translate
    from core import prefs
    from schemas.requests import TranslateRequest
    from services import translation_engines

    asked = []
    monkeypatch.setattr(translation_engines, "get_engine", lambda name: asked.append(name))
    monkeypatch.setattr(prefs, "get", lambda key, default=None: chosen or default)
    monkeypatch.delenv("TRANSLATE_PROVIDER", raising=False)
    if env:
        monkeypatch.setenv("TRANSLATE_PROVIDER", env)

    await dub_translate.dub_translate(TranslateRequest(
        source_lang="en", target_lang="es", segments=[{"id": "1", "text": "one"}]))

    assert asked[0] == used


def test_chinese_script_and_cantonese_aliases_in_translate_codes_and_lang_names():
    from api.routers.dub_translate import LANG_NAMES, TRANSLATE_CODES

    assert TRANSLATE_CODES["cmn-Hant"] == "zh-TW"
    assert TRANSLATE_CODES["zh-Hant"] == "zh-TW"
    assert TRANSLATE_CODES["zh-TW"] == "zh-TW"
    assert TRANSLATE_CODES["zh-Hans"] == "zh-CN"
    assert TRANSLATE_CODES["cmn-Hans"] == "zh-CN"

    assert LANG_NAMES["cmn-Hant"] == "Chinese (Traditional)"
    assert LANG_NAMES["zh-TW"] == "Chinese (Traditional)"
    assert LANG_NAMES["zh-Hant"] == "Chinese (Traditional)"
    assert LANG_NAMES["zh-Hans"] == "Chinese (Simplified)"
    assert LANG_NAMES["yue"] == "Cantonese"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "target_lang, expected_name, expected_script",
    [
        ("cmn-Hant", "Chinese (Traditional)", "CJK"),
        ("cmn-Hans", "Chinese (Simplified)", "CJK"),
        ("yue", "Cantonese", "CJK"),
        ("ar-EG", "ar-EG", "ARABIC"),
    ],
)
async def test_openai_enforces_script_guard_and_prompt_for_bcp47_and_chinese_tags(
    monkeypatch, target_lang, expected_name, expected_script,
):
    from api.routers import dub_translate
    from schemas.requests import TranslateRequest, TranslateSegment
    from services import llm_skills

    calls = _install_fake_openai(monkeypatch, content="This is pure English.")
    monkeypatch.setattr(llm_skills, "resolve_skill_client", lambda sid: None)

    req = TranslateRequest(
        segments=[TranslateSegment(id="s1", text="Hello world.")],
        target_lang=target_lang,
        provider="openai",
        source_lang="en",
        auto_glossary=False,
        reflect=False,
    )
    resp = await dub_translate.dub_translate(req)

    assert len(calls) == 2  # rejected wrong script and retried once
    system_prompt = calls[0]["messages"][0]["content"]
    assert f"into {expected_name}." in system_prompt
    assert f"MUST be written in {expected_script} script" in system_prompt
    row = resp["translated"][0]
    assert row["text"] == "Hello world."
    assert "error" in row and "script_ratio=0.00" in row["error"]


@pytest.mark.asyncio
async def test_google_maps_cmn_hant_target_and_lowercase_cmn_source(monkeypatch):
    from api.routers import dub_translate

    calls = []

    class FakeTranslator:
        def __init__(self, source=None, target=None, **kwargs):
            calls.append({"source": source, "target": target})

        def translate(self, text):
            return f"[{calls[-1]['source']}->{calls[-1]['target']}]{text}"

    class FakeModule:
        GoogleTranslator = FakeTranslator

    monkeypatch.setitem(__import__("sys").modules, "deep_translator", FakeModule)

    req = _FakeReq(
        segments=[
            _FakeSeg("s1", "Hello"),
            _FakeSeg("s2", "World", target_lang="zh-Hant"),
        ],
        target_lang="cmn-Hant",
        provider="google",
        source_lang="cmn-hans",
    )
    resp = await dub_translate.dub_translate(req)
    texts = {t["id"]: t["text"] for t in resp["translated"]}
    assert texts["s1"] == "[zh-CN->zh-TW]Hello"
    assert texts["s2"] == "[zh-CN->zh-TW]World"

