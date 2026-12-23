import i18n from 'i18next';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  CLONE_MAX_SECONDS,
  StreamingPreviewError,
  REF_HARD_MAX_SECONDS,
  generateClone,
  generateCloneStreaming,
  shouldFallbackToClassic,
  parseGenerateHeaders,
  sanitizeInstruct,
  toGenerateForm,
} from './generate';
import type { CloneGenerateInput } from './types';
import { BACKEND_GENERATE_BUDGET_S, generateAbortMs } from '@shared/utils/generateBudget';

// Engine vocabulary (a regional Chinese dialect tag), escaped to keep the source ASCII.
const DIALECT = '\u56DB\u5DDD\u8BDD';

const BASE_INPUT: CloneGenerateInput = {
  text: 'Hello there',
  language: 'Auto',
  steps: 16,
  cfg: 2,
  speed: 1,
  tShift: 0.1,
  posTemp: 5,
  classTemp: 0,
  layerPenalty: 5,
  denoise: true,
  postprocess: true,
  duration: '',
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('constants', () => {
  it('exposes the clip limits', () => {
    expect(CLONE_MAX_SECONDS).toBe(15);
    expect(REF_HARD_MAX_SECONDS).toBe(75);
  });
});

describe('sanitizeInstruct', () => {
  it('keeps valid tags and drops unsupported prose', () => {
    const result = sanitizeInstruct('whisper, warm and friendly narrator, Low Pitch');
    expect(result.instruct).toBe('whisper, low pitch');
    expect(result.unsupported).toEqual(['warm and friendly narrator']);
    expect(result.duplicates).toEqual([]);
    expect(result.conflicts).toEqual([]);
  });

  it('buckets a second tag in an already-set category as a duplicate', () => {
    const result = sanitizeInstruct('low pitch, high pitch, male, female');
    expect(result.instruct).toBe('low pitch, male');
    expect(result.duplicates).toEqual(['high pitch', 'female']);
  });

  it('refuses to mix a Chinese dialect with an English accent', () => {
    const accentFirst = sanitizeInstruct(`british accent, ${DIALECT}`);
    expect(accentFirst.instruct).toBe('british accent');
    expect(accentFirst.conflicts).toEqual([DIALECT]);

    const dialectFirst = sanitizeInstruct(`${DIALECT}, british accent`);
    expect(dialectFirst.instruct).toBe(DIALECT);
    expect(dialectFirst.conflicts).toEqual(['british accent']);
  });

  it('accepts the fullwidth comma and ignores empty items', () => {
    const result = sanitizeInstruct('male\uFF0C , , elderly');
    expect(result.instruct).toBe('male, elderly');
    expect(result.unsupported).toEqual([]);
  });

  it('returns empty buckets for empty input', () => {
    expect(sanitizeInstruct('')).toEqual({
      instruct: '',
      unsupported: [],
      duplicates: [],
      conflicts: [],
    });
  });
});

describe('toGenerateForm', () => {
  it('sends a manually supplied reference transcript with a saved voice (#3192)', () => {
    const transcript = ' These are the words spoken in the reference. ';
    const form = toGenerateForm({
      ...BASE_INPUT,
      profileId: 'saved-voice',
      refText: transcript,
      refAudio: new File(['unused upload'], 'other.wav'),
    });
    expect(form.get('profile_id')).toBe('saved-voice');
    expect(form.get('ref_text')).toBe(transcript);
    expect(form.has('ref_audio')).toBe(false);
  });

  it.each([undefined, '', ' \t\n '])(
    'omits a blank saved-voice transcript (%j) so the stored transcript can be used',
    (refText) => {
      const form = toGenerateForm({ ...BASE_INPUT, profileId: 'saved-voice', refText });
      expect(form.has('ref_text')).toBe(false);
    },
  );

  it('does not send a reference transcript when no reference is selected', () => {
    expect(toGenerateForm({ ...BASE_INPUT, refText: 'old transcript' }).has('ref_text')).toBe(
      false,
    );
  });

  it('pins a requested engine and resolves steps against it, not the active one', () => {
    // Best quality on a pinned Supertonic3 is its own 12, even when the default
    // engine argument (Settings' active engine) is OmniVoice with best 32.
    const pinned = toGenerateForm(
      { ...BASE_INPUT, steps: null, engine: 'supertonic3' },
      'omnivoice',
    );
    expect(pinned.get('engine')).toBe('supertonic3');
    expect(pinned.get('num_step')).toBe('12');
    const unpinned = toGenerateForm({ ...BASE_INPUT, steps: null }, 'omnivoice');
    expect(unpinned.has('engine')).toBe(false);
    expect(unpinned.get('num_step')).toBe('32');
  });

  it('sends the picked preset voice only when one is set (#2938)', () => {
    expect(toGenerateForm(BASE_INPUT).has('preset_voice')).toBe(false);
    expect(toGenerateForm({ ...BASE_INPUT, presetVoice: 'F3' }).get('preset_voice')).toBe('F3');
  });

  it('sends the paragraph gap and trim only when set', () => {
    const plain = toGenerateForm(BASE_INPUT);
    for (const key of ['paragraph_gap_ms', 'trim_engine_silence'])
      expect(plain.has(key), key).toBe(false);
    const joined = toGenerateForm({
      ...BASE_INPUT,
      paragraphGapMs: 900,
      trimEngineSilence: true,
    });
    expect(joined.get('paragraph_gap_ms')).toBe('900');
    expect(joined.get('trim_engine_silence')).toBe('true');
  });

  it('keeps existing defaults and sends explicit quality choices', () => {
    const defaults = toGenerateForm(BASE_INPUT);
    expect(defaults.get('wav_bits')).toBe('16');
    expect(defaults.get('effect_preset')).toBe('broadcast');
    const chosen = toGenerateForm({ ...BASE_INPUT, wavBits: 32, effectPreset: 'raw', steps: 32 });
    expect(chosen.get('wav_bits')).toBe('32');
    expect(chosen.get('effect_preset')).toBe('raw');
    expect(chosen.get('num_step')).toBe('32');
  });
  it('resolves best quality per engine and clamps explicit steps to its range', () => {
    expect(toGenerateForm({ ...BASE_INPUT, steps: null }, 'omnivoice').get('num_step')).toBe('32');
    expect(toGenerateForm({ ...BASE_INPUT, steps: null }, 'supertonic3').get('num_step')).toBe(
      '12',
    );
    // Engines that ignore steps keep the old wire value.
    expect(toGenerateForm({ ...BASE_INPUT, steps: null }, 'kittentts').get('num_step')).toBe('16');
    expect(toGenerateForm({ ...BASE_INPUT, steps: 100 }, 'voxcpm2').get('num_step')).toBe('64');
  });
  it('maps tuning fields and explicitly sends Auto to override a saved voice language', () => {
    const form = toGenerateForm({ ...BASE_INPUT, profileId: 'p1' });
    expect(form.get('text')).toBe('Hello there');
    expect(form.get('language')).toBe('Auto');
    expect(form.get('num_step')).toBe('16');
    expect(form.get('guidance_scale')).toBe('2');
    expect(form.get('speed')).toBe('1');
    expect(form.get('denoise')).toBe('true');
    expect(form.get('t_shift')).toBe('0.1');
    expect(form.get('position_temperature')).toBe('5');
    expect(form.get('class_temperature')).toBe('0');
    expect(form.get('layer_penalty_factor')).toBe('5');
    expect(form.get('postprocess_output')).toBe('true');
    expect(form.has('duration')).toBe(false);
    expect(form.has('instruct')).toBe(false);
  });

  it('sends the language when it is not Auto and a truthy duration', () => {
    const form = toGenerateForm({
      ...BASE_INPUT,
      language: 'French',
      duration: '3.5',
      profileId: 'p1',
    });
    expect(form.get('language')).toBe('French');
    expect(form.get('duration')).toBe('3.5');
  });

  it('sends profile_id XOR ref_audio (profile wins)', () => {
    const clip = new File([new Uint8Array(4)], 'clip.wav', { type: 'audio/wav' });
    const withProfile = toGenerateForm({ ...BASE_INPUT, profileId: 'p1', refAudio: clip });
    expect(withProfile.get('profile_id')).toBe('p1');
    expect(withProfile.has('ref_audio')).toBe(false);
    expect(withProfile.has('ref_text')).toBe(false);

    const withClip = toGenerateForm({
      ...BASE_INPUT,
      profileId: null,
      refAudio: clip,
      refText: 'the transcript',
    });
    expect(withClip.has('profile_id')).toBe(false);
    const sent = withClip.get('ref_audio');
    expect(sent).toBeInstanceOf(File);
    expect((sent as File).name).toBe('clip.wav');
    expect(withClip.get('ref_text')).toBe('the transcript');
  });

  it('uses refAudioName for a bare Blob', () => {
    const blob = new Blob([new Uint8Array(4)], { type: 'audio/webm' });
    const form = toGenerateForm({ ...BASE_INPUT, refAudio: blob, refAudioName: 'rec.webm' });
    expect((form.get('ref_audio') as File).name).toBe('rec.webm');
  });

  it('sanitises the instruct and omits it when nothing survives', () => {
    expect(
      toGenerateForm({ ...BASE_INPUT, profileId: 'p1', instruct: 'whisper, gentle' }).get(
        'instruct',
      ),
    ).toBe('whisper');
    expect(
      toGenerateForm({ ...BASE_INPUT, profileId: 'p1', instruct: 'just prose' }).has('instruct'),
    ).toBe(false);
  });

  it('attaches the design recipe as JSON only when one is given', () => {
    const recipe = { description: 'a calm narrator', picks: { Pitch: 'low pitch' } };
    const withRecipe = toGenerateForm({ ...BASE_INPUT, designRecipe: recipe });
    expect(JSON.parse(String(withRecipe.get('design_recipe')))).toEqual(recipe);
    expect(toGenerateForm(BASE_INPUT).has('design_recipe')).toBe(false);
  });

  it('only enables initialism correction on request', () => {
    expect(toGenerateForm(BASE_INPUT).has('spell_initialisms')).toBe(false);
    expect(toGenerateForm({ ...BASE_INPUT, spellInitialisms: true }).get('spell_initialisms')).toBe(
      'true',
    );
  });

  it('keeps the delivery reference independent from the speaker', () => {
    const form = toGenerateForm({
      ...BASE_INPUT,
      profileId: 'actor',
      emoProfileId: 'delivery',
      emoAlpha: 0.3,
    });
    expect(form.get('profile_id')).toBe('actor');
    expect(form.get('emo_profile_id')).toBe('delivery');
    expect(form.get('emo_alpha')).toBe('0.3');
    expect(form.has('emo_text')).toBe(false);
  });

  it('omits emotion on a neutral take and sends text emotion with strength', () => {
    const neutral = toGenerateForm(BASE_INPUT);
    expect(neutral.has('emo_text')).toBe(false);
    expect(neutral.has('emo_vector')).toBe(false);
    expect(neutral.has('emo_alpha')).toBe(false);
    const expressive = toGenerateForm({
      ...BASE_INPUT,
      profileId: 'speaker-1',
      emoText: '  slightly angry, holding back tears  ',
      emoAlpha: 0.45,
    });
    expect(expressive.get('emo_text')).toBe('slightly angry, holding back tears');
    expect(expressive.get('emo_alpha')).toBe('0.45');
    expect(expressive.has('emo_vector')).toBe(false);
  });

  it('sends eight emotion weights and never mixes them with text prompts', () => {
    const weights = [0.8, 0, 0.1, 0, 0, 0.2, 0, 0];
    const form = toGenerateForm({
      ...BASE_INPUT,
      emoVector: weights,
      emoText: 'ignored when a vector is present',
      emoAlpha: 0.5,
    });
    expect(JSON.parse(String(form.get('emo_vector')))).toEqual(weights);
    expect(form.has('emo_text')).toBe(false);
    expect(form.has('emo_alpha')).toBe(false);
  });

  it('keeps a free-form engine instruct as written, trimmed', () => {
    const prose = 'a tired lighthouse keeper, gravelly, speaking slowly';
    const form = toGenerateForm({
      ...BASE_INPUT,
      profileId: 'p1',
      instruct: `  ${prose}  `,
      instructVocabulary: 'freeform',
    });
    expect(form.get('instruct')).toBe(prose);
    // The tag engines still drop it.
    expect(
      toGenerateForm({
        ...BASE_INPUT,
        profileId: 'p1',
        instruct: prose,
        instructVocabulary: 'tags',
      }).has('instruct'),
    ).toBe(false);
  });
});

describe('parseGenerateHeaders', () => {
  it('reads every take header', () => {
    const headers = new Headers({
      'X-Audio-Id': 'abc',
      'X-Audio-Path': 'abc.wav',
      'X-Audio-Duration': '3.25',
      'X-Gen-Time': '1.5',
      'X-Seed': '42',
      'X-OmniVoice-Routing': 'cpu_fallback',
      'X-OmniVoice-Routing-Reason': 'no CUDA',
      'X-OmniVoice-Dropped-Chunks': '2',
      'X-OmniVoice-Dropped-Text': 'lost | words',
    });
    expect(parseGenerateHeaders(headers)).toEqual({
      id: 'abc',
      audioPath: 'abc.wav',
      durationSeconds: 3.25,
      genTimeSeconds: 1.5,
      seed: 42,
      routing: { status: 'cpu_fallback', reason: 'no CUDA' },
      dropped: { count: 2, text: 'lost | words' },
    });
  });

  it('yields nulls when headers are absent or malformed', () => {
    const headers = new Headers({ 'X-Seed': 'nope', 'X-OmniVoice-Dropped-Chunks': '0' });
    expect(parseGenerateHeaders(headers)).toEqual({
      id: null,
      audioPath: null,
      durationSeconds: null,
      genTimeSeconds: null,
      seed: null,
      routing: null,
      dropped: null,
    });
  });
});

describe('generateClone', () => {
  it('posts the form, streams the WAV with progress and parses the headers', async () => {
    const bytes = new Uint8Array(1000);
    const fetchMock = vi.fn(
      async () =>
        new Response(bytes, {
          status: 200,
          headers: {
            'Content-Type': 'audio/wav',
            'Content-Length': String(bytes.length),
            'X-Audio-Id': 'take-1',
            'X-Audio-Path': 'take-1.wav',
            'X-Audio-Duration': '2',
            'X-Gen-Time': '0.4',
            'X-Seed': '7',
          },
        }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const onProgress = vi.fn();

    const result = await generateClone(
      { ...BASE_INPUT, profileId: 'p1', refText: 'Reference words' },
      { onProgress },
    );

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/generate');
    expect(init.method).toBe('POST');
    expect(init.body).toBeInstanceOf(FormData);
    expect((init.body as FormData).get('profile_id')).toBe('p1');
    expect((init.body as FormData).get('ref_text')).toBe('Reference words');
    expect(init.signal).toBeInstanceOf(AbortSignal);

    expect(result.blob.size).toBe(bytes.length);
    expect(result.blob.type).toBe('audio/wav');
    expect(result.id).toBe('take-1');
    expect(result.audioPath).toBe('take-1.wav');
    expect(result.durationSeconds).toBe(2);
    expect(result.genTimeSeconds).toBe(0.4);
    expect(result.seed).toBe(7);
    expect(result.routing).toBeNull();
    expect(result.dropped).toBeNull();
    expect(onProgress).toHaveBeenCalled();
    expect(onProgress).toHaveBeenLastCalledWith(100);
  });

  it('surfaces a backend error as ApiError with its detail', async () => {
    vi.stubGlobal(
      'fetch',
      async () => new Response(JSON.stringify({ detail: 'Unsupported instruct' }), { status: 400 }),
    );
    await expect(generateClone({ ...BASE_INPUT, profileId: 'p1' })).rejects.toMatchObject({
      name: 'ApiError',
      status: 400,
      detail: 'Unsupported instruct',
    });
  });

  it('aborts when the caller signal fires', async () => {
    vi.stubGlobal(
      'fetch',
      (_url: string, init: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init.signal?.addEventListener('abort', () =>
            reject(new DOMException('Aborted', 'AbortError')),
          );
        }),
    );
    const controller = new AbortController();
    const pending = generateClone(
      { ...BASE_INPUT, profileId: 'p1' },
      { signal: controller.signal },
    );
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
  });

  it.each([false, true])(
    'aborts on its own after the backstop timeout (speech review %s)',
    async (verifySpeech) => {
      vi.useFakeTimers();
      vi.stubGlobal(
        'fetch',
        (_url: string, init: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            init.signal?.addEventListener('abort', () =>
              reject(new DOMException('Aborted', 'AbortError')),
            );
          }),
      );
      const pending = generateClone({ ...BASE_INPUT, profileId: 'p1', verifySpeech });
      let settled = false;
      pending.catch(() => {}).finally(() => (settled = true));
      const assertion = expect(pending).rejects.toMatchObject({ name: 'TimeoutError' });
      // Still waiting where the old 21-minute backstop gave up on a job the
      // backend was legitimately queueing (30 min) or cold-loading.
      await vi.advanceTimersByTimeAsync(
        generateAbortMs(BASE_INPUT.text.length, {}, verifySpeech) - 1,
      );
      expect(settled).toBe(false);
      await vi.advanceTimersByTimeAsync(2);
      await assertion;
    },
  );

  it('outlasts the default CPU budget, which scales with the text (#2609)', () => {
    const budget = BACKEND_GENERATE_BUDGET_S;
    for (const chars of [400, 2_000, 5_000, 500_000]) {
      // Mirrors backend cpu_auto_budget_s: 4 s/char, capped, plus sidecar grace.
      const backendExecutionS =
        Math.min(
          Math.max(
            budget.executionBase + Math.max(0, chars - budget.freeChars) / budget.charsPerSecond,
            budget.cpuSecondsPerChar * chars,
          ),
          budget.cpuAutoCap,
        ) + budget.sidecarGrace;
      const backendMaxS =
        budget.modelLoad +
        budget.queueWait +
        backendExecutionS +
        Math.max(budget.progressExtensionCap, budget.progressExtensionBudgets * backendExecutionS);
      expect(generateAbortMs(chars)).toBeGreaterThan(backendMaxS * 1000);
    }
    // 2,000 characters is 7,200 s on the backend; the old formula gave up at ~6,680 s.
    expect(generateAbortMs(2_000)).toBeGreaterThan((7_200 + 1_800 + 1_200) * 1000);
  });

  it('waits for the reported automatic CPU ceiling whatever the typed length (#2609)', () => {
    // A six-digit number normalizes to ~11x its length, so the typed length
    // says nothing about the backend's grant; a CPU host reports its ceiling.
    const withCeiling = generateAbortMs(20, { cpuAutoCeiling: 7_200 });
    const budget = BACKEND_GENERATE_BUDGET_S;
    const backendMaxS =
      budget.modelLoad +
      budget.queueWait +
      7_200 +
      budget.sidecarGrace +
      Math.max(
        budget.progressExtensionCap,
        budget.progressExtensionBudgets * (7_200 + budget.sidecarGrace),
      );
    expect(withCeiling).toBeGreaterThan(backendMaxS * 1000);
    expect(withCeiling).toBeGreaterThan(generateAbortMs(20));
    expect(generateAbortMs(20, { cpuAutoCeiling: Number.NaN })).toBe(generateAbortMs(20));
  });

  it('covers the complete review budget and its progress extension even at the CPU ceiling', () => {
    const budget = BACKEND_GENERATE_BUDGET_S;
    const execution =
      (budget.cpuAutoCap + budget.sidecarGrace) * budget.speechReviewBudgetMultiplier;
    const backendMaxS =
      budget.modelLoad +
      budget.queueWait +
      execution +
      Math.max(budget.progressExtensionCap, budget.progressExtensionBudgets * execution);
    const reported = { cpuAutoCeiling: budget.cpuAutoCap };
    expect(generateAbortMs(20, reported, true)).toBeGreaterThan(backendMaxS * 1000);
    expect(generateAbortMs(20, reported, false)).toBe(generateAbortMs(20, reported));
    expect(generateAbortMs(20, reported, true)).toBeGreaterThan(generateAbortMs(20, reported));
  });

  it('outlasts the backend budget, which grows with the text', () => {
    const budget = BACKEND_GENERATE_BUDGET_S;
    const backendMaxS =
      budget.modelLoad +
      budget.queueWait +
      budget.executionBase +
      budget.sidecarGrace +
      Math.max(
        budget.progressExtensionCap,
        budget.progressExtensionBudgets * (budget.executionBase + budget.sidecarGrace),
      );
    expect(generateAbortMs(0)).toBeGreaterThan(backendMaxS * 1000);
    expect(generateAbortMs(0)).toBeGreaterThan(21 * 60 * 1000);
    expect(generateAbortMs(50_000)).toBeGreaterThan(generateAbortMs(0) + 4 * 1220 * 1000 - 1);
  });
});

it('localizes streamed profile language refusals and prevents classic fallback', async () => {
  const translate = vi.spyOn(i18n, 't').mockReturnValue('Localized profile guidance');
  try {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              type: 'error',
              code: 'profile_language_rejected',
              language: 'Persian',
              detail: 'English fallback',
              retryable: false,
              terminal: true,
            }) + '\n',
            { headers: { 'content-type': 'application/x-ndjson' } },
          ),
      ),
    );
    const error = await generateCloneStreaming(BASE_INPUT).catch((e) => e);
    expect(error.message).toBe('Localized profile guidance');
    expect(shouldFallbackToClassic(error)).toBe(false);
  } finally {
    translate.mockRestore();
  }
});

