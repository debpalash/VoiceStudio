import { translationActivity } from './translation-activity';
import { ingestDubUrl, isDubUrl } from './dub-session';
import { DUB_DRAFT_KEY, restoreDubDraft } from './dub-draft';
import { TRANSLATION_TARGETS } from '@/lib/translation-targets';
import { beforeEach, expect, it, vi } from 'vitest';
import { toast } from 'sonner';
import { ApiError, apiJson } from '@/lib/api/client';
import { consumeTaskStream, IncompleteTaskStreamError } from '@/lib/api/event-stream';
import { dubNewProjectOpen, setDubNewProjectOpen } from './dub-new-project';
import { dubInputSelection, setDubInputSelection } from './dub-input-selection';
const diagnosticCapture = vi.hoisted(() => vi.fn());
const preparedCapture = vi.hoisted(() => vi.fn());
const cookiePolicy = vi.hoisted(() => ({ allowed: true }));
vi.mock('@shared/utils/cookieExport', async (load) => ({
  ...(await load<typeof import('@shared/utils/cookieExport')>()),
  _cookieTransportAllowed: () => cookiePolicy.allowed,
}));
const diagnosticGrant = vi.hoisted(() => ({
  active: false,
  observation: { revision: 1, observedAtMs: 1, grantEpoch: 'a'.repeat(32) },
}));
vi.mock('@/lib/diagnostic-reports', () => ({
  captureDiagnosticException: diagnosticCapture,
  prepareDiagnosticException: (_error: unknown, category: string, stage: string) =>
    diagnosticGrant.active
      ? { input: { category, stage, source: 'renderer' }, observation: diagnosticGrant.observation }
      : null,
  capturePreparedDiagnostic: preparedCapture,
  initializeDiagnosticReporting: vi.fn(),
  observeDiagnosticConsent: () => (diagnosticGrant.active ? diagnosticGrant.observation : null),
  diagnosticConsentStillCurrent: (observation: unknown) =>
    diagnosticGrant.active && observation === diagnosticGrant.observation,
}));
beforeEach(() => {
  cookiePolicy.allowed = true;
  diagnosticGrant.active = false;
  diagnosticCapture.mockClear();
  preparedCapture.mockClear();
});
it.each(['transport', 'too-large'] as const)(
  'does not report local cookie %s validation as an operation failure',
  async (kind) => {
    const previous = dubSession.state;
    const text = vi.fn(async () => 'private fixture cookies');
    const cookieFile = { size: kind === 'too-large' ? 10_000_000 : 1, text } as unknown as File;
    cookiePolicy.allowed = kind !== 'transport';
    vi.mocked(apiJson).mockClear();
    diagnosticGrant.active = true;
    try {
      dubSession.setState((current) => ({ ...current, phase: 'idle', recovery: null }));
      await ingestDubUrl('https://fixture.invalid/video', cookieFile);
      expect(dubSession.state.error).toBe(
        kind === 'too-large' ? 'DUB_COOKIE_TOO_LARGE' : 'DUB_COOKIE_TRANSPORT',
      );
      expect(diagnosticCapture).not.toHaveBeenCalled();
      expect(preparedCapture).not.toHaveBeenCalled();
      expect(text).not.toHaveBeenCalled();
      expect(apiJson).not.toHaveBeenCalled();
    } finally {
      dubSession.setState(() => previous);
    }
  },
);
import {
  applyDubQc,
  attachDubProject,
  applyDubTranslationRows,
  replaceDubSegmentTexts,
  restoreDubSegments,
  uploadDub,
  setDubProduction,
  setDubFitOptions,
  dubSession,
  openDubProject,
  generateDub,
  generateDubBatch,
  planDubIncremental,
  resumeDub,
  transcribeDub,
  canTranscribeDub,
  editDubCueText,
  editDubSegment,
  clearDubEditHistory,
  clearDubDraftForReset,
  DUB_AGENT_UNAVAILABLE,
  deleteDubSegment,
  importDubSubtitles,
  insertDubSegment,
  mergeDubSegment,
  moveResizeDubSegment,
  cancelDub,
  dubCancelling,
  redoDubEdit,
  resetDubSession,
  removeDubSource,
  dubSourceRemovable,
  translateDub,
  translateDubBatch,
  translateDubBatchWithAgent,
  translateDubWithAgent,
  setDubTarget,
  switchDubEditingLanguage,
  keepDubSourceText,
  splitDubSegment,
  undoDubEdit,
  nextDubSpeakerId,
  setDubSegmentsSpeaker,
  recordDubSavedFile,
  flushDubDraft,
} from './dub-session';

it.each([
  [
    'generate',
    (targets: Array<{ lang: string; code: string }>) => generateDubBatch(targets, 'google'),
  ],
  [
    'translate',
    (targets: Array<{ lang: string; code: string }>) => translateDubBatch(targets, 'google'),
  ],
  [
    'agent',
    (targets: Array<{ lang: string; code: string }>) =>
      translateDubBatchWithAgent(targets, 'codex'),
  ],
] as const)(
  'keeps QC attached to the restored language when the %s batch fails',
  async (_, batch) => {
    const prior = dubSession.state;
    try {
      dubSession.setState((state) => ({
        ...state,
        jobId: 'batch-qc',
        phase: 'editing',
        recovery: null,
        quality: 'fast',
        target: 'Spanish',
        segments: [
          {
            id: 'a',
            start: 0,
            end: 1,
            text: 'Hola',
            text_original: 'Hello',
            translations: { es: 'Hola', fr: 'Bonjour' },
            qc_flagged: true,
            qc_recognized: 'Hola',
            qcByLang: {
              es: { qc_flagged: true, qc_recognized: 'Hola' },
              fr: { qc_flagged: false, qc_recognized: 'Bonjour' },
            },
          },
          { id: 'b', start: 1, end: 2, text: 'Otra frase', text_original: 'Another line' },
        ],
      }));
      vi.mocked(apiJson).mockRejectedValueOnce(new Error('Translation unavailable'));

      await expect(batch([{ lang: 'French', code: 'fr' }])).resolves.toEqual(['French']);
      expect(dubSession.state.target).toBe('French');
      expect(dubSession.state.segments[0]).toMatchObject({
        text: 'Bonjour',
        qc_flagged: false,
        qc_recognized: 'Bonjour',
      });
    } finally {
      dubSession.setState(() => prior);
    }
  },
);

it('preserves silent and completed cues during automatic batch translation', async () => {
  const prior = dubSession.state;
  try {
    dubSession.setState((state) => ({
      ...state,
      jobId: 'batch-with-silence',
      phase: 'editing',
      recovery: null,
      quality: 'fast',
      target: 'Spanish',
      segments: [
        {
          id: 'a',
          start: 0,
          end: 1,
          text: '',
          text_original: 'Quiet',
          translations: { es: '' },
          silentTranslationLanguages: ['es'],
        },
        {
          id: 'b',
          start: 1,
          end: 2,
          text: 'Hola',
          text_original: 'Hello',
          translations: { es: 'Hola' },
        },
        { id: 'c', start: 2, end: 3, text: 'Goodbye', text_original: 'Goodbye' },
      ],
    }));
    const api = vi.mocked(apiJson);
    api
      .mockReset()
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce({
        translated: [{ id: 'c', text: 'Adios' }],
      });
    await expect(translateDub('es', 'google', { forGeneration: true })).resolves.toBe(true);
    const request = api.mock.calls.find(([path]) => path === '/dub/translate');
    expect(
      JSON.parse(String(request?.[1]?.body)).segments.map((cue: { id: string }) => cue.id),
    ).toEqual(['c']);
    expect(dubSession.state.segments.map((cue) => cue.translations?.es)).toEqual([
      '',
      'Hola',
      'Adios',
    ]);
  } finally {
    dubSession.setState(() => prior);
  }
});

it.each([true, false])(
  'retries another language without replacing the displayed cue or its QC (failed rows only %s)',
  async (retryFailed) => {
    const prior = dubSession.state;
    try {
      const spanishQc = { qc_flagged: true, qc_recognized: 'Hola' };
      dubSession.setState((state) => ({
        ...state,
        jobId: 'retry-language',
        phase: 'editing',
        recovery: null,
        quality: 'fast',
        target: 'Spanish',
        segments: [
          {
            id: 'a',
            start: 0,
            end: 1,
            text: 'Hola',
            text_original: 'Hello',
            translations: { es: 'Hola' },
            translate_error: 'Network failure',
            translate_errors: { fr: 'Network failure' },
            ...spanishQc,
            qcByLang: { es: spanishQc },
          },
        ],
      }));
      vi.mocked(apiJson)
        .mockReset()
        .mockResolvedValueOnce([])
        .mockResolvedValueOnce({
          translated: [{ id: 'a', text: 'Bonjour' }],
        });
      await expect(
        translateDub('fr', 'google', { retryFailed, keepActiveLanguage: true }),
      ).resolves.toBe(true);
      expect(dubSession.state.segments[0]).toMatchObject({
        text: 'Hola',
        translations: { es: 'Hola', fr: 'Bonjour' },
        ...spanishQc,
        qcByLang: { es: spanishQc },
      });
      expect(dubSession.state.segments[0].translate_errors).toBeUndefined();
      expect(dubSession.state.segments[0].translate_error).toBeUndefined();
    } finally {
      dubSession.setState(() => prior);
    }
  },
);

it('keeps a legacy translation error with the language that failed', () => {
  const prior = dubSession.state;
  try {
    dubSession.setState((state) => ({
      ...state,
      phase: 'editing',
      recovery: null,
      target: 'Spanish',
      segments: [
        {
          id: 'a',
          start: 0,
          end: 1,
          text: 'Hello',
          text_original: 'Hello',
          translations: { fr: 'Bonjour' },
          translate_error: 'Network failure',
        },
      ],
    }));
    setDubTarget('French', 'fr');
    expect(dubSession.state.segments[0]).toMatchObject({
      text: 'Bonjour',
      translate_errors: { es: 'Network failure' },
    });
    expect(dubSession.state.segments[0].translate_error).toBeUndefined();
    setDubTarget('Spanish', 'es');
    expect(dubSession.state.segments[0].translate_error).toBe('Network failure');
  } finally {
    dubSession.setState(() => prior);
  }
});

it('corrects the source in a fresh transcript and scopes later edits to the active translation', () => {
  const prior = dubSession.state;
  try {
    const cue = { id: 'a', start: 0, end: 2, text: 'Source', text_original: 'Source' };
    dubSession.setState((state) => ({
      ...state,
      phase: 'editing',
      recovery: null,
      sourceLanguage: 'en',
      sourceLang: 'en',
      subtitleTargetLang: undefined,
      target: 'Spanish',
      tracks: [],
      segments: [cue],
    }));
    editDubCueText('a', 'Corrected source');
    expect(dubSession.state.segments[0]).toMatchObject({ text_original: 'Corrected source' });
    dubSession.setState((state) => ({
      ...state,
      target: 'French',
      segments: [
        { ...state.segments[0], translations: { es: 'Texto' }, translate_errors: { fr: 'Failed' } },
      ],
    }));
    editDubCueText('a', 'Texte');
    expect(dubSession.state.segments[0]).toMatchObject({
      text: 'Texte',
      text_original: 'Corrected source',
      translations: { es: 'Texto', fr: 'Texte' },
    });
    expect(dubSession.state.segments[0].translate_errors).toBeUndefined();
  } finally {
    dubSession.setState(() => prior);
    clearDubEditHistory();
  }
});

it.each(['generating', 'recovery'] as const)('keeps the transcript language during %s', (state) => {
  const prior = dubSession.state;
  try {
    dubSession.setState((current) => ({
      ...current,
      phase: state === 'generating' ? 'generating' : 'editing',
      recovery: state === 'recovery' ? 'generating' : null,
      target: 'Spanish',
      multiTargets: [{ lang: 'French', code: 'fr' }],
      segments: [
        {
          id: 'a',
          start: 0,
          end: 2,
          text: 'Hola',
          text_original: 'Hello',
          translations: { es: 'Hola', fr: 'Salut' },
        },
      ],
    }));
    const busy = dubSession.state;
    expect(switchDubEditingLanguage({ lang: 'French', code: 'fr' })).toBe(false);
    expect(dubSession.state).toBe(busy);
    dubSession.setState((current) => ({ ...current, phase: 'editing', recovery: null }));
    expect(switchDubEditingLanguage({ lang: 'French', code: 'fr' })).toBe(true);
    expect(dubSession.state.target).toBe('French');
    expect(dubSession.state.segments[0].text).toBe('Salut');
    expect(dubSession.state.multiTargets).toEqual([{ lang: 'Spanish', code: 'es' }]);
  } finally {
    dubSession.setState(() => prior);
  }
});

it('uses corrected target subtitles as source and drops old Agent provenance', () => {
  const prior = dubSession.state;
  try {
    dubSession.setState((state) => ({
      ...state,
      phase: 'editing',
      recovery: null,
      target: 'French',
      subtitleTargetLang: 'fr',
      segments: [
        {
          id: 'a',
          start: 0,
          end: 2,
          text: 'Bonjour',
          text_original: 'Bonjour',
          translations: { fr: 'Bonjour', es: 'Hola' },
          agent_generated_lang: 'fr',
          agent_generated_langs: ['fr', 'es'],
        },
      ],
    }));
    editDubCueText('a', 'Salut');
    setDubTarget('Spanish', 'es');
    expect(dubSession.state.segments[0]).toMatchObject({
      text: 'Salut',
      text_original: 'Salut',
      translations: undefined,
      agent_generated_lang: undefined,
      agent_generated_langs: undefined,
    });
  } finally {
    dubSession.setState(() => prior);
    clearDubEditHistory();
  }
});

it('falls back to source text for a damaged saved translation', () => {
  const prior = dubSession.state;
  try {
    dubSession.setState((state) => ({
      ...state,
      phase: 'editing',
      recovery: null,
      target: 'English',
      segments: [
        {
          id: 'a',
          start: 0,
          end: 2,
          text: 'Hello',
          text_original: 'Hello',
          translations: JSON.parse('{"es":0}'),
        },
      ],
    }));
    setDubTarget('Spanish', 'es');
    expect(dubSession.state.segments[0].text).toBe('Hello');
  } finally {
    dubSession.setState(() => prior);
  }
});

it('keeps an intentionally silent translation after switching away and back', () => {
  const prior = dubSession.state;
  try {
    dubSession.setState((state) => ({
      ...state,
      phase: 'editing',
      recovery: null,
      target: 'Spanish',
      segments: [
        {
          id: 'a',
          start: 0,
          end: 2,
          text: 'Hola',
          text_original: 'Hello',
          translations: { es: 'Hola', fr: 'Salut' },
        },
      ],
    }));
    editDubCueText('a', '');
    setDubTarget('French', 'fr');
    expect(dubSession.state.segments[0].text).toBe('Salut');
    setDubTarget('Spanish', 'es');
    expect(dubSession.state.segments[0]).toMatchObject({
      text: '',
      text_original: 'Hello',
      translations: { es: '', fr: 'Salut' },
      silentTranslationLanguages: ['es'],
    });
    editDubCueText('a', 'De vuelta');
    expect(dubSession.state.segments[0].silentTranslationLanguages).toBeUndefined();
  } finally {
    dubSession.setState(() => prior);
    clearDubEditHistory();
  }
});

