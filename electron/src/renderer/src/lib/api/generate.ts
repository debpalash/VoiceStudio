import { generateAbortMs } from '@shared/utils/generateBudget';
import { generationFailureMessage } from '@shared/utils/generationFailureMessage.ts';
import i18next from 'i18next';
import { languageRejectionMessage } from '@shared/utils/languageRejection.ts';
import { announceModelLicenceRequired } from '@/features/settings/model-license-contract';
import { ApiError, apiFetch, isAbortError } from './client';
import {
  generateBudgetPending,
  generateBudgetSettled,
  reportedGenerateBudget,
} from './generate-budget';
import type { CloneGenerateInput, EnginesResponse, GenerateResult } from './types';
import { effectiveSamplingSteps } from '@/lib/audio/quality';
import { queryClient, queryKeys } from '@/lib/query';
import { beginAppActivity } from '@/lib/app-activity';
import { createStreamingPreview } from '@/lib/audio/streaming-preview';

/** Upper end of the recommended 5–15 s reference; longer clips get an engine-aware note. */
export const CLONE_MAX_SECONDS = 15;
/**
 * Hard cap. OmniVoice's automatic passage selection examines at most five 15 s
 * windows (omnivoice/utils/audio.py CLONE_REF_MAX_WINDOWS) — rejected outright.
 */
export const REF_HARD_MAX_SECONDS = 75;

// ── Instruct whitelist ─────────────────────────────────────────────────────
// The engine validator (omnivoice/models/omnivoice.py::_resolve_instruct)
// accepts ONLY these tags, one per category; anything else 400s with
// "Unsupported instruct items". Dialect names are engine vocabulary and are
// written as escapes so the source stays ASCII (tests/test_no_hardcoded_cjk.py).
const CATEGORIES: Readonly<Record<string, readonly string[]>> = {
  Gender: ['male', 'female'],
  Age: ['child', 'teenager', 'young adult', 'middle-aged', 'elderly'],
  Pitch: ['very low pitch', 'low pitch', 'moderate pitch', 'high pitch', 'very high pitch'],
  Style: ['whisper'],
  EnglishAccent: [
    'american accent',
    'british accent',
    'australian accent',
    'canadian accent',
    'indian accent',
    'chinese accent',
    'korean accent',
    'japanese accent',
    'portuguese accent',
    'russian accent',
  ],
  ChineseDialect: [
    '\u6CB3\u5357\u8BDD',
    '\u9655\u897F\u8BDD',
    '\u56DB\u5DDD\u8BDD',
    '\u8D35\u5DDE\u8BDD',
    '\u4E91\u5357\u8BDD',
    '\u6842\u6797\u8BDD',
    '\u6D4E\u5357\u8BDD',
    '\u77F3\u5BB6\u5E84\u8BDD',
    '\u7518\u8083\u8BDD',
    '\u5B81\u590F\u8BDD',
    '\u9752\u5C9B\u8BDD',
    '\u4E1C\u5317\u8BDD',
  ],
};

// EnglishAccent and ChineseDialect are separate categories but the engine
// rejects an instruct that sets both ("Cannot mix Chinese dialect and English
// accent"). Grouping them here enforces that exclusivity client-side; a future
// exclusive pair joins by adding an entry.
const EXCLUSIVE_GROUPS: Readonly<Record<string, string>> = {
  EnglishAccent: 'accent_dialect',
  ChineseDialect: 'accent_dialect',
};

const TAG_TO_CATEGORY: ReadonlyMap<string, string> = new Map(
  Object.entries(CATEGORIES).flatMap(([category, tags]) =>
    tags.map((tag) => [tag.toLowerCase(), category] as const),
  ),
);

function groupOf(category: string): string {
  return EXCLUSIVE_GROUPS[category] ?? category;
}

// Users type the fullwidth comma (U+FF0C) on CJK keyboards.
const ITEM_SEPARATOR = /[,\uFF0C]/;