function streamReturns(frame: Record<string, unknown>) {
  const line = JSON.stringify({ type: 'error', ...frame }) + '\n';
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(line, { headers: { 'content-type': 'application/x-ndjson' } })),
  );
}

async function failedStream() {
  return (await generateCloneStreaming(BASE_INPUT).then(
    () => null,
    (e: unknown) => e,
  )) as StreamingPreviewError;
}

describe('error frames and the backend exception class', () => {
  it('records a string class and keeps the frame retryable', async () => {
    streamReturns({ detail: 'Generation failed.', error_class: 'KeyError', retryable: true });
    const err = await failedStream();
    expect(err).toBeInstanceOf(StreamingPreviewError);
    expect(err.errorClass).toBe('KeyError');
    expect(err.retryable).toBe(true);
  });

  it('records any string verbatim, including an empty one', async () => {
    streamReturns({ detail: 'x', error_class: '' });
    expect((await failedStream()).errorClass).toBe('');
  });

  it('stores null when the class is missing or not a string', async () => {
    const frames: Array<Record<string, unknown>> = [
      { detail: 'x' },
      { detail: 'x', error_class: null },
      { detail: 'x', error_class: 7.5 },
      { detail: 'x', error_class: true },
      { detail: 'x', error_class: ['KeyError'] },
    ];
    for (const frame of frames) {
      streamReturns(frame);
      expect((await failedStream()).errorClass).toBeNull();
    }
  });

  const TOPICS = [
    { topic: 'AUDIO_IO_FAILED', key: 'tts_errors.audio_io_failed', terminal: false },
    { topic: 'GPU_ARCH_UNSUPPORTED', key: 'tts_errors.gpu_arch_unsupported', terminal: true },
    {
      topic: 'WINDOWS_APP_CONTROL_BLOCKED',
      key: 'tts_errors.windows_app_control_blocked',
      terminal: true,
    },
  ];
  for (const { topic, key, terminal } of TOPICS) {
    it(`${topic} is shown in the user's language`, async () => {
      const t = vi.spyOn(i18n, 't').mockReturnValue(`translated:${topic}`);
      try {
        streamReturns({
          detail: 'raw english',
          docs_topic: topic,
          error_class: 'OSError',
          retryable: !terminal,
          terminal,
        });
        const err = await failedStream();
        expect(t).toHaveBeenCalledWith(key);
        expect(err.message).toBe(`translated:${topic}`);
        expect(err.errorClass).toBe('OSError');
        expect(err.terminal).toBe(terminal);
        expect(shouldFallbackToClassic(err)).toBe(false);
      } finally {
        t.mockRestore();
      }
    });
  }
});