it('links a completed first save to its edited draft and preserves a different saved copy', () => {
  const prior = dubSession.state;
  try {
    dubSession.setState((state) => ({ ...state, jobId: 'shared-job', project: undefined }));
    const unsaved = dubSession.state;
    dubSession.setState((state) => ({ ...state, filename: 'edited.wav' }));
    const saved = { id: 'first-save', name: 'First save', state: {} };
    attachDubProject(unsaved, saved);
    expect(dubSession.state.project?.id).toBe('first-save');
    expect(dubSession.state.playbackDraftId).toBe(unsaved.playbackDraftId);
    expect(dubSession.state.filename).toBe('edited.wav');

    const oldDraft = dubSession.state;
    dubSession.setState((state) => ({
      ...state,
      project: { id: 'another-copy', name: 'Another copy', state: {} },
    }));
    attachDubProject(oldDraft, saved);
    expect(dubSession.state.project?.id).toBe('another-copy');
    setDubNewProjectOpen(true);
    expect(openDubProject(saved)).toBe(true);
    expect(dubNewProjectOpen.state).toBe(false); // it asked about the previous dub
    expect(dubSession.state.playbackDraftId).not.toBe(oldDraft.playbackDraftId);
  } finally {
    dubSession.setState(() => prior);
  }
});

it('undoes adjacent edits in each language independently and displays the current language', () => {
  const prior = dubSession.state;
  clearDubEditHistory();
  try {
    dubSession.setState((state) => ({
      ...state,
      phase: 'editing',
      recovery: null,
      target: 'French',
      segments: [
        {
          id: 'a',
          start: 0,
          end: 2,
          text: 'Bonjour',
          text_original: 'Hello',
          translations: { es: 'Hola', fr: 'Bonjour' },
        },
      ],
    }));
    editDubCueText('a', 'Salut');
    setDubTarget('Spanish', 'es');
    editDubCueText('a', 'Buenos días');
    undoDubEdit();
    expect(dubSession.state.segments[0]).toMatchObject({
      text: 'Hola',
      translations: { es: 'Hola', fr: 'Salut' },
    });
    undoDubEdit();
    expect(dubSession.state.segments[0]).toMatchObject({
      text: 'Hola',
      translations: { es: 'Hola', fr: 'Bonjour' },
    });
    redoDubEdit();
    expect(dubSession.state.segments[0]).toMatchObject({
      text: 'Hola',
      translations: { es: 'Hola', fr: 'Salut' },
    });
  } finally {
    dubSession.setState(() => prior);
    clearDubEditHistory();
  }
});

it('keeps French verification when Spanish is edited and clears it for a shared timing edit', () => {
  const prior = dubSession.state;
  try {
    dubSession.setState((state) => ({
      ...state,
      phase: 'editing',
      recovery: null,
      target: 'Spanish',
      segments: [
        {
          id: 'a',
          start: 0,
          end: 2,
          text: 'Hola',
          text_original: 'Hello',
          translations: { es: 'Hola', fr: 'Salut' },
        },
      ],
    }));
    const mark = { seg_id: 'a', drift: 0.5, flagged: true, recognized_text: 'Test' };
    applyDubQc('fr', [mark]);
    applyDubQc('es', [mark]);
    editDubCueText('a', 'Buenas');
    expect(dubSession.state.segments[0].qcByLang?.fr?.qc_flagged).toBe(true);
    expect(dubSession.state.segments[0].qc_flagged).toBeUndefined();
    expect(dubSession.state.segments[0].qcByLang?.es).toBeUndefined();
    applyDubQc('es', [mark]);
    replaceDubSegmentTexts([{ id: 'a', text: 'Buenos días' }], 'es');
    expect(dubSession.state.segments[0].qcByLang?.fr?.qc_flagged).toBe(true);
    expect(dubSession.state.segments[0].qcByLang?.es).toBeUndefined();
    moveResizeDubSegment('a', { start: 0, end: 1 });
    expect(dubSession.state.segments[0].qcByLang).toBeUndefined();
  } finally {
    dubSession.setState(() => prior);
    clearDubEditHistory();
  }
});

it('matches verification by cue ID and preserves an unchanged language when undoing', () => {
  const prior = dubSession.state;
  try {
    dubSession.setState((state) => ({
      ...state,
      phase: 'editing',
      recovery: null,
      target: 'French',
      sourceLanguage: 'en',
      sourceLang: 'en',
      subtitleTargetLang: undefined,
      segments: [
        {
          id: '1',
          start: 0,
          end: 1,
          text: 'Bonjour',
          text_original: 'Hello',
          translations: { fr: 'Bonjour', es: 'Hola' },
        },
        { id: '0_new', start: 1, end: 2, text: 'New', text_original: 'New' },
      ],
    }));
    editDubCueText('1', 'Salut');
    setDubTarget('Spanish', 'es');
    applyDubQc('es', [{ seg_id: '1', drift: 0.6, flagged: true, recognized_text: 'Hola' }]);
    applyDubQc('fr', [{ seg_id: '1', drift: 0.4, flagged: true, recognized_text: 'Salut' }]);
    expect(dubSession.state.segments[1].qcByLang).toBeUndefined();
    undoDubEdit();
    expect(dubSession.state.segments[0]).toMatchObject({ text: 'Hola', qc_recognized: 'Hola' });
    expect(dubSession.state.segments[0].qcByLang?.fr).toBeUndefined();
    setDubTarget('French', 'fr');
    expect(dubSession.state.segments[0].text).toBe('Bonjour');
    expect(dubSession.state.segments[0].qc_flagged).toBeUndefined();
  } finally {
    dubSession.setState(() => prior);
    clearDubEditHistory();
  }
});

it('versions every published mix even when it reuses the same speech takes', async () => {
  const prior = dubSession.state;
  try {
    dubSession.setState((state) => ({
      ...state,
      phase: 'editing',
      jobId: 'mixed-job',
      recovery: null,
      quality: 'fast',
      target: 'Spanish',
      segments: [{ id: 'a', start: 0, end: 1, text: 'Hola', text_original: 'Hello' }],
      publishedRevisionByLang: { fr: 'french-mix' },
    }));
    for (const task_id of ['first-mix', 'reused-takes-mix']) {
      vi.mocked(apiJson).mockResolvedValueOnce({ task_id });
      vi.mocked(consumeTaskStream).mockImplementationOnce(async (_path, emit) => {
        emit({
          type: 'done',
          language_code: 'es',
          tracks: ['es', 'fr'],
          seg_hashes: { a: 'same-take' },
        });
      });
      await expect(generateDub('Spanish', 'es')).resolves.toBe(true);
      expect(dubSession.state.publishedRevisionByLang).toEqual({ es: task_id, fr: 'french-mix' });
    }
  } finally {
    dubSession.setState(() => prior);
  }
});

it('keeps verification marks with the language that was checked', async () => {
  const prior = dubSession.state;
  try {
    dubSession.setState((current) => ({
      ...current,
      phase: 'editing',
      jobId: 'qc-job',
      recovery: null,
      quality: 'fast',
      target: 'Spanish',
      segments: [{ id: 'a', start: 0, end: 1, text: 'Hola', text_original: 'Hello' }],
    }));
    applyDubQc('fr', [{ seg_id: 'a', drift: 0.5, flagged: true, recognized_text: 'Bonjour' }]);
    expect(dubSession.state.segments[0].qc_flagged).toBeUndefined();
    applyDubQc('es', [{ seg_id: 'a', drift: 0.6, flagged: true, recognized_text: 'Hola' }]);
    vi.mocked(apiJson).mockClear().mockResolvedValueOnce({ task_id: 'qc-task' });
    vi.mocked(consumeTaskStream).mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'done', language_code: 'es', tracks: ['es', 'fr'] });
    });
    await expect(generateDub('Spanish', 'es')).resolves.toBe(true);
    expect(dubSession.state.segments[0].qc_flagged).toBeUndefined();
    setDubTarget('French', 'fr');
    expect(dubSession.state.segments[0]).toMatchObject({
      qc_flagged: true,
      qc_recognized: 'Bonjour',
    });
    setDubTarget('Spanish', 'es');
    expect(dubSession.state.segments[0].qc_flagged).toBeUndefined();
  } finally {
    dubSession.setState(() => prior);
  }
});
vi.mock('@/lib/api/client', async (load) => ({
  ...(await load<typeof import('@/lib/api/client')>()),
  apiJson: vi.fn(),
}));
vi.mock('@/lib/api/event-stream', async (load) => ({
  ...(await load<typeof import('@/lib/api/event-stream')>()),
  consumeTaskStream: vi.fn(),
}));

it('clears staged source and subtitles only after a saved project opens', () => {
  const previousInput = dubInputSelection.state;
  const previousSession = dubSession.state;
  const captions = new File(['caption'], 'pending.srt');
  const translatedCaptions = new File(['translation'], 'translated.srt');
  const project = { id: 'saved', name: 'Saved', state: { dubJobId: 'saved-job' } };
  try {
    dubSession.setState((state) => ({ ...state, recovery: null }));
    setDubInputSelection({ captions, translatedCaptions, submitting: true });
    expect(openDubProject(project)).toBe(false);
    expect(dubInputSelection.state.captions).toBe(captions);
    expect(dubInputSelection.state.translatedCaptions).toBe(translatedCaptions);

    setDubInputSelection({ submitting: false });
    expect(openDubProject(project)).toBe(true);
    expect(dubSession.state.project).toBe(project);
    expect(dubInputSelection.state.captions).toBeUndefined();
    expect(dubInputSelection.state.translatedCaptions).toBeUndefined();
  } finally {
    dubInputSelection.setState(() => previousInput);
    dubSession.setState(() => previousSession);
  }
});

it.each(['Auto', 'English'])(
  'plans incremental speech with its %s generation language',
  async (language) => {
    const previous = dubSession.state;
    try {
      dubSession.setState((current) => ({
        ...current,
        fingerprintsByLang: { en: { a: 'stored' } },
        segments: [
          {
            id: 'a',
            start: 0,
            end: 1,
            text: 'cats',
            text_original: 'cats',
            profile_id: 'pron-voice',
          },
        ],
      }));
      vi.mocked(apiJson)
        .mockReset()
        .mockResolvedValueOnce({ stale: [], fresh: ['a'] });
      await expect(planDubIncremental('en', undefined, language)).resolves.toEqual({
        stale: [],
        fresh: ['a'],
      });
      expect(apiJson).toHaveBeenCalledOnce();
      const [path, request] = vi.mocked(apiJson).mock.calls[0];
      expect(path).toBe('/tools/incremental');
      expect(JSON.parse(request!.body as string)).toMatchObject({
        lang: 'en',
        language,
        stored_hashes: { a: 'stored' },
      });
    } finally {
      dubSession.setState(() => previous);
    }
  },
);

it('translates the current dubbing segments with an installed local CLI agent', async () => {
  let logListener: ((event: { requestId: string; text: string }) => void) | undefined;
  const unsubscribe = vi.fn();

  const translate = vi.fn().mockImplementation(async (request) => {
    logListener?.({ requestId: 'another-request', text: 'must not appear' });
    logListener?.({ requestId: request.requestId, text: 'Translating two segments' });
    return {
      agent: 'codex',
      translations: [
        { id: 'a', text: 'Hola' },
        { id: 'b', text: 'Adiós' },
      ],
    };
  });
  Object.defineProperty(window, 'voicestudio', {
    configurable: true,
    value: {
      repair: {
        translate,
        stopTranslation: vi.fn().mockResolvedValue(undefined),
        onTranslationEvent: (callback: typeof logListener) => {
          logListener = callback;
          return unsubscribe;
        },
      },
    } as unknown as Window['voicestudio'],
  });
  vi.mocked(apiJson).mockReset();
  vi.mocked(apiJson).mockResolvedValueOnce([
    { source: 'VoiceStudio', target: 'VoiceStudio', note: '' },
  ]);
  dubSession.setState((current) => ({
    ...current,
    jobId: 'agent-job',
    phase: 'editing',
    target: 'Spanish',
    recovery: null,
    sourceLang: 'en',
    dialect: 'es-MX',
    translationInstructions: 'Warm and conversational',
    segments: [
      {
        id: 'a',
        start: 0,
        end: 1.25,
        text: 'Hello',
        text_original: 'Hello',
        qc_flagged: true,
        qcByLang: { es: { qc_flagged: true }, fr: { qc_recognized: 'Bonjour' } },
      },
      { id: 'b', start: 1.25, end: 3, text: 'Goodbye', text_original: 'Goodbye' },
    ],
  }));

  await expect(translateDubWithAgent('es', 'codex')).resolves.toBe(true);
  expect(dubSession.state.segments[0].qc_flagged).toBeUndefined();
  expect(dubSession.state.segments[0].qcByLang).toEqual({ fr: { qc_recognized: 'Bonjour' } });
  expect(unsubscribe).toHaveBeenCalledOnce();
  expect(translationActivity.state.runs.at(-1)).toMatchObject({
    status: 'complete',
    logs: 'Translating two segments',
  });

  expect(translate).toHaveBeenCalledWith(
    expect.objectContaining({
      agent: 'codex',
      purpose: 'translate',
      sourceLanguage: 'en',
      targetLanguage: 'es',
      dialect: 'es-MX',
      translationInstructions: 'Warm and conversational',
      segments: [
        expect.objectContaining({ id: 'a', sourceText: 'Hello', start: 0, end: 1.25 }),
        expect.objectContaining({ id: 'b', sourceText: 'Goodbye', start: 1.25, end: 3 }),
      ],
    }),
  );
  expect(dubSession.state).toMatchObject({ quality: 'agent', agentCli: 'codex', phase: 'editing' });
  expect(dubSession.state.segments.map((segment) => segment.text)).toEqual(['Hola', 'Adiós']);
  expect(dubSession.state.segments.map((segment) => segment.translations?.es)).toEqual([
    'Hola',
    'Adiós',
  ]);
  expect(dubSession.state.segments.map((segment) => segment.agent_generated_langs)).toEqual([
    ['es'],
    ['es'],
  ]);
  dubSession.setState((current) => ({ ...current, quality: 'fast', agentCli: undefined }));
  vi.clearAllMocks();
  delete (window as Partial<Window>).voicestudio;
});