export interface SanitizedInstruct {
  /** Comma-joined valid tags, one per category, in the order they were accepted. */
  instruct: string;
  /** Free-text items that are not whitelist tags (prose descriptions). */
  unsupported: string[];
  /** Valid tags whose category was already claimed by an earlier item. */
  duplicates: string[];
  /** Valid tags whose exclusive group (accent vs dialect) was already claimed. */
  conflicts: string[];
}

/**
 * Reduce a free-text style field to a validator-safe instruct. Port of the
 * main app's `buildDesignInstruct` with no picker state (clone has no design
 * sliders): first valid tag per category wins, the rest are bucketed so the
 * caller can tell the user exactly what was dropped instead of round-tripping
 * a 400 from the engine.
 */
export function sanitizeInstruct(free: string): SanitizedInstruct {
  const byCategory = new Map<string, string>();
  const claimedGroups = new Set<string>();
  const unsupported: string[] = [];
  const duplicates: string[] = [];
  const conflicts: string[] = [];

  for (const raw of String(free ?? '').split(ITEM_SEPARATOR)) {
    const item = raw.trim();
    if (!item) continue;
    const normalized = item.toLowerCase();
    const category = TAG_TO_CATEGORY.get(normalized);
    if (!category) {
      unsupported.push(item);
    } else if (byCategory.has(category)) {
      duplicates.push(item);
    } else if (claimedGroups.has(groupOf(category))) {
      conflicts.push(item);
    } else {
      byCategory.set(category, normalized);
      claimedGroups.add(groupOf(category));
    }
  }

  return { instruct: [...byCategory.values()].join(', '), unsupported, duplicates, conflicts };
}

// ── Request ────────────────────────────────────────────────────────────────

/** The `instruct` field to send, or '' for none. Free-form engines keep the user's wording. */
function instructField(input: CloneGenerateInput): string {
  const written = input.instruct ?? '';
  if (!written) return '';
  return input.instructVocabulary === 'freeform'
    ? written.trim()
    : sanitizeInstruct(written).instruct;
}

/** Multipart body for `POST /generate` (classic whole-file path).
 *
 * Steps resolve against `engineId` (default: the active TTS engine), so every
 * caller sends the engine's best quality unless the user chose a value.
 */