it('sends the saved profile and its reference text on the streaming route', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response('', { headers: { 'content-type': 'application/x-ndjson' } })),
  );
  await generateCloneStreaming({
    ...BASE_INPUT,
    profileId: 'saved-voice',
    refText: 'Reference words',
  }).catch((e) => e);
  const form = vi.mocked(fetch).mock.calls[0][1]?.body as FormData;
  expect(form.get('profile_id')).toBe('saved-voice');
  expect(form.get('ref_text')).toBe('Reference words');
});

it('sends Caramel delivery settings only to the pinned engine', () => {
  const caramel = { tone: 'thinking', bestOf: 2, schedule: 'flat125' };
  const input = { ...BASE_INPUT, engine: 'caramel-2', seed: 0, caramel };
  const form = toGenerateForm(input, 'omnivoice');
  expect(form.get('emotion')).toBe('thinking');
  expect(form.get('caramel_best_of')).toBe('2');
  expect(form.get('caramel_schedule')).toBe('flat125');
  expect(form.get('seed')).toBe('0');
  const other = toGenerateForm({ ...input, engine: 'kittentts' }, 'caramel-2');
  for (const key of ['emotion', 'caramel_best_of', 'caramel_schedule'])
    expect(other.has(key)).toBe(false);
});

it('only requests speech checks explicitly and reads the take score', () => {
  expect(toGenerateForm(BASE_INPUT).has('verify_speech')).toBe(false);
  expect(toGenerateForm({ ...BASE_INPUT, verifySpeech: true }).get('verify_speech')).toBe('true');
  const verification = {
    checked: 2,
    flagged: 0,
    skipped: 0,
    replaced: 1,
    quality: 100,
    voice_checked: 1,
  };
  expect(
    parseGenerateHeaders(new Headers({ 'X-Speech-Review': JSON.stringify(verification) }))
      .verification,
  ).toEqual(verification);
});

it('serializes a second saved voice and its blend weight on the generation form', () => {
  const form = toGenerateForm({
    ...BASE_INPUT,
    profileId: 'voice-a',
    blendProfileId: 'voice-b',
    blendWeight: 0.35,
  });
  expect(form.get('profile_id')).toBe('voice-a');
  expect(form.get('blend_profile_id')).toBe('voice-b');
  expect(form.get('blend_weight')).toBe('0.35');
  expect(toGenerateForm(BASE_INPUT).has('blend_profile_id')).toBe(false);
});