it('retries a failed agent translation from the first unfinished line', async () => {
  let fail = true;
  const translate = vi.fn(async (request: { segments: Array<{ id: string }> }) => {
    if (fail && request.segments[0].id === 's20') throw new Error('agent stopped');
    return {
      agent: 'codex',
      translations: request.segments.map((segment) => ({
        id: segment.id,
        text: `es ${segment.id}`,
      })),
    };
  });
  Object.defineProperty(window, 'voicestudio', {
    configurable: true,
    value: {
      repair: { translate, stopTranslation: vi.fn().mockResolvedValue(undefined) },
    } as unknown as Window['voicestudio'],
  });
  vi.mocked(apiJson).mockReset();
  vi.mocked(apiJson).mockResolvedValue([]);
  dubSession.setState((current) => ({
    ...current,
    jobId: 'resume-job',
    phase: 'editing',
    target: 'Spanish',
    recovery: null,
    sourceLang: 'en',
    segments: Array.from({ length: 44 }, (_, index) => ({
      id: `s${index}`,
      start: index,
      end: index + 1,
      text: `line ${index}`,
      text_original: `line ${index}`,
    })),
  }));

  await translateDubWithAgent('es', 'codex').catch(() => false);
  expect(translationActivity.state.runs.at(-1)).toMatchObject({ status: 'failed' });
  expect(dubSession.state.segments[0].text).toBe('line 0');

  // Another language failing in between leaves these lines alone.
  await translateDubWithAgent('fr', 'codex').catch(() => false);
  // A line resized since the failure is asked again, with everything after it.
  dubSession.setState((current) => ({
    ...current,
    phase: 'editing',
    segments: current.segments.map((segment) =>
      segment.id === 's18' ? { ...segment, end: segment.end - 0.5 } : segment,
    ),
  }));
  fail = false;
  translate.mockClear();
  await translationActivity.state.runs.find((run) => run.target === 'es')!.retry!();

  // Lines 0-17 are reused; the rest are sent, reading on from line 17.
  expect(translate.mock.calls.flatMap(([request]) => request.segments.map((s) => s.id))).toEqual(
    Array.from({ length: 26 }, (_, index) => `s${index + 18}`),
  );
  expect(
    (translate.mock.calls[0][0] as { context?: Array<{ text: string }> }).context?.at(-1)?.text,
  ).toBe('es s17');
  expect(translationActivity.state.runs.at(-1)).toMatchObject({ status: 'complete', resumed: 18 });
  expect(dubSession.state.segments.map((segment) => segment.text)).toEqual(
    Array.from({ length: 44 }, (_, index) => `es s${index}`),
  );

  // A finished run leaves nothing behind: the next one starts from line one.
  dubSession.setState((current) => ({
    ...current,
    phase: 'editing',
    segments: current.segments.map((segment) => ({ ...segment, text: segment.text_original! })),
  }));
  translate.mockClear();
  await translateDubWithAgent('es', 'codex');
  expect(translate.mock.calls.map(([request]) => request.segments.length)).toEqual([20, 24]);
  dubSession.setState((current) => ({ ...current, quality: 'fast', agentCli: undefined }));
  vi.clearAllMocks();
  delete (window as Partial<Window>).voicestudio;
});

it('translates a long script in batches, reporting the lines done after each', async () => {
  const seen: Array<{ done: number; active?: { from: number; to: number } }> = [];
  const translate = vi.fn(
    async (request: {
      segments: Array<{ id: string }>;
      context?: Array<{ sourceText: string; text: string }>;
    }) => {
      const run = translationActivity.state.runs.at(-1)!;
      seen.push({ done: run.rows.filter((row) => row.text).length, active: run.active });
      return {
        agent: 'codex',
        translations: request.segments.map((segment) => ({
          id: segment.id,
          // One answer longer than the context limit must not break the next batch.
          text: segment.id === 's16' ? 'x'.repeat(10_001) : `es ${segment.id}`,
        })),
      };
    },
  );
  Object.defineProperty(window, 'voicestudio', {
    configurable: true,
    value: {
      repair: { translate, stopTranslation: vi.fn().mockResolvedValue(undefined) },
    } as unknown as Window['voicestudio'],
  });
  vi.mocked(apiJson).mockReset();
  vi.mocked(apiJson).mockResolvedValueOnce([]);
  dubSession.setState((current) => ({
    ...current,
    jobId: 'long-job',
    phase: 'editing',
    target: 'Spanish',
    recovery: null,
    sourceLang: 'en',
    segments: Array.from({ length: 44 }, (_, index) => ({
      id: `s${index}`,
      start: index,
      end: index + 1,
      text: `line ${index}`,
      text_original: `line ${index}`,
    })),
  }));

  await expect(translateDubWithAgent('es', 'codex')).resolves.toBe(true);

  expect(translate.mock.calls.map(([request]) => request.segments.length)).toEqual([20, 24]);
  expect(seen).toEqual([
    { done: 0, active: { from: 0, to: 20 } },
    { done: 20, active: { from: 20, to: 44 } },
  ]);
  // The second batch reads on from the first batch's last lines.
  expect(translate.mock.calls[0][0].context).toBeUndefined();
  expect(translate.mock.calls[1][0].context).toEqual([
    { sourceText: 'line 16', text: 'x'.repeat(10_000) },
    { sourceText: 'line 17', text: 'es s17' },
    { sourceText: 'line 18', text: 'es s18' },
    { sourceText: 'line 19', text: 'es s19' },
  ]);
  expect(dubSession.state.segments.map((segment) => segment.text)).toEqual(
    Array.from({ length: 44 }, (_, index) => (index === 16 ? 'x'.repeat(10_001) : `es s${index}`)),
  );
  expect(translationActivity.state.runs.at(-1)).toMatchObject({ status: 'complete' });
  dubSession.setState((current) => ({ ...current, quality: 'fast', agentCli: undefined }));
  vi.clearAllMocks();
  delete (window as Partial<Window>).voicestudio;
});

it('keeps timing-fit provenance for every agent-translated target language', async () => {
  const translate = vi.fn(
    async (request: { targetLanguage: string; segments: Array<{ id: string }> }) => ({
      agent: 'codex',
      translations: request.segments.map((segment) => ({
        id: segment.id,
        text: `${request.targetLanguage} line`,
      })),
    }),
  );
  Object.defineProperty(window, 'voicestudio', {
    configurable: true,
    value: {
      repair: { translate, stopTranslation: vi.fn().mockResolvedValue(undefined) },
    } as unknown as Window['voicestudio'],
  });
  vi.mocked(apiJson).mockReset().mockResolvedValue([]);
  dubSession.setState((current) => ({
    ...current,
    jobId: 'agent-batch',
    phase: 'editing',
    recovery: null,
    sourceLang: 'en',
    quality: 'fast',
    agentCli: undefined,
    segments: [{ id: 'a', start: 0, end: 2, text: 'Hello', text_original: 'Hello' }],
  }));

  await expect(
    translateDubBatchWithAgent(
      [
        { lang: 'Spanish', code: 'es' },
        { lang: 'French', code: 'fr' },
      ],
      'codex',
    ),
  ).resolves.toEqual([]);

  expect(translate).toHaveBeenCalledTimes(2);
  expect(dubSession.state.segments[0]).toMatchObject({
    text: 'Spanish line',
    translations: { es: 'Spanish line', fr: 'French line' },
    agent_generated_lang: 'es',
    agent_generated_langs: ['es', 'fr'],
  });
  setDubTarget('French', 'fr');
  expect(dubSession.state.segments[0]).toMatchObject({
    text: 'French line',
    agent_generated_lang: 'fr',
  });
  editDubSegment('a', { text: 'Manually edited' });
  expect(dubSession.state.segments[0]).toMatchObject({
    agent_generated_langs: ['es'],
  });
  expect(dubSession.state.segments[0].agent_generated_lang).toBeUndefined();
  dubSession.setState((current) => ({ ...current, quality: 'fast', agentCli: undefined }));
  vi.clearAllMocks();
  delete (window as Partial<Window>).voicestudio;
});

it('replaces spoken text from find-and-replace as one undoable edit', () => {
  dubSession.setState((current) => ({
    ...current,
    phase: 'editing',
    recovery: null,
    segments: [
      {
        id: 'a',
        start: 0,
        end: 1,
        text: 'Hello ACME',
        text_original: 'Hello ACME',
        translations: { es: 'Hola ACME' },
      },
      {
        id: 'b',
        start: 1,
        end: 2,
        text: 'Later',
        text_original: 'Later',
        translations: { es: 'Luego' },
      },
    ],
  }));
  clearDubEditHistory();
  expect(replaceDubSegmentTexts([{ id: 'a', text: 'Hello Apex' }], 'es')).toBe(1);
  expect(dubSession.state.segments[0]).toMatchObject({
    text: 'Hello Apex',
    translations: { es: 'Hello Apex' },
  });
  expect(dubSession.state.segments[1].text).toBe('Later');
  undoDubEdit();
  expect(dubSession.state.segments[0].text).toBe('Hello ACME');
  expect(dubSession.state.segments[0].translations).toEqual({ es: 'Hola ACME' });
});

it('keeps source text and other translations when find-and-replace fills a target', () => {
  dubSession.setState((current) => ({
    ...current,
    phase: 'editing',
    recovery: null,
    sourceLanguage: 'en',
    subtitleTargetLang: undefined,
    segments: [
      { id: 'a', start: 0, end: 1, text: 'Hello ACME', text_original: 'Hello ACME' },
      {
        id: 'b',
        start: 1,
        end: 2,
        text: 'Bye ACME',
        text_original: 'Bye ACME',
        translations: { fr: 'Au revoir ACME' },
      },
    ],
  }));
  clearDubEditHistory();
  expect(
    replaceDubSegmentTexts(
      [
        { id: 'a', text: 'Hello Apex' },
        { id: 'b', text: 'Bye Apex' },
      ],
      'es',
    ),
  ).toBe(2);
  expect(dubSession.state.segments[0]).toMatchObject({
    text: 'Hello Apex',
    text_original: 'Hello ACME',
    translations: { es: 'Hello Apex' },
  });
  expect(dubSession.state.segments[1]).toMatchObject({
    text: 'Bye Apex',
    text_original: 'Bye ACME',
    translations: { es: 'Bye Apex', fr: 'Au revoir ACME' },
  });
});

it('keeps find-and-replace corrections on untranslated rows as the source for translation', () => {
  dubSession.setState((current) => ({
    ...current,
    phase: 'editing',
    recovery: null,
    segments: [{ id: 'a', start: 0, end: 1, text: 'Hello ACME', text_original: 'Hello ACME' }],
  }));
  clearDubEditHistory();
  expect(replaceDubSegmentTexts([{ id: 'a', text: 'Hello Apex' }], 'es')).toBe(1);
  // Translation and target switches read text_original; it must carry the fix.
  expect(dubSession.state.segments[0]).toMatchObject({
    text: 'Hello Apex',
    text_original: 'Hello Apex',
  });
  undoDubEdit();
  expect(dubSession.state.segments[0]).toMatchObject({
    text: 'Hello ACME',
    text_original: 'Hello ACME',
  });
});

it('keeps back-to-back find-and-replace actions as separate undo steps', () => {
  dubSession.setState((current) => ({
    ...current,
    phase: 'editing',
    recovery: null,
    segments: [
      { id: 'a', start: 0, end: 1, text: 'ACME one', text_original: 'ACME one' },
      { id: 'b', start: 1, end: 2, text: 'ACME two', text_original: 'ACME two' },
    ],
  }));
  clearDubEditHistory();
  expect(replaceDubSegmentTexts([{ id: 'a', text: 'Apex one' }])).toBe(1);
  expect(replaceDubSegmentTexts([{ id: 'b', text: 'Apex two' }])).toBe(1);
  undoDubEdit();
  expect(dubSession.state.segments.map((segment) => segment.text)).toEqual([
    'Apex one',
    'ACME two',
  ]);
  undoDubEdit();
  expect(dubSession.state.segments.map((segment) => segment.text)).toEqual([
    'ACME one',
    'ACME two',
  ]);
});

it('supports reversible insert, delete, merge, and split edits without losing speaker attribution', () => {
  const original = [
    {
      id: 'a',
      start: 0,
      end: 1,
      text: 'Hello',
      text_original: 'Hello',
      speaker_id: 'SPEAKER_00',
      profile_id: 'voice-a',
      translations: { es: 'Hola' },
    },
    {
      id: 'b',
      start: 2,
      end: 3,
      text: 'world',
      text_original: 'world',
      speaker_id: 'SPEAKER_01',
      profile_id: 'voice-b',
      translations: { es: 'mundo' },
    },
  ];
  dubSession.setState((current) => ({
    ...current,
    phase: 'editing',
    recovery: null,
    segments: original,
  }));
  clearDubEditHistory();

  insertDubSegment('a');
  expect(dubSession.state.segments).toHaveLength(3);
  expect(dubSession.state.segments[1]).toMatchObject({
    id: 'a_new',
    start: 1,
    end: 2,
    text: '',
    speaker_id: 'SPEAKER_00',
    profile_id: 'voice-a',
  });
  undoDubEdit();
  expect(dubSession.state.segments).toEqual(original);
  redoDubEdit();
  expect(dubSession.state.segments).toHaveLength(3);
  deleteDubSegment('a_new');
  expect(dubSession.state.segments).toEqual(original);

  mergeDubSegment('a', 'next');
  expect(dubSession.state.segments).toHaveLength(1);
  expect(dubSession.state.segments[0]).toMatchObject({
    id: 'a',
    text: 'Hello world',
    text_original: 'Hello world',
    start: 0,
    end: 3,
    translations: { es: 'Hola mundo' },
  });
  splitDubSegment('a', 6);
  expect(dubSession.state.segments).toMatchObject([
    { id: 'a_a', text: 'Hello', speaker_id: 'SPEAKER_00', profile_id: 'voice-a' },
    { id: 'a_b', text: 'world', speaker_id: 'SPEAKER_01', profile_id: 'voice-b' },
  ]);
  undoDubEdit();
  expect(dubSession.state.segments).toHaveLength(1);
  moveResizeDubSegment('a', { start: 0, end: 1.5 });
  expect(dubSession.state.segments[0]).toMatchObject({ end: 1.5, speed: 2 });
  undoDubEdit();
  expect(dubSession.state.segments[0]).toMatchObject({ end: 3 });
  editDubSegment('a', { profile_id: 'voice-new' });
  splitDubSegment('a', 6);
  expect(dubSession.state.segments.map((segment) => segment.profile_id)).toEqual([
    'voice-new',
    'voice-new',
  ]);
});