export function toGenerateForm(
  input: CloneGenerateInput,
  engineId: string | null | undefined = queryClient.getQueryData<EnginesResponse>(queryKeys.engines)
    ?.tts?.active,
): FormData {
  const form = new FormData();
  // A pinned engine wins: its own step range applies, and /generate renders on it.
  const targetEngine = input.engine || engineId;
  if (input.engine) form.append('engine', input.engine);
  form.append('text', input.text);
  if (input.seed !== undefined && Number.isInteger(input.seed))
    form.append('seed', String(input.seed));
  // Auto must be explicit: omission inherits the saved profile's default.
  if (input.language) form.append('language', input.language);
  form.append('num_step', String(effectiveSamplingSteps(input.steps, targetEngine)));
  if (input.blendProfileId && input.blendWeight !== undefined) {
    form.append('blend_profile_id', input.blendProfileId);
    form.append('blend_weight', String(input.blendWeight));
  }
  if (input.verifySpeech) form.append('verify_speech', 'true');
  if (input.spellInitialisms) form.append('spell_initialisms', 'true');
  form.append('wav_bits', String(input.wavBits ?? 16));
  form.append('effect_preset', input.effectPreset ?? 'broadcast');
  if (targetEngine === 'caramel-2' && input.caramel) {
    form.append('emotion', input.caramel.tone);
    form.append('caramel_best_of', String(input.caramel.bestOf));
    form.append('caramel_schedule', input.caramel.schedule);
  }
  if (input.presetVoice) form.append('preset_voice', input.presetVoice);
  form.append('guidance_scale', String(input.cfg));
  form.append('speed', String(input.speed));
  form.append('denoise', String(input.denoise));
  form.append('t_shift', String(input.tShift));
  form.append('position_temperature', String(input.posTemp));
  form.append('class_temperature', String(input.classTemp));
  form.append('layer_penalty_factor', String(input.layerPenalty));
  form.append('postprocess_output', String(input.postprocess));
  // Join options go out only when set, so a default request is unchanged.
  if (input.paragraphGapMs) form.append('paragraph_gap_ms', String(input.paragraphGapMs));
  if (input.trimEngineSilence) form.append('trim_engine_silence', 'true');
  const duration = Number.parseFloat(input.duration);
  if (input.duration && Number.isFinite(duration)) form.append('duration', String(duration));

  if (input.profileId) {
    form.append('profile_id', input.profileId);
    // A manual correction overrides the saved transcript. Omit blank input so
    // whitespace cannot shadow the profile's existing reference text.
    if (input.refText?.trim()) form.append('ref_text', input.refText);
  } else if (input.refAudio) {
    const name =
      input.refAudioName ||
      (input.refAudio instanceof File ? input.refAudio.name : '') ||
      'audio.wav';
    form.append('ref_audio', input.refAudio, name);
    form.append('ref_text', input.refText ?? '');
  }

  const instruct = instructField(input);
  if (instruct) form.append('instruct', instruct);
  if (input.designRecipe !== undefined) {
    form.append('design_recipe', JSON.stringify(input.designRecipe));
  }
  if (input.emoVector) {
    form.append('emo_vector', JSON.stringify(input.emoVector));
  } else if (input.emoProfileId) {
    form.append('emo_profile_id', input.emoProfileId);
    if (input.emoAlpha !== undefined) form.append('emo_alpha', String(input.emoAlpha));
  } else if (input.emoText?.trim()) {
    form.append('emo_text', input.emoText.trim());
    if (input.emoAlpha !== undefined) form.append('emo_alpha', String(input.emoAlpha));
  }
  return form;
}

// ── Response ───────────────────────────────────────────────────────────────

function headerFloat(headers: Headers, name: string): number | null {
  const value = Number.parseFloat(headers.get(name) ?? '');
  return Number.isFinite(value) ? value : null;
}

function headerInt(headers: Headers, name: string): number | null {
  const value = Number.parseInt(headers.get(name) ?? '', 10);
  return Number.isInteger(value) ? value : null;
}

/** Everything `/generate` reports about a take rides in response headers. */
export function parseGenerateHeaders(headers: Headers): Omit<GenerateResult, 'blob'> {
  const review = headers.get('X-Speech-Review');
  let verification: unknown;
  if (review && review.length < 512) {
    try {
      verification = JSON.parse(review);
    } catch {
      /* Keep the audio if metadata is malformed. */
    }
  }
  const routingStatus = headers.get('X-OmniVoice-Routing');
  const droppedCount = headerInt(headers, 'X-OmniVoice-Dropped-Chunks');
  return {
    ...(verification ? { verification } : {}),
    id: headers.get('X-Audio-Id'),
    audioPath: headers.get('X-Audio-Path'),
    durationSeconds: headerFloat(headers, 'X-Audio-Duration'),
    genTimeSeconds: headerFloat(headers, 'X-Gen-Time'),
    seed: headerInt(headers, 'X-Seed'),
    routing: routingStatus
      ? { status: routingStatus, reason: headers.get('X-OmniVoice-Routing-Reason') ?? '' }
      : null,
    dropped:
      droppedCount !== null && droppedCount > 0
        ? { count: droppedCount, text: headers.get('X-OmniVoice-Dropped-Text') ?? '' }
        : null,
  };
}

async function readAudioBody(
  res: Response,
  onProgress?: (pct: number | null) => void,
): Promise<Blob> {
  if (!res.body) return res.blob();
  const contentLength = Number.parseInt(res.headers.get('Content-Length') ?? '0', 10);
  const reader = res.body.getReader();
  const chunks: Uint8Array[] = [];
  let received = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    received += value.length;
    if (contentLength > 0) onProgress?.(Math.round((received / contentLength) * 100));
  }
  return new Blob(chunks as BlobPart[], { type: 'audio/wav' });
}