it('moves lines to another or a new speaker and follows that speaker voice (#3515)', () => {
  const original = [
    {
      id: 'a',
      start: 0,
      end: 1,
      text: 'Hi',
      text_original: 'Hi',
      speaker_id: 'Speaker 1',
      profile_id: 'auto:speaker_1',
    },
    {
      id: 'b',
      start: 1,
      end: 2,
      text: 'Hey',
      text_original: 'Hey',
      speaker_id: 'Speaker 1',
      profile_id: 'auto:speaker_1',
    },
    {
      id: 'c',
      start: 2,
      end: 3,
      text: 'Yo',
      text_original: 'Yo',
      speaker_id: 'Speaker 2',
      profile_id: 'voice-two',
    },
    {
      id: 'd',
      start: 3,
      end: 4,
      text: 'Mine',
      text_original: 'Mine',
      speaker_id: 'Speaker 1',
      profile_id: 'picked',
    },
  ];
  dubSession.setState((current) => ({
    ...current,
    phase: 'editing',
    recovery: null,
    segments: original,
  }));
  clearDubEditHistory();

  setDubSegmentsSpeaker(new Set(['b', 'd']), 'Speaker 2');
  expect(dubSession.state.segments.map((s) => [s.speaker_id, s.profile_id])).toEqual([
    ['Speaker 1', 'auto:speaker_1'],
    ['Speaker 2', 'voice-two'],
    ['Speaker 2', 'voice-two'],
    // An explicitly picked line voice is kept.
    ['Speaker 2', 'picked'],
  ]);
  undoDubEdit();
  expect(dubSession.state.segments).toEqual(original);

  // Moving a whole speaker keeps following cast voices, not freezing the old one.
  setDubSegmentsSpeaker(new Set(['a', 'b']), 'Speaker 2');
  expect(dubSession.state.segments.slice(0, 2).map((s) => s.profile_id)).toEqual([
    'voice-two',
    'voice-two',
  ]);
  undoDubEdit();

  expect(nextDubSpeakerId(original)).toBe('Speaker 3');
  setDubSegmentsSpeaker(new Set(['a']), nextDubSpeakerId(original));
  expect(dubSession.state.segments[0]).toMatchObject({ speaker_id: 'Speaker 3' });
  // A new speaker has no voice yet: the line falls back to the default voice
  // instead of keeping the old speaker's clone.
  expect(dubSession.state.segments[0].profile_id).toBeUndefined();
});

it('coalesces a burst of transcript typing into one undo step', () => {
  dubSession.setState((current) => ({
    ...current,
    phase: 'editing',
    recovery: null,
    segments: [{ id: 'typed', start: 0, end: 1, text: '', text_original: '' }],
  }));
  clearDubEditHistory();

  editDubSegment('typed', { text: 'H' }, { historyGroup: 'text:typed' });
  editDubSegment('typed', { text: 'He' }, { historyGroup: 'text:typed' });
  editDubSegment('typed', { text: 'Hello' }, { historyGroup: 'text:typed' });
  expect(dubSession.state.segments[0].text).toBe('Hello');

  undoDubEdit();
  expect(dubSession.state.segments[0].text).toBe('');
  redoDubEdit();
  expect(dubSession.state.segments[0].text).toBe('Hello');
});

it('waits for preparation before transcription and preserves speaker bindings for generation', async () => {
  vi.mocked(apiJson).mockResolvedValueOnce({ job_id: 'job', task_id: 'prep' });
  vi.mocked(consumeTaskStream)
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'ready', duration: 6 });
    })
    .mockImplementationOnce(async (_path, emit) => {
      emit({
        type: 'final',
        source_lang: 'en',
        segments: [{ id: 1, start: 0, end: 2, text: 'Hello', speaker_id: 'SPEAKER_00' }],
        cast_sources: { SPEAKER_00: {} },
      });
      emit({ type: 'done' });
    });
  await uploadDub(new File(['audio'], 'voice.wav', { type: 'audio/wav' }));
  expect(dubSession.state.phase).toBe('editing');
  expect(dubSession.state.duration).toBe(6);
  expect(dubSession.state.segments[0]).toMatchObject({
    id: '1',
    text_original: 'Hello',
    profile_id: 'auto:speaker00',
  });
  expect(vi.mocked(consumeTaskStream).mock.calls.map((call) => call[0])).toEqual([
    '/tasks/stream/prep',
    '/dub/transcribe-stream/job',
  ]);
  vi.mocked(apiJson).mockResolvedValueOnce({ task_id: 'generate' });
  vi.mocked(consumeTaskStream).mockImplementationOnce(async (_path, emit) => {
    emit({ type: 'done', tracks: ['es'] });
  });
  await generateDub('Spanish', 'es');
  expect(dubSession.state.phase).toBe('done');
  expect(
    JSON.parse(vi.mocked(apiJson).mock.calls[1][1]!.body as string).segments[0].profile_id,
  ).toBe('auto:speaker00');
});
it.each([
  { event: { segment: 0 }, expectedId: 'first' },
  { event: { segment: 1 }, expectedId: 'second' },
  { event: { segment: 1, segment_id: 'first' }, expectedId: 'first' },
  { event: { segment: 2 }, expectedId: undefined },
  { event: { segment: -1 }, expectedId: undefined },
  {
    event: { segment: 1, error_code: 'dub_timing_overflow', speech_saved: 1 },
    expectedId: 'second',
  },
])('locates missing speech in the submitted transcript ($event)', async ({ event, expectedId }) => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'missing-speech',
    phase: 'editing',
    segments: [
      { id: 'first', start: 0, end: 1, text: 'First', text_original: 'First' },
      { id: 'second', start: 1, end: 2, text: 'Second', text_original: 'Second' },
    ],
  }));
  vi.mocked(apiJson).mockResolvedValueOnce({ task_id: 'failed' });
  vi.mocked(consumeTaskStream).mockImplementationOnce(async (_path, emit) => {
    emit({
      type: 'error',
      error_code: 'dub_speech_missing',
      error: 'Could not read speech',
      ...event,
    });
  });

  await expect(generateDub('Spanish', 'es')).resolves.toBe(false);
  expect(dubSession.state.event?.segment_id).toBe(expectedId);
  if ('speech_saved' in event) expect(dubSession.state.event?.speech_saved).toBe(1);
  expect(dubSession.state.recovery).toBeNull();
  expect(dubSession.state.phase).toBe('editing');
});

it('a dropped preparation stream never advances to transcription or done', async () => {
  vi.mocked(consumeTaskStream).mockClear().mockRejectedValueOnce(new IncompleteTaskStreamError());
  vi.mocked(apiJson).mockResolvedValueOnce({ job_id: 'job2', task_id: 'prep2' });
  await uploadDub(new File(['audio'], 'voice.wav', { type: 'audio/wav' }));
  expect(dubSession.state.phase).toBe('idle');
  expect(dubSession.state.error).toContain('without a terminal event');
  expect(consumeTaskStream).toHaveBeenCalledOnce();
  expect(dubSession.state.recovery).toBe('preparing');
  vi.mocked(apiJson).mockClear();
  await uploadDub(new File(['other'], 'other.wav', { type: 'audio/wav' }));
  expect(apiJson).not.toHaveBeenCalled();
});

it.each(['preparing', 'generating'] as const)(
  'a resumed %s task the backend lost to a restart ends instead of reattaching (#4463)',
  async (recovery) => {
    const interrupted = 'Job was interrupted by a server restart.';
    dubSession.setState((current) => ({
      ...current,
      jobId: 'lost-job',
      taskId: 'lost-task',
      phase: 'idle',
      recovery,
      error: null,
      segments: [],
    }));
    vi.mocked(apiJson)
      .mockReset()
      .mockResolvedValueOnce({ id: 'lost-task', status: 'failed', error: interrupted })
      .mockResolvedValueOnce({ id: 'lost-task', status: 'failed', error: interrupted });
    vi.mocked(consumeTaskStream).mockClear().mockRejectedValueOnce(new IncompleteTaskStreamError());
    await resumeDub();
    expect(vi.mocked(apiJson).mock.calls.map((call) => call[0])).toEqual([
      '/jobs/lost-task',
      '/jobs/lost-task',
    ]);
    expect(dubSession.state).toMatchObject({
      recovery: null,
      taskId: null,
      phase: 'idle',
      error: interrupted,
    });
    // The way out is open again: a new source reaches the backend.
    vi.mocked(apiJson).mockReset().mockRejectedValueOnce(new Error('fixture upload stop'));
    await uploadDub(new File(['audio'], 'next.wav', { type: 'audio/wav' }));
    expect(apiJson).toHaveBeenCalled();
  },
);

it('a resumed task the backend cancelled while the stream was lost is no longer offered', async () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'gone-job',
    taskId: 'gone-task',
    phase: 'idle',
    recovery: 'preparing',
    error: null,
  }));
  vi.mocked(apiJson)
    .mockReset()
    .mockResolvedValueOnce({ status: 'running' })
    .mockResolvedValueOnce({ status: 'cancelled' });
  vi.mocked(consumeTaskStream).mockClear().mockRejectedValueOnce(new IncompleteTaskStreamError());
  await resumeDub();
  expect(dubSession.state).toMatchObject({ recovery: null, taskId: null });
});

it.each([
  ['gone', new ApiError(404, 'No such job'), null],
  ['unreachable', new TypeError('Failed to fetch'), 'preparing'],
] as const)(
  'an incomplete replay whose job record is %s keeps the stream error',
  async (_label, recordError, recovery) => {
    dubSession.setState((current) => ({
      ...current,
      jobId: 'unknown-job',
      taskId: 'unknown-task',
      phase: 'idle',
      recovery: 'preparing',
      error: null,
    }));
    vi.mocked(apiJson)
      .mockReset()
      .mockResolvedValueOnce({ status: 'running' })
      .mockRejectedValueOnce(recordError);
    vi.mocked(consumeTaskStream).mockClear().mockRejectedValueOnce(new IncompleteTaskStreamError());
    await resumeDub();
    expect(dubSession.state.recovery).toBe(recovery);
    expect(dubSession.state.error).toContain('without a terminal event');
  },
);

it('an incomplete replay of a task that may still be running stays resumable', async () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'busy-job',
    taskId: 'busy-task',
    phase: 'idle',
    recovery: 'preparing',
    error: null,
  }));
  vi.mocked(apiJson)
    .mockReset()
    .mockResolvedValueOnce({ status: 'running' })
    .mockResolvedValueOnce({ status: 'running' });
  vi.mocked(consumeTaskStream).mockClear().mockRejectedValueOnce(new IncompleteTaskStreamError());
  await resumeDub();
  expect(dubSession.state).toMatchObject({ recovery: 'preparing', taskId: 'busy-task' });
  expect(dubSession.state.error).toContain('without a terminal event');
});

it('resumes the existing generation task instead of generating duplicate audio', async () => {
  vi.mocked(apiJson).mockClear().mockResolvedValueOnce({ status: 'done' });
  vi.mocked(consumeTaskStream)
    .mockClear()
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'done', tracks: ['fr'] });
    });
  dubSession.setState((current) => ({
    ...current,
    jobId: 'original-job',
    taskId: 'existing-task',
    phase: 'editing',
    recovery: 'generating',
  }));
  await resumeDub();
  expect(apiJson).toHaveBeenCalledExactlyOnceWith(
    '/jobs/existing-task',
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
  expect(consumeTaskStream).toHaveBeenCalledWith(
    '/tasks/stream/existing-task',
    expect.any(Function),
    expect.any(AbortSignal),
  );
  expect(dubSession.state).toMatchObject({ phase: 'done', tracks: ['fr'], recovery: null });
});

it('drops QC marks measured on the previous track when a generation completes', async () => {
  vi.mocked(apiJson).mockClear().mockResolvedValueOnce({ status: 'done' });
  vi.mocked(consumeTaskStream)
    .mockClear()
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'done', tracks: ['fr'], sync_scores: [1] });
    });
  dubSession.setState((current) => ({
    ...current,
    jobId: 'qc-job',
    taskId: 'qc-task',
    phase: 'editing',
    recovery: 'generating',
    segments: [
      {
        id: '1',
        start: 0,
        end: 2,
        text: 'Bonjour',
        text_original: 'Hello',
        qc_drift: 0.9,
        qc_flagged: true,
        qc_recognized: 'Bonsoir',
        qc_measured_start: 0.2,
        qc_measured_end: 1.7,
      },
    ],
  }));
  await resumeDub();
  const [segment] = dubSession.state.segments;
  expect(segment).toMatchObject({ id: '1', text: 'Bonjour', sync_ratio: 1 });
  for (const field of [
    'qc_drift',
    'qc_flagged',
    'qc_recognized',
    'qc_measured_start',
    'qc_measured_end',
  ])
    expect(segment).not.toHaveProperty(field);
});

it('preserves a disconnected generation and blocks edits and duplicate generation', async () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'job',
    recovery: null,
    segments: [{ id: '1', start: 0, end: 2, text: 'Hello', text_original: 'Hello' }],
  }));
  vi.mocked(apiJson).mockClear().mockResolvedValueOnce({ task_id: 'running' });
  vi.mocked(consumeTaskStream).mockRejectedValueOnce(new IncompleteTaskStreamError());
  await generateDub('Spanish', 'es');
  expect(dubSession.state).toMatchObject({ recovery: 'generating', taskId: 'running' });
  editDubSegment('1', { text: 'Changed' });
  await generateDub('French', 'fr');
  expect(dubSession.state.segments[0].text).toBe('Hello');
  expect(apiJson).toHaveBeenCalledTimes(1);
});
it('a terminal backend failure releases recovery instead of trapping the draft', async () => {
  diagnosticGrant.active = true;
  diagnosticCapture.mockClear();
  dubSession.setState((current) => ({
    ...current,
    jobId: 'diagnostic-job',
    taskId: 'diagnostic-task',
    recovery: 'generating',
    phase: 'editing',
    segments: [{ id: '1', start: 0, end: 2, text: 'Hello', text_original: 'Hello' }],
  }));
  vi.mocked(apiJson)
    .mockResolvedValueOnce({ status: 'error' })
    .mockResolvedValueOnce({
      job: { id: 'diagnostic-task', status: 'error', created_at: 1, updated_at: 2 },
      events: [],
      event_watermark: { seq: 1, created_at: 2 },
    });
  vi.mocked(consumeTaskStream).mockImplementationOnce(async (_path, emit) => {
    emit({ type: 'error', reason: 'fixture failure' });
  });
  await resumeDub();
  expect(dubSession.state).toMatchObject({
    recovery: null,
    taskId: null,
    phase: 'editing',
    error: 'fixture failure',
  });
  expect(diagnosticCapture).not.toHaveBeenCalled();
  expect(preparedCapture).not.toHaveBeenCalled();
});

it('does not capture a backend-cancelled dub task as a diagnostic failure', async () => {
  diagnosticGrant.active = true;
  diagnosticCapture.mockClear();
  dubSession.setState((current) => ({
    ...current,
    jobId: 'cancelled-job',
    taskId: 'cancelled-task',
    recovery: 'generating',
    phase: 'editing',
  }));
  vi.mocked(apiJson)
    .mockResolvedValueOnce({ status: 'cancelled' })
    .mockResolvedValueOnce({
      job: { id: 'cancelled-task', status: 'cancelled', created_at: 1, updated_at: 2 },
      events: [],
      event_watermark: { seq: 1, created_at: 2 },
    });
  vi.mocked(consumeTaskStream).mockImplementationOnce(async (_path, emit) => {
    emit({ type: 'cancelled' });
  });
  await resumeDub();
  expect(diagnosticCapture).not.toHaveBeenCalled();
  expect(preparedCapture).not.toHaveBeenCalled();
});

it('reports a fresh submitted terminal failure under the same active diagnostic grant', async () => {
  diagnosticGrant.active = true;
  dubSession.setState((current) => ({
    ...current,
    jobId: 'fresh-job',
    taskId: null,
    recovery: null,
    phase: 'editing',
    segments: [{ id: '1', start: 0, end: 2, text: 'Hello', text_original: 'Hello' }],
  }));
  vi.mocked(apiJson).mockReset().mockResolvedValueOnce({ task_id: 'fresh-task' });
  vi.mocked(consumeTaskStream).mockImplementationOnce(async (_path, emit) => {
    emit({ type: 'error', reason: 'fixture failure' });
  });
  await generateDub('English', 'en');
  await vi.waitFor(() => expect(preparedCapture).toHaveBeenCalledOnce());
  expect(preparedCapture.mock.calls[0][0]).toMatchObject({
    input: { category: 'generation_failed', stage: 'dub' },
    observation: diagnosticGrant.observation,
  });
  expect(diagnosticCapture).not.toHaveBeenCalled();
});

it('imports SRT using server-matched voice references and invalidates stale tracks', async () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'job',
    recovery: null,
    tracks: ['es'],
    segments: [{ id: '1', start: 0, end: 2, text: 'Old', text_original: 'Old' }],
  }));
  vi.mocked(apiJson)
    .mockClear()
    .mockResolvedValueOnce({
      segments: [{ id: 0, start: 1, end: 3, text: 'Subtitle', profile_id: 'matched-reference' }],
      stats: { imported: 1, skipped_malformed: 2 },
    });
  await importDubSubtitles(new File(['subtitle'], 'captions.srt'));
  expect(apiJson).toHaveBeenCalledWith(
    '/dub/import-srt/job',
    expect.objectContaining({ method: 'POST', body: expect.any(FormData) }),
  );
  expect(dubSession.state).toMatchObject({
    phase: 'editing',
    tracks: [],
    segments: [
      { id: '0', start: 1, end: 3, text_original: 'Subtitle', profile_id: 'matched-reference' },
    ],
    subtitleImport: { file: 'captions.srt', stats: { imported: 1, skipped_malformed: 2 } },
  });
});
it('keeps edited segments when subtitle import fails and blocks import during recovery', async () => {
  const segments = dubSession.state.segments;
  vi.mocked(apiJson).mockClear().mockRejectedValueOnce(new Error('Invalid subtitle'));
  await importDubSubtitles(new File(['bad'], 'bad.srt'));
  expect(dubSession.state.segments).toBe(segments);
  expect(dubSession.state.error).toBe('Invalid subtitle');
  dubSession.setState((current) => ({ ...current, recovery: 'generating' }));
  await importDubSubtitles(new File(['other'], 'other.srt'));
  expect(apiJson).toHaveBeenCalledTimes(1);
});

it('validates URL schemes without network calls and waits for preparation before ASR', async () => {
  dubSession.setState((current) => ({ ...current, recovery: null }));
  vi.mocked(apiJson).mockClear();
  expect(isDubUrl('file:///private/movie.mp4')).toBe(false);
  expect(isDubUrl('javascript:alert(1)')).toBe(false);
  await ingestDubUrl('invalid');
  expect(apiJson).not.toHaveBeenCalled();
  vi.mocked(apiJson).mockResolvedValueOnce({ job_id: 'remote', task_id: 'prep-remote' });
  vi.mocked(consumeTaskStream)
    .mockClear()
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'ready' });
    })
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'final', segments: [{ id: 0, start: 0, end: 1, text: 'Remote' }] });
      emit({ type: 'done' });
    });
  await ingestDubUrl(' https://example.com/movie.mp4 ');
  expect(JSON.parse(vi.mocked(apiJson).mock.calls[0][1]!.body as string)).toMatchObject({
    url: 'https://example.com/movie.mp4',
  });
  expect(vi.mocked(consumeTaskStream).mock.calls.map((call) => call[0])).toEqual([
    '/tasks/stream/prep-remote',
    '/dub/transcribe-stream/remote',
  ]);
  expect(dubSession.state).toMatchObject({
    phase: 'editing',
    inputType: 'video',
    segments: [{ text: 'Remote' }],
  });
});

it('retries interrupted ASR against prepared media without uploading or preparing again', async () => {
  dubSession.setState((current) => ({ ...current, recovery: null, phase: 'idle' }));
  vi.mocked(apiJson).mockClear().mockResolvedValueOnce({ job_id: 'prepared', task_id: 'prep' });
  vi.mocked(consumeTaskStream)
    .mockClear()
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'ready' });
    })
    .mockRejectedValueOnce(new IncompleteTaskStreamError());
  await uploadDub(new File(['audio'], 'voice.wav', { type: 'audio/wav' }));
  expect(dubSession.state).toMatchObject({
    jobId: 'prepared',
    phase: 'idle',
    recovery: 'transcribing',
    taskId: null,
  });
  await uploadDub(new File(['other'], 'other.wav'));
  expect(apiJson).toHaveBeenCalledTimes(1);
  vi.mocked(apiJson).mockClear();
  vi.mocked(consumeTaskStream)
    .mockClear()
    .mockImplementationOnce(async (_path, emit) => {
      emit({
        type: 'final',
        segments: [{ id: '1', start: 0, end: 1, text: 'Recovered' }],
        source_lang: 'en',
      });
      emit({ type: 'done' });
    });
  await resumeDub();
  expect(apiJson).not.toHaveBeenCalled();
  expect(consumeTaskStream).toHaveBeenCalledExactlyOnceWith(
    '/dub/transcribe-stream/prepared',
    expect.any(Function),
    expect.any(AbortSignal),
  );
  expect(dubSession.state).toMatchObject({
    recovery: null,
    phase: 'editing',
    segments: [{ text: 'Recovered' }],
  });
});

it('passes explicit source language and speaker hints to file and URL analysis', async () => {
  dubSession.setState((current) => ({ ...current, phase: 'idle', recovery: null }));
  setDubProduction({ sourceLanguage: 'fr', numSpeakers: 2 });
  for (const upload of [true, false]) {
    vi.mocked(apiJson).mockClear().mockResolvedValueOnce({ job_id: 'hints', task_id: 'prep' });
    vi.mocked(consumeTaskStream)
      .mockClear()
      .mockImplementation(async (path, emit) => {
        if (path.startsWith('/tasks')) emit({ type: 'ready' });
        else {
          emit({ type: 'final', segments: [], source_lang: 'fr' });
          emit({ type: 'done' });
        }
      });
    if (upload) await uploadDub(new File(['audio'], 'french.wav', { type: 'audio/wav' }));
    else await ingestDubUrl('https://example.com/french.mp4');
    const body = vi.mocked(apiJson).mock.calls[0][1]!.body;
    expect(
      upload ? (body as FormData).get('source_lang') : JSON.parse(body as string).source_lang,
    ).toBe('fr');
    expect(consumeTaskStream).toHaveBeenLastCalledWith(
      '/dub/transcribe-stream/hints?num_speakers=2',
      expect.any(Function),
      expect.any(AbortSignal),
    );
  }
});

it('uses saved Smart Fit overrides only for Smart Fit generation', async () => {
  for (const strategy of ['smart_fit', 'strict_slot'] as const) {
    dubSession.setState((current) => ({
      ...current,
      jobId: 'fit',
      phase: 'editing',
      recovery: null,
      timingStrategy: strategy,
      fitOptions: { allow_video_retime: false, audio_rate_cap: 1.3 },
      segments: [
        {
          id: '1',
          start: 0,
          end: 1,
          text: 'Test',
          text_original: 'Test',
          gain: 0,
          speed: 1.2,
          direction: 'whispered',
        },
      ],
    }));
    vi.mocked(apiJson).mockClear().mockResolvedValueOnce({ task_id: 'fit-task' });
    vi.mocked(consumeTaskStream).mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'done', tracks: ['en'] });
    });
    await generateDub('English', 'en');
    const request = JSON.parse(vi.mocked(apiJson).mock.calls[0][1]!.body as string);
    expect(request.segments[0]).toMatchObject({ gain: 0, speed: 1.2, direction: 'whispered' });
    expect(request.fit_options).toEqual(
      strategy === 'smart_fit' ? { allow_video_retime: false, audio_rate_cap: 1.3 } : undefined,
    );
  }
});

it('sets and clears Smart Fit speed limits, keeping the rest of the overrides', () => {
  dubSession.setState((current) => ({
    ...current,
    phase: 'editing',
    recovery: null,
    fitOptions: { allow_video_retime: false },
  }));
  setDubFitOptions({ min_audio_rate: 0.7 });
  setDubFitOptions({ audio_rate_cap: 1.3 });
  expect(dubSession.state.fitOptions).toEqual({
    allow_video_retime: false,
    min_audio_rate: 0.7,
    audio_rate_cap: 1.3,
  });
  setDubFitOptions({ min_audio_rate: undefined, audio_rate_cap: undefined });
  expect(dubSession.state.fitOptions).toEqual({ allow_video_retime: false });
});

it('keeps a saved file path in memory, never in the draft', () => {
  dubSession.setState((current) => ({ ...current, jobId: 'job-path', speed: 1.05 }));
  recordDubSavedFile(dubSession.state, '/Users/someone/Movies/dub.wav');
  expect(dubSession.state.lastExport?.path).toBe('/Users/someone/Movies/dub.wav');
  flushDubDraft();
  const draft = localStorage.getItem('voicestudio.dub.session.v1') ?? '';
  expect(draft).toContain('job-path');
  expect(draft).not.toContain('/Users/someone');
});

it.each([false, true])(
  'asks for exactly the same dub after a crash, so finished lines are reused (reload: %s)',
  async (reload) => {
    // The backend reuses a finished line only when every setting for it is
    // identical, and only for a whole dub, never for chosen lines.
    const prior = dubSession.state;
    const bodies: unknown[] = [];
    try {
      dubSession.setState((current) => ({
        ...current,
        jobId: 'crashed-job',
        taskId: null,
        phase: 'editing',
        recovery: null,
        error: null,
        quality: 'fast',
        target: 'Spanish',
        timingStrategy: 'smart_fit',
        fitOptions: {
          audio_rate_cap: 1.3,
          min_audio_rate: 0.9,
          max_audio_only_rate: 1.1,
          video_slow_cap: 1.5,
          gap_guard_s: 0.1,
          allow_video_retime: false,
        },
        voiceMatch: 'consistent',
        verifySpeech: true,
        steps: 12,
        guidance: 2.5,
        speed: 1.1,
        instruct: 'warm',
        segments: [
          {
            id: 'a',
            start: 0,
            end: 1.25,
            text: 'Hola',
            text_original: 'Hello',
            translations: { es: 'Hola' },
            speaker_id: 'Speaker 1',
            profile_id: 'auto:Speaker 1',
            speed: 1.05,
            gain: 0.8,
            direction: 'calm',
          },
          { id: 'b', start: 1.25, end: 2, text: 'Adiós ', text_original: 'Bye' },
        ] as never,
      }));
      vi.mocked(apiJson)
        .mockReset()
        .mockImplementation(async (url, init) => {
          if (String(url).startsWith('/dub/generate/')) {
            bodies.push(JSON.parse(String(init?.body)));
            return { task_id: 'crashed-task' };
          }
          return { id: 'crashed-task', status: 'failed', error: 'Interrupted by a restart.' };
        });
      vi.mocked(consumeTaskStream).mockImplementation(async (_id, onEvent) => {
        (onEvent as (event: unknown) => void)({
          type: 'progress',
          current: 1,
          total: 2,
          text: 'Hola',
        });
        throw new IncompleteTaskStreamError();
      });

      await generateDub('Spanish', 'es');
      expect(dubSession.state.recovery).toBe('generating');
      if (reload) {
        flushDubDraft();
        const restored = restoreDubDraft(localStorage.getItem(DUB_DRAFT_KEY), prior);
        dubSession.setState(() => restored);
      }
      await resumeDub();
      expect(dubSession.state).toMatchObject({ recovery: null, phase: 'editing' });
      await generateDub('Spanish', 'es');

      expect(bodies).toHaveLength(2);
      expect(bodies[1]).toEqual(bodies[0]);
      expect(bodies[1]).toMatchObject({ regen_only: null, preview: false });
    } finally {
      dubSession.setState(() => prior);
      vi.mocked(consumeTaskStream).mockReset();
      vi.mocked(apiJson).mockReset();
    }
  },
);

it('does not recreate a cleared draft from a pending write or pagehide', async () => {
  localStorage.setItem('voicestudio.dub.session.v1', 'old');
  dubSession.setState((current) => ({ ...current, speed: 1.1 }));
  clearDubDraftForReset();
  window.dispatchEvent(new Event('pagehide'));
  await new Promise((resolve) => setTimeout(resolve, 300));
  expect(localStorage.getItem('voicestudio.dub.session.v1')).toBeNull();
});

it('does not generate-ready an Agent Fit translation that fell back without an LLM', async () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'agent-fit',
    phase: 'editing',
    target: 'Spanish',
    recovery: null,
    quality: 'agent',
    translationFallback: false,
    segments: [
      {
        id: '1',
        start: 0,
        end: 2,
        text: 'Hello',
        text_original: 'Hello',
        qc_flagged: true,
        qcByLang: { es: { qc_flagged: true }, fr: { qc_recognized: 'Bonjour' } },
      },
    ],
  }));
  vi.mocked(apiJson)
    .mockClear()
    .mockResolvedValueOnce([])
    .mockResolvedValueOnce({
      cinematic_skipped: 'no-llm-configured',
      translated: [{ id: '1', text: 'Hola' }],
    });

  await expect(translateDub('es', 'google')).resolves.toBe(false);
  expect(dubSession.state.segments[0].qc_flagged).toBeUndefined();
  expect(dubSession.state.segments[0].qcByLang).toEqual({ fr: { qc_recognized: 'Bonjour' } });
  expect(dubSession.state).toMatchObject({
    phase: 'editing',
    quality: 'agent',
    translationFallback: true,
    segments: [{ text: 'Hola', agent_generated_lang: undefined }],
  });
});