export interface GenerateOptions {
  signal?: AbortSignal;
  /** Download progress 0..100 once Content-Length is known; never called otherwise. */
  onProgress?: (pct: number | null) => void;
}

export class StreamingPreviewError extends Error {
  readonly retryable: boolean;
  readonly terminal: boolean;
  /** Backend exception class name (never a message), or null when absent. */
  readonly errorClass: string | null;
  /** The backend needs no failure report from this client. */
  readonly diagnosticHandled: boolean;
  constructor(
    message: string,
    options: {
      retryable?: boolean;
      terminal?: boolean;
      errorClass?: unknown;
      diagnosticHandled?: unknown;
    } = {},
  ) {
    super(message);
    this.name = 'StreamingPreviewError';
    this.retryable = options.retryable === true;
    this.terminal = options.terminal === true;
    this.errorClass = typeof options.errorClass === 'string' ? options.errorClass : null;
    this.diagnosticHandled = options.diagnosticHandled === true;
  }
}

export function shouldFallbackToClassic(error: unknown): boolean {
  return error instanceof StreamingPreviewError && !error.retryable && !error.terminal;
}

interface StreamEvent {
  type: 'start' | 'chunk' | 'done' | 'warning' | 'progress' | 'error';
  sample_rate?: number;
  crossfade_ms?: number;
  total_chunks?: number;
  pcm?: string;
  id?: string;
  audio_path?: string;
  duration?: number;
  gen_time?: number;
  seed?: number;
  count?: number;
  text?: string[];
  detail?: string;
  code?: string;
  language?: string;
  docs_topic?: string;
  error_class?: unknown;
  diagnostic_handled?: unknown;
  terminal?: boolean;
  retryable?: boolean;
  percent?: number;
}