it('offers no Retry for a translation blocked on the missing source language (#4347)', async () => {
  const { ApiError } = await import('@/lib/api/client');
  dubSession.setState((current) => ({
    ...current,
    jobId: 'no-source',
    phase: 'editing',
    recovery: null,
    segments: [{ id: '1', start: 0, end: 2, text: 'Hello', text_original: 'Hello' }],
  }));
  vi.mocked(apiJson)
    .mockClear()
    .mockResolvedValueOnce([])
    .mockRejectedValueOnce(new ApiError(400, 'raw', { code: 'source_language_required' }));

  await expect(translateDub('pt', 'argos')).resolves.toBe(false);
  expect(translationActivity.state.runs.at(-1)).toMatchObject({
    status: 'failed',
    retry: undefined,
  });
});

it('stops Agent Fit when the slot-fitting provider disappears mid-run', async () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'agent-fit-provider-loss',
    phase: 'editing',
    recovery: null,
    quality: 'agent',
    segments: [
      {
        id: '1',
        start: 0,
        end: 2,
        text: 'Una traducción larga',
        text_original: 'A long translation',
        agent_generated_lang: 'es',
      },
    ],
  }));
  vi.mocked(apiJson)
    .mockClear()
    .mockResolvedValueOnce({ task_id: 'agent-render' })
    .mockResolvedValueOnce({
      segments: [
        {
          id: '1',
          text: 'Una traducción larga',
          changed: false,
          error: 'fit-provider-failed',
        },
      ],
    });
  vi.mocked(consumeTaskStream)
    .mockClear()
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'done', tracks: ['es'], sync_scores: [1.25] });
    });

  await expect(generateDub('Spanish', 'es')).resolves.toBe(false);
  expect(apiJson).toHaveBeenCalledTimes(2);
  expect(dubSession.state).toMatchObject({
    phase: 'editing',
    error: DUB_AGENT_UNAVAILABLE,
    tracks: ['es'],
  });
});

it('echoes an imported cue only while no paste or edit has replaced its words (#2295)', async () => {
  const source = { id: 'imp:0', text: 'Hello', cue: '<i>Hello</i>' };
  const reset = () =>
    dubSession.setState((current) => ({
      ...current,
      jobId: 'cue',
      phase: 'editing',
      recovery: null,
      timingStrategy: 'strict_slot',
      segments: [
        {
          id: '0',
          start: 0,
          end: 1,
          text: 'Hello',
          text_original: 'Hello',
          srt_source: source,
          cue_source_id: 'imp:0',
        },
      ],
    }));
  const generatedCueId = async () => {
    vi.mocked(apiJson).mockClear().mockResolvedValueOnce({ task_id: 'cue-task' });
    vi.mocked(consumeTaskStream).mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'done', tracks: ['en'] });
    });
    await generateDub('English', 'en');
    const body = JSON.parse(vi.mocked(apiJson).mock.calls[0][1]!.body as string);
    return body.segments[0].cue_source_id;
  };

  reset();
  expect(await generatedCueId()).toBe('imp:0');

  // A pasted translation that reads exactly like the import is still not it.
  reset();
  applyDubTranslationRows('en', [
    { id: '0', index: 0, start: 0, end: 1, before: 'Hello', after: 'Hello', matched: true },
  ]);
  expect(dubSession.state.segments[0].cue_source_id).toBeUndefined();
  expect(await generatedCueId()).toBeUndefined();

  // Editing away and back never revives it.
  reset();
  editDubSegment('0', { text: 'Bye' });
  editDubSegment('0', { text: 'Hello' });
  expect(await generatedCueId()).toBeUndefined();

  // Switching to a translation and back to the untouched original restores it.
  reset();
  dubSession.setState((current) => ({
    ...current,
    segments: current.segments.map((segment) => ({ ...segment, translations: { es: 'Hola' } })),
  }));
  setDubTarget('Spanish', 'es');
  expect(dubSession.state.segments[0].cue_source_id).toBeUndefined();
  setDubTarget('English', 'en');
  expect(dubSession.state.segments[0].text).toBe('Hello');
  expect(await generatedCueId()).toBe('imp:0');

  reset();
  editDubSegment('0', { text: 'Bye' });
  restoreDubSegments();
  expect(dubSession.state.segments[0].text).toBe('Hello');
  expect(await generatedCueId()).toBe('imp:0');
  // Restore Original also revives a row already edited back to the original.
  reset();
  editDubSegment('0', { text: 'Bye' });
  editDubSegment('0', { text: 'Hello' });
  expect(await generatedCueId()).toBeUndefined();
  restoreDubSegments();
  expect(await generatedCueId()).toBe('imp:0');
});

it('resetDubSession drops the loaded source but keeps production preferences', () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'remove-me',
    filename: 'clip.mp4',
    phase: 'done',
    segments: [
      {
        id: '0',
        start: 0,
        end: 1,
        text: 'Hello',
        text_original: 'Hello',
        translations: {},
      },
    ],
    error: 'boom',
    target: 'French',
    quality: 'cinematic',
  }));
  resetDubSession();
  expect(dubSession.state.jobId).toBeNull();
  expect(dubSession.state.filename).toBe('');
  expect(dubSession.state.segments).toEqual([]);
  expect(dubSession.state.phase).toBe('idle');
  expect(dubSession.state.error).toBeNull();
  expect(dubSession.state.target).toBe('French');
  expect(dubSession.state.quality).toBe('cinematic');
});

it('keeps a cancelled transcription retryable from its prepared media', async () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'prepared-cancel',
    taskId: null,
    recovery: 'transcribing',
    phase: 'idle',
    segments: [],
  }));
  vi.mocked(apiJson).mockReset().mockResolvedValue({});
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(
      (_path, _emit, signal) =>
        new Promise((_resolve, reject) =>
          signal?.addEventListener('abort', () =>
            reject(new DOMException('Cancelled', 'AbortError')),
          ),
        ),
    );
  const running = resumeDub();
  await vi.waitFor(() => expect(dubSession.state.phase).toBe('transcribing'));
  await cancelDub();
  await running;
  // Not back to an empty editor: Retry (or Discard) is still offered.
  expect(dubSession.state).toMatchObject({
    jobId: 'prepared-cancel',
    phase: 'idle',
    recovery: 'transcribing',
  });
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(async (_path, emit) => {
      emit({
        type: 'final',
        segments: [{ id: '1', start: 0, end: 1, text: 'Again' }],
        source_lang: 'en',
      });
      emit({ type: 'done' });
    });
  await resumeDub();
  expect(consumeTaskStream).toHaveBeenCalledOnce();
  expect(vi.mocked(consumeTaskStream).mock.calls[0][0]).toMatch(
    /^\/dub\/transcribe-stream\/prepared-cancel(\?|$)/,
  );
  expect(dubSession.state).toMatchObject({ recovery: null, phase: 'editing' });
  // A second cancel of an idle, already-stopped job clears it as before.
  dubSession.setState((current) => ({
    ...current,
    segments: [],
    phase: 'idle',
    recovery: 'transcribing',
  }));
  await cancelDub();
  expect(dubSession.state.recovery).toBeNull();
  dubSession.setState((current) => ({ ...current, jobId: null, phase: 'idle' }));
});

it('transcribes a reopened project whose transcription never finished', async () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'reopened',
    taskId: null,
    recovery: null,
    phase: 'idle',
    duration: 346,
    segments: [],
    skipTranscription: false,
    failedPhase: undefined,
  }));
  vi.mocked(apiJson).mockReset().mockResolvedValue({});
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(async (_path, emit) => {
      emit({
        type: 'final',
        segments: [{ id: '1', start: 0, end: 1, text: 'Continued' }],
        source_lang: 'en',
      });
      emit({ type: 'done' });
    });
  await transcribeDub();
  expect(vi.mocked(consumeTaskStream).mock.calls[0][0]).toMatch(
    /^\/dub\/transcribe-stream\/reopened(\?|$)/,
  );
  expect(dubSession.state).toMatchObject({ phase: 'editing', segments: [{ text: 'Continued' }] });
  // Nothing to do once it has a transcript.
  vi.mocked(consumeTaskStream).mockClear();
  await transcribeDub();
  expect(consumeTaskStream).not.toHaveBeenCalled();
  dubSession.setState((current) => ({ ...current, jobId: null, segments: [], phase: 'idle' }));
});

it('offers transcription only for a prepared source with nothing settling', () => {
  const ready = {
    jobId: 'job',
    segments: [],
    skipTranscription: false,
    recovery: null,
    duration: 12,
    failedPhase: undefined,
  } as Parameters<typeof canTranscribeDub>[0];
  expect(canTranscribeDub(ready, false)).toBe(true);
  // A cancel still being confirmed ends in the recovery banner instead.
  expect(canTranscribeDub(ready, true)).toBe(false);
  expect(canTranscribeDub({ ...ready, recovery: 'transcribing' }, false)).toBe(false);
  expect(canTranscribeDub({ ...ready, duration: 0 }, false)).toBe(false);
  expect(canTranscribeDub({ ...ready, failedPhase: 'preparing' }, false)).toBe(false);
  expect(canTranscribeDub({ ...ready, skipTranscription: true }, false)).toBe(false);
  expect(canTranscribeDub({ ...ready, jobId: null }, false)).toBe(false);
});

it('cancelDub exposes cancel-in-flight state so removal stays disabled', async () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'cancel-job',
    taskId: null,
    recovery: 'transcribing',
    phase: 'transcribing',
  }));
  let resolveAbort!: (value: unknown) => void;
  vi.mocked(apiJson).mockReset();
  vi.mocked(apiJson).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        resolveAbort = resolve;
      }),
  );
  const pending = cancelDub();
  expect(dubCancelling.state).toBe(true);
  resolveAbort({});
  await pending;
  expect(dubCancelling.state).toBe(false);
  dubSession.setState((current) => ({
    ...current,
    jobId: null,
    recovery: null,
    phase: 'idle',
  }));
});

it.each([
  { regenOnly: ['english'], allowed: true },
  { regenOnly: ['japanese'], allowed: false },
  { regenOnly: undefined, allowed: false },
  { regenOnly: ['japanese'], allowed: true, silent: true },
])(
  'validates only requested dub regeneration languages: $regenOnly',
  async ({ regenOnly, allowed, silent }) => {
    const { queryClient } = await import('@/lib/query');
    queryClient.setQueryData(['engines'], {
      tts: { active: 'test', backends: [{ id: 'test', supported_language_names: ['English'] }] },
    });
    vi.mocked(apiJson).mockReset().mockResolvedValue({ task_id: 'regenerate' });
    vi.mocked(consumeTaskStream)
      .mockReset()
      .mockImplementation(async (_path, emit) => {
        emit({ type: 'done' });
      });
    dubSession.setState((current) => ({
      ...current,
      jobId: 'language-regen',
      phase: 'editing',
      recovery: null,
      quality: 'fast',
      segments: [
        {
          id: 'english',
          start: 0,
          end: 1,
          text: 'Hello',
          text_original: 'Hello',
          target_lang: 'English',
        },
        {
          id: 'japanese',
          start: 1,
          end: silent ? 1.01 : 2,
          text: 'Untouched cached speech',
          text_original: 'Untouched cached speech',
          target_lang: 'Japanese',
        },
      ],
    }));
    try {
      // The default target is irrelevant when each rendered segment overrides it.
      await expect(generateDub('Japanese', 'ja', { regenOnly })).resolves.toBe(allowed);
      if (allowed) {
        const request = JSON.parse(vi.mocked(apiJson).mock.calls[0][1]!.body as string);
        expect(request.regen_only).toEqual(regenOnly);
        expect(request.segments).toHaveLength(2);
      } else {
        expect(apiJson).not.toHaveBeenCalled();
      }
    } finally {
      queryClient.removeQueries({ queryKey: ['engines'], exact: true });
      resetDubSession();
    }
  },
);

it('lets an interrupted job drop its source so a link can be imported (#2584)', () => {
  // A failed or interrupted transcription leaves `recovery` set; the only
  // other exit was a file picker, so the link field could not come back.
  expect(dubSourceRemovable({ phase: 'idle' }, false)).toBe(true);
  expect(dubSourceRemovable({ phase: 'editing' }, false)).toBe(true);
  expect(dubSourceRemovable({ phase: 'transcribing' }, false)).toBe(false);
  expect(dubSourceRemovable({ phase: 'done' }, true)).toBe(false);

  dubSession.setState((current) => ({
    ...current,
    jobId: 'interrupted',
    filename: 'talk.wav',
    phase: 'idle',
    recovery: 'transcribing',
  }));
  expect(dubSourceRemovable(dubSession.state, false)).toBe(true);
  expect(resetDubSession()).toBe(true);
  expect(dubSession.state.jobId).toBeNull();
  expect(dubSession.state.recovery).toBeNull();
});

it('removing an interrupted run cancels its backend task before clearing the source (#2584)', async () => {
  const interrupted = {
    jobId: 'interrupted-job',
    taskId: 'interrupted-task',
    filename: 'talk.mp4',
    phase: 'idle' as const,
    recovery: 'generating' as const,
  };
  dubSession.setState((current) => ({ ...current, ...interrupted }));
  vi.mocked(apiJson).mockReset();
  vi.mocked(apiJson).mockResolvedValue({});

  await expect(removeDubSource()).resolves.toBe(true);
  const urls = vi.mocked(apiJson).mock.calls.map(([url]) => url);
  expect(urls).toContain('/tasks/cancel/interrupted-task');
  expect(dubSession.state.jobId).toBeNull();
  expect(dubSession.state.taskId).toBeNull();
  expect(dubSession.state.recovery).toBeNull();

  // The backend refusing to stop keeps the source so the run is not orphaned.
  dubSession.setState((current) => ({ ...current, ...interrupted }));
  vi.mocked(apiJson).mockReset();
  vi.mocked(apiJson).mockRejectedValue(new Error('offline'));
  await expect(removeDubSource()).resolves.toBe(false);
  expect(dubSession.state.jobId).toBe('interrupted-job');
  expect(dubSession.state.recovery).toBe('generating');

  // Without an interrupted run, removal makes no cancel request.
  dubSession.setState((current) => ({ ...current, recovery: null, taskId: null }));
  vi.mocked(apiJson).mockReset();
  await expect(removeDubSource()).resolves.toBe(true);
  expect(apiJson).not.toHaveBeenCalled();
});

it('keeps the original transcript and source language when translation is skipped (#3747)', () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'job',
    phase: 'editing',
    recovery: null,
    target: 'Spanish',
    sourceLanguage: 'en',
    segments: [
      {
        id: 'a',
        start: 0,
        end: 1,
        text: 'Hola',
        text_original: 'Hello',
        translations: { es: 'Hola' },
        translate_error: 'boom',
      },
    ],
  }));
  keepDubSourceText('en');
  const [segment] = dubSession.state.segments;
  expect(segment.text).toBe('Hello');
  expect(segment.translations).toBeUndefined();
  expect(segment.translate_error).toBeUndefined();
  expect(segment.translation_skipped).toBe(true);
  expect(dubSession.state.target).toBe('English');
});

it.each(['cmn-Hans', 'zh'])('keeping original words in %s speaks only Chinese', (source) => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'job',
    phase: 'editing',
    recovery: null,
    target: 'Spanish',
    multiTargets: [{ lang: 'French', code: 'fr' }],
    segments: [
      { id: 'a', start: 0, end: 1, text: 'Hola', text_original: '你好', target_lang: 'Spanish' },
    ] as never,
  }));
  keepDubSourceText(source);
  const chinese = TRANSLATION_TARGETS.find((item) => item.code === 'cmn-Hans');
  expect(dubSession.state.target).toBe(chinese!.label);
  expect(dubSession.state.multiTargets).toEqual([]);
  expect(dubSession.state.segments[0].target_lang).toBeUndefined();
});

it('keeping the original words also clears the parts of a merged line', () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'job',
    phase: 'editing',
    recovery: null,
    target: 'Spanish',
    segments: [
      { id: 'a', start: 0, end: 1, text: 'Hola', text_original: 'Hello', target_lang: 'French' },
      { id: 'b', start: 1, end: 2, text: 'Adios', text_original: 'Goodbye', target_lang: 'German' },
    ] as never,
  }));
  mergeDubSegment('a');
  keepDubSourceText('en');
  const [merged] = dubSession.state.segments;
  expect(merged.text).toBe('Hello Goodbye');
  splitDubSegment(merged.id, 6);
  expect(dubSession.state.segments.map((line) => [line.text, line.target_lang])).toEqual([
    ['Hello', undefined],
    ['Goodbye', undefined],
  ]);
});

it('keeping the original words keeps a voice chosen after merging and editing', () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'job',
    phase: 'editing',
    recovery: null,
    target: 'Spanish',
    segments: [
      { id: 'a', start: 0, end: 1, text: 'Hola', text_original: 'Hello', profile_id: 'v1' },
      { id: 'b', start: 1, end: 2, text: 'Adios', text_original: 'Goodbye', profile_id: 'v2' },
    ] as never,
  }));
  mergeDubSegment('a');
  const { id } = dubSession.state.segments[0];
  editDubSegment(id, { text: 'Hola y adios' });
  editDubSegment(id, { profile_id: 'chosen' });
  keepDubSourceText('en');
  splitDubSegment(id, 6);
  expect(dubSession.state.segments.map((line) => line.profile_id)).toEqual(['chosen', 'chosen']);
});

it('keeping the original words leaves narration before changing the captions', () => {
  const caption = {
    id: 'a',
    start: 0,
    end: 3,
    text: 'Hola',
    text_original: 'Hello',
    target_lang: 'French',
  };
  dubSession.setState((current) => ({
    ...current,
    jobId: 'job',
    phase: 'editing',
    recovery: null,
    target: 'Spanish',
    segments: [{ ...caption, id: 'block' }] as never,
    narration: {
      enabled: true,
      language: 'es',
      captions: [caption],
      blocks: [],
      sourceKey: 'k',
    } as never,
  }));
  keepDubSourceText('en');
  expect(dubSession.state.narration?.enabled).toBe(false);
  expect(dubSession.state.segments.map((line) => [line.id, line.text, line.target_lang])).toEqual([
    ['a', 'Hello', undefined],
  ]);
  dubSession.setState((current) => ({ ...current, narration: undefined }));
});

it('says which speakers fell back to the default voice after transcription (#3419)', async () => {
  const warning = vi.spyOn(toast, 'warning').mockImplementation(() => 'toast');
  vi.mocked(apiJson).mockResolvedValueOnce({ job_id: 'job3419', task_id: 'prep3419' });
  vi.mocked(consumeTaskStream)
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'ready', duration: 4 });
    })
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'warning', source: 'diarization', detail: 'Using silence gaps for now.' });
      emit({
        type: 'warning',
        source: 'speaker_clone',
        detail: 'Not enough clean speech to clone Speaker 2.',
        fallback_speakers: ['Speaker 2'],
      });
      emit({
        type: 'final',
        source_lang: 'en',
        segments: [
          { id: 1, start: 0, end: 2, text: 'Hello', speaker_id: 'Speaker 1' },
          { id: 2, start: 2, end: 3, text: 'Hi', speaker_id: 'Speaker 2' },
        ],
        cast_sources: { 'Speaker 1': {} },
      });
      emit({ type: 'done' });
    });
  await uploadDub(new File(['audio'], 'voice.wav', { type: 'audio/wav' }));
  expect(dubSession.state.phase).toBe('editing');
  expect(warning.mock.calls.map((call) => call[0])).toEqual([
    'Using silence gaps for now.',
    'dub.voice_fallback_default',
  ]);
  // The speaker without a source keeps the default voice, never Speaker 1's.
  expect(dubSession.state.segments.map((segment) => segment.profile_id)).toEqual([
    'auto:speaker_1',
    undefined,
  ]);
  warning.mockRestore();
});

it('warns when a cached job has no background stem (#3751)', async () => {
  const warning = vi.spyOn(toast, 'warning').mockImplementation(() => 'toast');
  vi.mocked(apiJson).mockResolvedValueOnce({ job_id: 'job3751', task_id: 'prep3751' });
  vi.mocked(consumeTaskStream).mockImplementationOnce(async (_path, emit) => {
    emit({ type: 'cached', has_bg: false, scene_count: 0 });
    emit({ type: 'ready', duration: 4 });
  });
  await uploadDub(new File(['audio'], 'voice.wav', { type: 'audio/wav' }));
  expect(warning.mock.calls.map((call) => call[0])).toEqual(['dub.bg_separation_failed']);
  warning.mockRestore();
});

it('validates supplied subtitles before upload and skips transcription', async () => {
  resetDubSession();
  vi.mocked(apiJson)
    .mockReset()
    .mockResolvedValueOnce({ imported: 1 })
    .mockResolvedValueOnce({ job_id: 'with-srt', task_id: 'prep-srt' })
    .mockResolvedValueOnce({
      segments: [{ id: 0, start: 2, end: 4, text: 'Hola' }],
      stats: { imported: 1 },
    });
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'ready', duration: 6 });
    });
  await uploadDub(new File(['video'], 'test.mp4'), new File(['srt'], 'test.srt'));
  expect(vi.mocked(apiJson).mock.calls.map(([path]) => path)).toEqual([
    '/dub/validate-srt',
    '/dub/upload',
    '/dub/import-srt/with-srt',
  ]);
  expect(vi.mocked(consumeTaskStream).mock.calls.map(([path]) => path)).toEqual([
    '/tasks/stream/prep-srt',
  ]);
  expect(dubSession.state.segments[0].text).toBe('Hola');
  expect(dubSession.state.phase).toBe('editing');
});

it('does not prepare media or start ASR when supplied subtitles are invalid', async () => {
  resetDubSession();
  const open = [{ id: 'kept', start: 0, end: 1, text: 'Current work', text_original: 'Trabajo' }];
  dubSession.setState((current) => ({
    ...current,
    jobId: 'open-project',
    filename: 'open.mp4',
    phase: 'editing',
    segments: open,
  }));
  vi.mocked(apiJson).mockReset().mockRejectedValueOnce(new Error('No valid subtitle cues'));
  vi.mocked(consumeTaskStream).mockReset();
  await expect(
    uploadDub(new File(['video'], 'test.mp4'), new File(['bad'], 'bad.srt')),
  ).rejects.toBeInstanceOf(Error);
  expect(apiJson).toHaveBeenCalledTimes(1);
  expect(consumeTaskStream).not.toHaveBeenCalled();
  // The rejected replacement leaves the open project untouched.
  expect(dubSession.state).toMatchObject({ jobId: 'open-project', filename: 'open.mp4' });
  expect(dubSession.state.segments).toEqual(open);
});

it('imports target-language subtitles for a target the source picker does not list', async () => {
  resetDubSession();
  setDubTarget('Uyghur', 'ug');
  vi.mocked(apiJson)
    .mockReset()
    .mockResolvedValueOnce({ imported: 1 })
    .mockResolvedValueOnce({ job_id: 'ug-job', task_id: 'prep-ug' })
    .mockResolvedValueOnce({
      segments: [{ id: 0, start: 1, end: 3, text: 'target text' }],
      stats: { imported: 1 },
    });
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'ready', duration: 5 });
    });
  await uploadDub(new File(['video'], 'video.mp4'), new File(['srt'], 'target.srt'), 'voice', {
    subtitlesInTarget: true,
  });
  expect(dubSession.state.subtitleTargetLang).toBe('ug');
  expect(dubSession.state.segments[0].translations).toEqual({ ug: 'target text' });
});

it('restores the timing narration replaced when new subtitles replace its blocks', async () => {
  resetDubSession();
  const caption = { id: 'c', start: 0, end: 1, text: 'Hi', text_original: 'Hola' };
  dubSession.setState((current) => ({
    ...current,
    jobId: 'job',
    phase: 'editing',
    timingStrategy: 'concise',
    segments: [caption],
    narration: {
      enabled: true,
      language: 'en',
      captions: [caption],
      blocks: [caption],
      sourceKey: 'k',
      previousTiming: 'strict_slot',
    },
  }));
  vi.mocked(apiJson)
    .mockReset()
    .mockResolvedValueOnce({
      segments: [{ id: 0, start: 2, end: 4, text: 'Hola' }],
      stats: { imported: 1 },
    });
  await importDubSubtitles(new File(['srt'], 'new.srt'));
  expect(dubSession.state.narration).toBeUndefined();
  expect(dubSession.state.timingStrategy).toBe('strict_slot');
});

it('opens an SRT-only audio session with a selected voice without media requests', async () => {
  resetDubSession();
  setDubProduction({ sourceLanguage: 'es' });
  vi.mocked(apiJson)
    .mockReset()
    .mockResolvedValueOnce({
      job_id: 'only-srt',
      filename: 'test.srt',
      duration: 9,
      source_lang: 'es',
      segments: [{ id: 0, start: 2, end: 4, text: 'Hola' }],
      stats: { imported: 1 },
    });
  vi.mocked(consumeTaskStream).mockReset();
  await importDubSubtitles(new File(['srt'], 'test.srt'), 'voice');
  expect(vi.mocked(apiJson).mock.calls[0][0]).toBe('/dub/from-srt');
  expect(consumeTaskStream).not.toHaveBeenCalled();
  expect(dubSession.state).toMatchObject({
    jobId: 'only-srt',
    subtitleOnly: true,
    inputType: 'audio',
    sourceLang: 'es',
    duration: 9,
  });
  expect(dubSession.state.segments[0].profile_id).toBe('voice');
});

it('imports a target-language SRT as ready translations without calling a translator', async () => {
  resetDubSession();
  setDubProduction({ sourceLanguage: 'es' });
  setDubTarget('English', 'en');
  vi.mocked(apiJson)
    .mockReset()
    .mockResolvedValueOnce({
      job_id: 'target-srt',
      filename: 'english.srt',
      duration: 5,
      source_lang: 'en',
      segments: [{ id: 0, start: 1, end: 3, text: 'Hello world' }],
      stats: { imported: 1 },
    });
  await importDubSubtitles(new File(['srt'], 'english.srt'), 'voice', { subtitlesInTarget: true });
  expect(apiJson).toHaveBeenCalledTimes(1);
  const [path, request] = vi.mocked(apiJson).mock.calls[0];
  expect(path).toBe('/dub/from-srt');
  expect((request?.body as FormData).get('source_lang')).toBe('en');
  expect(dubSession.state.subtitleTargetLang).toBe('en');
  expect(dubSession.state.sourceLanguage).toBe('es');
  expect(dubSession.state.sourceLang).toBe('en');
  expect(dubSession.state.segments[0]).toMatchObject({
    text: 'Hello world',
    translations: { en: 'Hello world' },
    profile_id: 'voice',
  });
});

it('passes voice-only preparation and retains target-language subtitle intent through upload', async () => {
  resetDubSession();
  setDubProduction({ sourceLanguage: 'es' });
  setDubTarget('English', 'en');
  vi.mocked(apiJson)
    .mockReset()
    .mockResolvedValueOnce({ imported: 1 })
    .mockResolvedValueOnce({ job_id: 'voice-only', task_id: 'prep-voice-only' })
    .mockResolvedValueOnce({
      segments: [{ id: 0, start: 1, end: 3, text: 'Already translated' }],
      stats: { imported: 1 },
    });
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'demucs_done', has_bg: false, skipped: true });
      emit({ type: 'ready', duration: 5 });
    });
  await uploadDub(new File(['video'], 'video.mp4'), new File(['srt'], 'target.srt'), 'voice', {
    separateBackground: false,
    subtitlesInTarget: true,
  });
  const request = vi.mocked(apiJson).mock.calls.find(([path]) => path === '/dub/upload')![1];
  expect((request?.body as FormData).get('separate_background')).toBe('false');
  expect(dubSession.state).toMatchObject({
    separateBackground: false,
    subtitleTargetLang: 'en',
    phase: 'editing',
  });
  expect(dubSession.state.exportOptions?.excluded).toBeUndefined();
  expect(dubSession.state.segments[0].translations).toEqual({ en: 'Already translated' });
  expect(vi.mocked(consumeTaskStream).mock.calls).toHaveLength(1);
});

it('keeps completed takes playable before the track finishes, including after a later error', async () => {
  const { speechPreviewFor } = await import('./dub-speech-preview');
  const segment = { id: 'ready-a', start: 0, end: 1, text: 'Hello', text_original: 'Hola' };
  const previewUrl = '/dub/speech-preview/job/' + 'a'.repeat(32) + '/' + 'b'.repeat(64);
  dubSession.setState((current) => ({
    ...current,
    jobId: 'job',
    phase: 'editing',
    recovery: null,
    quality: 'fast',
    target: 'English',
    segments: [segment],
    speechPreviews: {},
    autoFitOverflow: undefined,
  }));
  vi.mocked(apiJson).mockReset().mockResolvedValueOnce({ task_id: 'task' });
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(async (_path, emit) => {
      emit({
        type: 'segment_ready',
        segment_id: 'ready-a',
        language_code: 'en',
        preview_url: previewUrl,
      });
      expect(dubSession.state.phase).toBe('generating');
      expect(speechPreviewFor(segment, dubSession.state, 'en')).toBe(previewUrl);
      expect(speechPreviewFor(segment, dubSession.state, 'fr')).toBeUndefined();
      emit({ type: 'error', error: 'second line failed' });
    });
  await expect(generateDub('English', 'en')).resolves.toBe(false);
  expect(speechPreviewFor(segment, dubSession.state, 'en')).toBe(previewUrl);
  expect(JSON.parse(vi.mocked(apiJson).mock.calls[0][1]!.body as string).auto_fit_overflow).toBe(
    false,
  );
  editDubSegment('ready-a', { text: 'Changed words' });
  expect(speechPreviewFor(dubSession.state.segments[0], dubSession.state, 'en')).toBeUndefined();
});