/** Stream PCM for immediate preview, then return the canonical saved WAV. */
export async function generateCloneStreaming(
  input: CloneGenerateInput,
  opts: GenerateOptions = {},
): Promise<GenerateResult> {
  const form = toGenerateForm(input);
  form.append('stream', 'true');
  const finishActivity = beginAppActivity('synthesis');
  let player: ReturnType<typeof createStreamingPreview> | null = null;
  let meta: StreamEvent | null = null;
  let dropped: GenerateResult['dropped'] = null;
  try {
    const response = await apiFetch('/generate', {
      method: 'POST',
      body: form,
      signal: opts.signal,
    });
    const headers = parseGenerateHeaders(response.headers);
    if (!response.body) throw new StreamingPreviewError('TTS stream has no response body');
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffered = '';
    let received = 0;
    let total = 0;
    const handle = (event: StreamEvent) => {
      if (event.type === 'start') {
        if (!event.sample_rate) throw new StreamingPreviewError('TTS stream has no sample rate');
        total = event.total_chunks ?? 0;
        player = createStreamingPreview(event.sample_rate, event.crossfade_ms);
      } else if (event.type === 'chunk') {
        if (!event.pcm || !player) throw new StreamingPreviewError('Invalid TTS audio chunk');
        player.appendPcm16Base64(event.pcm);
        received += 1;
        if (total > 0) opts.onProgress?.(Math.min(100, Math.round((received / total) * 100)));
      } else if (event.type === 'progress' && typeof event.percent === 'number') {
        opts.onProgress?.(Math.max(0, Math.min(100, event.percent)));
      } else if (event.type === 'warning' && event.count) {
        dropped = { count: event.count, text: (event.text ?? []).join(' | ') };
      } else if (event.type === 'done') {
        meta = event;
      } else if (event.type === 'error') {
        announceModelLicenceRequired(event);
        const message =
          languageRejectionMessage(event, i18next.t) ||
          generationFailureMessage(event, i18next.t) ||
          event.detail ||
          'TTS stream reported an error';
        const terminal =
          event.terminal === true ||
          ['[clone_ref_unusable]', '[clone_ref_too_long]', '[clone_ref_no_speech]'].some((marker) =>
            message.includes(marker),
          );
        throw new StreamingPreviewError(message, {
          retryable: event.retryable,
          terminal,
          errorClass: event.error_class,
          diagnosticHandled: event.diagnostic_handled,
        });
      }
    };
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffered += decoder.decode(value, { stream: true });
      let newline = buffered.indexOf('\n');
      while (newline >= 0) {
        const line = buffered.slice(0, newline).trim();
        buffered = buffered.slice(newline + 1);
        if (line) handle(JSON.parse(line) as StreamEvent);
        newline = buffered.indexOf('\n');
      }
    }
    buffered += decoder.decode();
    if (buffered.trim()) handle(JSON.parse(buffered) as StreamEvent);
    const completed = meta as StreamEvent | null;
    const activePlayer = player as ReturnType<typeof createStreamingPreview> | null;
    if (!completed?.audio_path) {
      throw new StreamingPreviewError('TTS stream ended without a completion event');
    }
    activePlayer?.finalize();
    let blob: Blob;
    try {
      const audio = await apiFetch('/audio/' + encodeURIComponent(completed.audio_path), {
        signal: opts.signal,
      });
      blob = await audio.blob();
    } catch (error) {
      throw new StreamingPreviewError(error instanceof Error ? error.message : String(error), {
        terminal: true,
      });
    }
    return {
      blob,
      id: completed.id ?? headers.id,
      audioPath: completed.audio_path,
      durationSeconds: completed.duration ?? null,
      genTimeSeconds: completed.gen_time ?? null,
      seed: completed.seed ?? headers.seed,
      routing: headers.routing,
      dropped,
    };
  } catch (error) {
    (player as ReturnType<typeof createStreamingPreview> | null)?.fail();
    if (error instanceof StreamingPreviewError || error instanceof ApiError || isAbortError(error))
      throw error;
    throw new StreamingPreviewError(error instanceof Error ? error.message : String(error));
  } finally {
    finishActivity();
  }
}

/** Synthesize one take through the classic whole-file path. */
export async function generateClone(
  input: CloneGenerateInput,
  opts: GenerateOptions = {},
): Promise<GenerateResult> {
  const form = toGenerateForm(input);
  const controller = new AbortController();
  const forwardAbort = (): void => controller.abort();
  if (opts.signal?.aborted) controller.abort();
  else opts.signal?.addEventListener('abort', forwardAbort, { once: true });
  // Outlasts the backend's own budget so its descriptive error always wins. A
  // budget read still in flight (just after connecting) is awaited briefly so
  // an operator-raised timeout is not missed.
  if (generateBudgetPending()) await generateBudgetSettled(2_000);
  let deadlineReached = false;
  const backstop = setTimeout(
    () => {
      deadlineReached = true;
      controller.abort();
    },
    generateAbortMs(input.text.length, reportedGenerateBudget(), input.verifySpeech === true),
  );
  const finishActivity = beginAppActivity('synthesis');
  try {
    const res = await apiFetch('/generate', {
      method: 'POST',
      body: form,
      signal: controller.signal,
    });
    const blob = await readAudioBody(res, opts.onProgress);
    return { blob, ...parseGenerateHeaders(res.headers) };
  } catch (error) {
    // Fetch uses AbortError for both cancellation and our internal deadline.
    // Keep actual caller cancellation local while reporting a stalled request.
    if (deadlineReached && !opts.signal?.aborted && isAbortError(error)) {
      const timeout = new Error(i18next.t('tts_errors.timeout'));
      timeout.name = 'TimeoutError';
      throw timeout;
    }
    throw error;
  } finally {
    finishActivity();
    clearTimeout(backstop);
    opts.signal?.removeEventListener('abort', forwardAbort);
  }
}