it('shows usable source-slice lines as ready and each line without a clip as an issue', async () => {
  const { speechPreviewFor } = await import('./dub-speech-preview');
  const { dubSegmentIssues } = await import('./dub-issue-state');
  const segments = ['good', 'short-a', 'short-b'].map((id, index) => ({
    id,
    start: index * 4,
    end: index * 4 + 3,
    text: 'Hello ' + id,
    text_original: 'Hola',
  }));
  dubSession.setState((current) => ({
    ...current,
    jobId: 'job',
    phase: 'editing',
    recovery: null,
    quality: 'fast',
    target: 'English',
    voiceMatch: 'source_slice',
    segments,
    speechPreviews: {},
    tracks: [],
  }));
  vi.mocked(apiJson).mockReset().mockResolvedValueOnce({ task_id: 'task' });
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(async (_path, emit) => {
      emit({
        type: 'segment_ready',
        segment_id: 'good',
        language_code: 'en',
        preview_url: '/dub/speech-preview/job/' + 'a'.repeat(32) + '/' + 'b'.repeat(64),
      });
      emit({
        type: 'error',
        error_code: 'dub_source_slice_missing',
        segment_id: 'short-a',
        issues: [{ segment_id: 'short-a' }, { segment_id: 'short-b' }],
        error: 'This cue has no usable source slice.',
      });
    });

  await expect(generateDub('English', 'en')).resolves.toBe(false);

  expect(speechPreviewFor(segments[0]!, dubSession.state, 'en')).toBeDefined();
  expect(speechPreviewFor(segments[1]!, dubSession.state, 'en')).toBeUndefined();
  expect(dubSession.state.tracks).toEqual([]);
  const issues = () =>
    dubSegmentIssues(dubSession.state).map((issue) => [issue.segment.id, issue.kind]);
  expect(issues()).toEqual([
    ['short-a', 'source_slice'],
    ['short-b', 'source_slice'],
  ]);
  editDubSegment('short-a', { end: 7.5 });
  expect(issues()).toEqual([['short-b', 'source_slice']]);
});

it('marks every line whose saved voice was deleted until another voice is chosen', async () => {
  const { dubSegmentIssues } = await import('./dub-issue-state');
  const segments = [
    { id: 'a', start: 0, end: 4, text: 'One', profile_id: 'gone' },
    { id: 'b', start: 4, end: 8, text: 'Two', profile_id: 'gone' },
  ] as typeof dubSession.state.segments;
  dubSession.setState((current) => ({
    ...current,
    jobId: 'voice-gone',
    phase: 'editing',
    recovery: null,
    quality: 'fast',
    voiceMatch: 'per_line',
    speechPreviews: {},
    segments,
    tracks: [],
    target: 'English',
    targetCode: 'en',
    lastGenerationError: undefined,
  }));
  vi.mocked(apiJson).mockReset().mockResolvedValueOnce({ task_id: 'voice-gone' });
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(async (_path, emit) => {
      emit({
        type: 'error',
        error_code: 'dub_voice_missing',
        segment_id: 'a',
        issues: [{ segment_id: 'a' }, { segment_id: 'b' }],
        error: 'The saved voice was deleted.',
      });
    });

  await expect(generateDub('English', 'en')).resolves.toBe(false);

  const issues = () =>
    dubSegmentIssues(dubSession.state).map((issue) => [issue.segment.id, issue.kind]);
  expect(issues()).toEqual([
    ['a', 'voice_missing'],
    ['b', 'voice_missing'],
  ]);
  editDubSegment('a', { profile_id: 'kept' });
  expect(issues()).toEqual([['b', 'voice_missing']]);
});

it('marks only a confirmed export of the current project revision as exported', async () => {
  const { recordDubExport } = await import('./dub-session');
  const { dubExportRevision } = await import('./dub-generation-request');
  dubSession.setState((current) => ({
    ...current,
    jobId: 'export-test',
    target: 'English',
    phase: 'done',
    recovery: null,
    segments: [
      { id: 'a', start: 0, end: 1, text: 'Hello', text_original: 'Hello', profile_id: 'voice' },
    ],
    exportedRequestKeys: {},
  }));
  const saved = dubSession.state;
  recordDubExport(saved, 'en');
  expect(dubSession.state.exportedRequestKeys?.en).toBe(dubExportRevision(saved, 'en'));
  dubSession.setState((current) => ({
    ...current,
    exportedRequestKeys: {},
    segments: [{ ...current.segments[0], text: 'Edited while saving' }],
  }));
  recordDubExport(saved, 'en');
  expect(dubSession.state.exportedRequestKeys?.en).toBeUndefined();
});

it('keeps a stable repair target for an assembly error after a reload', async () => {
  const { restoreDubDraft } = await import('./dub-draft');
  dubSession.setState((current) => ({
    ...current,
    jobId: 'failed-audio',
    phase: 'editing',
    recovery: null,
    target: 'English',
    quality: 'fast',
    segments: [
      { id: 'row', start: 0, end: 1, text: 'Hello', text_original: 'Hello', profile_id: 'voice' },
    ],
  }));
  vi.mocked(apiJson).mockReset().mockResolvedValueOnce({ task_id: 'failed-task' });
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(async (_path, emit) => {
      emit({
        type: 'error',
        segment: 0,
        error_code: 'dub_speech_missing',
        error: 'A speech segment is silent',
      });
    });
  await generateDub('English', 'en');
  expect(dubSession.state.lastGenerationError?.segment_id).toBe('row');
  const restored = restoreDubDraft(JSON.stringify(dubSession.state), dubSession.state);
  expect(restored.lastGenerationError?.reason).toBe('A speech segment is silent');
});

it('saves an error event that only carries its reason with that reason', async () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'failed-reason',
    phase: 'editing',
    recovery: null,
    target: 'English',
    quality: 'fast',
    segments: [
      { id: 'row', start: 0, end: 1, text: 'Hello', text_original: 'Hello', profile_id: 'voice' },
    ],
  }));
  vi.mocked(apiJson).mockReset().mockResolvedValueOnce({ task_id: 'reason-task' });
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'error', reason: 'The voice model could not generate this dub.' });
    });
  await generateDub('English', 'en');
  expect(dubSession.state.lastGenerationError?.reason).toBe(
    'The voice model could not generate this dub.',
  );
});

it.each([restoreDubSegments, keepDubSourceText])(
  'restores a deliberately blank source cue via %p',
  (restore) => {
    dubSession.setState((current) => ({
      ...current,
      phase: 'editing',
      recovery: null,
      segments: [
        { id: 'blank', start: 0, end: 1, text: 'Added translation', text_original: '' },
        { id: 'old', start: 1, end: 2, text: 'Legacy cue' } as (typeof current.segments)[number],
      ],
    }));
    restore();
    expect(dubSession.state.segments.map((cue) => cue.text)).toEqual(['', 'Legacy cue']);
  },
);

it('returns the row that survives a merge in either direction', () => {
  const rows = ['a', 'b', 'c'].map((id, index) => ({
    id,
    start: index,
    end: index + 1,
    text: id,
    text_original: id,
  }));
  dubSession.setState((current) => ({
    ...current,
    jobId: 'merge-job',
    phase: 'editing',
    recovery: null,
    segments: rows,
  }));
  expect(mergeDubSegment('c', 'prev')).toBe('b');
  expect(dubSession.state.segments.map((row) => row.id)).toEqual(['a', 'b']);
  expect(mergeDubSegment('a', 'next')).toBe('a');
  expect(mergeDubSegment('a', 'prev')).toBeUndefined();
});

const editResizedLine = (...rest: (typeof dubSession.state.segments)[number][]) => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'resize-baseline-job',
    phase: 'editing',
    recovery: null,
    segments: [
      { id: 'a', start: 0, end: 4, text: 'Hello world', text_original: 'Hello world' },
      ...rest,
    ],
  }));
  clearDubEditHistory();
  moveResizeDubSegment('a', { start: 0, end: 5 }, 'end');
  expect(dubSession.state.segments[0]).toMatchObject({ speed: 0.8, original_duration: 4 });
};

it('nudges, not replaces, the speed of a resized line when one of its split halves is resized', () => {
  editResizedLine();
  splitDubSegment('a', 6);
  expect(dubSession.state.segments).toMatchObject([
    { id: 'a_a', speed: 0.8 },
    { id: 'a_b', speed: 0.8 },
  ]);
  const half = dubSession.state.segments[1];
  moveResizeDubSegment('a_b', { start: half.start, end: half.end - 0.05 }, 'end');
  expect(dubSession.state.segments[1].speed).toBe(0.82);
});

it('nudges, not replaces, the speed of a resized line when its merged row is resized', () => {
  editResizedLine({ id: 'b', start: 5, end: 8, text: 'Again', text_original: 'Again' });
  mergeDubSegment('a', 'next');
  expect(dubSession.state.segments[0]).toMatchObject({ start: 0, end: 8, speed: 0.8 });
  moveResizeDubSegment('a', { start: 0, end: 7.9 }, 'end');
  expect(dubSession.state.segments[0].speed).toBe(0.81);
});

it.each([
  [['a'], true],
  [['a', 'b'], false],
])(
  'records the full track key after a partial run only when it covers every stale row (stale %j)',
  async (stale, full) => {
    const { dubGenerationKey } = await import('./dub-generation-request');
    const rows = ['a', 'b'].map((id, index) => ({
      id,
      start: index,
      end: index + 1,
      text: id,
      text_original: id,
      profile_id: 'voice',
    }));
    dubSession.setState((current) => ({
      ...current,
      jobId: 'partial-job',
      phase: 'editing',
      recovery: null,
      target: 'English',
      quality: 'fast',
      narration: undefined,
      segments: rows,
      fingerprintsByLang: { en: { a: 'old', b: 'same' } },
      generatedRequestKeys: {},
    }));
    const before = dubSession.state;
    vi.mocked(apiJson)
      .mockReset()
      .mockResolvedValueOnce({ stale, fresh: ['a', 'b'].filter((id) => !stale.includes(id)) })
      .mockResolvedValueOnce({ task_id: 'partial-task' });
    vi.mocked(consumeTaskStream)
      .mockReset()
      .mockImplementationOnce(async (_path, emit) => {
        emit({ type: 'done', tracks: ['en'], language_code: 'en' });
      });
    await generateDub('English', 'en', { regenOnly: ['a'] });
    const fullKey = dubGenerationKey(before, 'English', 'en');
    expect(dubSession.state.generatedRequestKeys?.en === fullKey).toBe(full);
    expect(dubSession.state.generatedRequestKeys?.en).toBeTruthy();
  },
);

it('refuses target-language subtitles for an unresolved target before replacing the project', async () => {
  dubSession.setState((current) => ({
    ...current,
    jobId: 'open-project',
    phase: 'editing',
    recovery: null,
    target: 'French ',
  }));
  vi.mocked(apiJson).mockReset();
  await expect(
    uploadDub(
      new File(['video'], 'clip.mp4', { type: 'video/mp4' }),
      new File(['1\n00:00:00,000 --> 00:00:01,000\nBonjour'], 'fr.srt'),
      undefined,
      { subtitlesInTarget: true },
    ),
  ).rejects.toThrow();
  expect(dubSession.state.jobId).toBe('open-project');
  expect(apiJson).not.toHaveBeenCalled();
});

it('does not leave a finished preparation to replay when the paired SRT import fails', async () => {
  dubSession.setState((current) => ({ ...current, jobId: null, phase: 'idle', recovery: null }));
  vi.mocked(apiJson)
    .mockReset()
    .mockResolvedValueOnce({}) // validate-srt
    .mockResolvedValueOnce({ job_id: 'paired-job', task_id: 'prep-task' })
    .mockRejectedValueOnce(new Error('import failed'));
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'ready', duration: 4 });
    });
  await uploadDub(
    new File(['video'], 'clip.mp4', { type: 'video/mp4' }),
    new File(['1\n00:00:00,000 --> 00:00:01,000\nHello'], 'clip.srt'),
  );
  expect(dubSession.state).toMatchObject({ jobId: 'paired-job', taskId: null, recovery: null });
  expect(dubSession.state.error).toBeTruthy();
});

it('sends both subtitles with the selected target and keeps the source reference', async () => {
  resetDubSession();
  setDubProduction({ sourceLanguage: 'es' });
  setDubTarget('English', 'en');
  const original = new File(['source'], 'source.srt');
  const translated = new File(['translation'], 'english.srt');
  vi.mocked(apiJson)
    .mockReset()
    .mockResolvedValueOnce({ imported: 1 })
    .mockResolvedValueOnce({ job_id: 'paired', task_id: 'prep' })
    .mockResolvedValueOnce({
      segments: [
        {
          id: 0,
          start: 0,
          end: 4,
          text_original: 'Hola',
          text: 'Hello',
          profile_id: 'auto:speaker_1',
          translations: { en: 'Hello' },
        },
      ],
      stats: { imported: 1 },
    });
  vi.mocked(consumeTaskStream)
    .mockReset()
    .mockImplementationOnce(async (_path, emit) => {
      emit({ type: 'ready', duration: 5 });
    });
  await uploadDub(new File(['audio'], 'audio.wav'), original, '', {
    translatedCaptions: translated,
  });
  const calls = vi.mocked(apiJson).mock.calls;
  expect(calls.map(([path]) => path)).toEqual([
    '/dub/validate-srt',
    '/dub/upload',
    '/dub/import-paired-srt/paired',
  ]);
  for (const index of [0, 2]) {
    const body = calls[index][1]?.body as FormData;
    expect(body.get('translated')).toBe(translated);
    expect(body.get('file')).toBe(original);
  }
  expect((calls[2][1]?.body as FormData).get('target')).toBe('en');
  expect(dubSession.state.segments[0]).toMatchObject({
    profile_id: 'auto:speaker_1',
    text_original: 'Hola',
    translations: { en: 'Hello' },
  });
});

it('tells the running batch which earlier languages failed', async () => {
  const prior = dubSession.state;
  const seen: string[][] = [];
  const subscription = dubSession.subscribe(() => {
    const progress = dubSession.state.batchProgress;
    if (progress?.current === 2) seen.push(progress.skipped ?? []);
  });
  try {
    dubSession.setState((state) => ({
      ...state,
      jobId: 'batch-skipped',
      phase: 'editing',
      recovery: null,
      quality: 'fast',
      segments: [{ id: 'a', start: 0, end: 1, text: 'Hello', text_original: 'Hello' }],
    }));
    vi.mocked(apiJson).mockRejectedValue(new Error('Translation unavailable'));
    await translateDubBatch(
      [
        { lang: 'Spanish', code: 'es' },
        { lang: 'French', code: 'fr' },
      ],
      'google',
    );
    expect(seen[0]).toEqual(['Spanish']);
  } finally {
    (subscription as { unsubscribe?: () => void }).unsubscribe?.();
    vi.mocked(apiJson).mockReset();
    dubSession.setState(() => prior);
  }
});
