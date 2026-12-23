import { restoreExportPreferences } from './dub-export';
import { restoreCuePlayback } from './dub-cue-playback';
import type { DubSession } from './dub-session';
import { DUB_INPUT_ISSUES } from './dub-input-issue';
import { LANG_CODES } from '@shared/utils/languages';
export const DUB_DRAFT_KEY = 'voicestudio.dub.session.v1';

function isProviderErrorText(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    (/error\s+5\d\d\s*\(server error\)/i.test(value) ||
      /that's an error\.?.*please try again later/i.test(value) ||
      /^\s*<!doctype\s+html/i.test(value) ||
      /^\s*<html[\s>]/i.test(value))
  );
}

/** A saved phase describes interrupted work, never proof that a job is still running. */
export function restoreDubDraft(raw: string | null, defaults: DubSession): DubSession {
  try {
    const value = JSON.parse(raw || 'null');
    if (!value || typeof value !== 'object' || !Array.isArray(value.segments)) return defaults;
    const safeId = (id: unknown) =>
      typeof id === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(id) ? id : null;
    const target = typeof value.target === 'string' ? value.target : defaults.target;
    const targetCode = LANG_CODES.find((language) => language.label === target)?.code;
    const segments = value.segments
      .filter((segment: unknown) => {
        if (!segment || typeof segment !== 'object') return false;
        const s = segment as Record<string, unknown>;
        return (
          typeof s.id === 'string' &&
          typeof s.text === 'string' &&
          Number.isFinite(s.start) &&
          Number.isFinite(s.end) &&
          Number(s.start) >= 0 &&
          Number(s.end) > Number(s.start)
        );
      })
      .map((segment: DubSession['segments'][number]) => {
        const textOriginal =
          typeof segment.text_original === 'string' ? segment.text_original : segment.text;
        const invalidOutputError = 'translation provider returned invalid output';
        const invalidActiveText = isProviderErrorText(segment.text);
        const translateErrors = { ...segment.translate_errors };
        const translations = Object.fromEntries(
          Object.entries(segment.translations || {}).filter(([language, text]) => {
            if (!isProviderErrorText(text)) return true;
            translateErrors[language] = invalidOutputError;
            return false;
          }),
        );
        if (invalidActiveText && targetCode) translateErrors[targetCode] = invalidOutputError;
        const rejectedProviderOutput =
          invalidActiveText ||
          Object.keys(translations).length !== Object.keys(segment.translations || {}).length;
        // Preserve the active legacy failure when introducing a per-language map.
        if (
          rejectedProviderOutput &&
          !segment.translate_errors &&
          segment.translate_error &&
          targetCode &&
          !translateErrors[targetCode]
        ) {
          translateErrors[targetCode] = segment.translate_error;
        }
        const agentGeneratedLangs = [
          ...(Array.isArray(segment.agent_generated_langs) ? segment.agent_generated_langs : []),
          ...(typeof segment.agent_generated_lang === 'string'
            ? [segment.agent_generated_lang]
            : []),
        ].filter(
          (language, index, all) =>
            typeof language === 'string' &&
            /^[a-zA-Z]{2,3}(-[a-zA-Z0-9]+)?$/.test(language) &&
            typeof translations[language] === 'string' &&
            all.indexOf(language) === index,
        );
        const activeAgentLanguage =
          typeof segment.agent_generated_lang === 'string' &&
          agentGeneratedLangs.includes(segment.agent_generated_lang)
            ? segment.agent_generated_lang
            : undefined;
        const silent = Array.isArray(segment.silentTranslationLanguages)
          ? [...new Set(segment.silentTranslationLanguages.filter(
            (language) => typeof language === 'string' && translations[language] === '',
          ))]
          : [];
        return {
          ...segment,
          text: invalidActiveText ? textOriginal : segment.text,
          text_original: textOriginal,
          translations: Object.keys(translations).length ? translations : undefined,
          silentTranslationLanguages: silent.length ? silent : undefined,
          agent_generated_lang: activeAgentLanguage,
          agent_generated_langs: agentGeneratedLangs.length ? agentGeneratedLangs : undefined,
          translate_error: rejectedProviderOutput ? invalidOutputError : segment.translate_error,
          translate_errors: Object.keys(translateErrors).length
            ? translateErrors
            : segment.translate_errors,
        };
      });
    const taskId = safeId(value.taskId);
    const jobId = safeId(value.jobId);
    const tracks: string[] = Array.isArray(value.tracks)
      ? value.tracks.filter((track: unknown): track is string => typeof track === 'string')
      : [];
    const phase = value.phase === 'done' ? 'done' : segments.length ? 'editing' : 'idle';
    const prior = value.recovery || value.phase;
    const recovery =
      jobId && prior === 'transcribing'
        ? 'transcribing'
        : jobId && taskId && (prior === 'preparing' || prior === 'generating')
          ? prior
          : null;
    return {
      ...defaults,
      project:
        value.project &&
        typeof value.project.id === 'string' &&
        typeof value.project.name === 'string'
          ? value.project
          : undefined,
      jobId,
      narration: (() => {
        const raw = value.narration;
        if (
          !raw ||
          typeof raw.language !== 'string' ||
          !Array.isArray(raw.captions) ||
          !Array.isArray(raw.blocks)
        )
          return undefined;
        const restore = (rows: unknown[]) =>
          restoreDubDraft(JSON.stringify({ segments: rows, target }), {
            ...defaults,
            narration: undefined,
          }).segments;
        const captions = restore(raw.captions),
          blocks = restore(raw.blocks);
        if (
          !captions.length ||
          !blocks.length ||
          captions.length !== raw.captions.length ||
          blocks.length !== raw.blocks.length
        )
          return undefined;
        return {
          enabled: raw.enabled === true,
          language: raw.language,
          captions,
          blocks,
          sourceKey: typeof raw.sourceKey === 'string' ? raw.sourceKey : '',
          previousTiming: typeof raw.previousTiming === 'string' ? raw.previousTiming : undefined,
        };
      })(),
      subtitleOnly: value.subtitleOnly === true,
      skipTranscription: value.skipTranscription === true,
      narrationWanted: value.narrationWanted === true,
      listenedRequestKeys:
        value.listenedRequestKeys && typeof value.listenedRequestKeys === 'object'
          ? value.listenedRequestKeys
          : undefined,
      separateBackground:
        typeof value.separateBackground === 'boolean' ? value.separateBackground : undefined,
      subtitleTargetLang:
        typeof value.subtitleTargetLang === 'string' ? value.subtitleTargetLang : undefined,
      taskId,
      phase,
      recovery,
      segments,
      filename: typeof value.filename === 'string' ? value.filename : '',
      // A rejected file keeps its Change file prompt after a reload.
      inputIssue: (DUB_INPUT_ISSUES as readonly unknown[]).includes(value.inputIssue)
        ? value.inputIssue
        : null,
      duration:
        Number.isFinite(value.duration) && Number(value.duration) > 0
          ? Number(value.duration)
          : Math.max(0, ...segments.map((segment: DubSession['segments'][number]) => segment.end)),
      sourceLang: typeof value.sourceLang === 'string' ? value.sourceLang : '',
      inputType: value.inputType === 'audio' ? 'audio' : 'video',
      tracks,
      cuePlaybackByLang: restoreCuePlayback(value.cuePlaybackByLang, tracks, segments),
      publishedRevisionByLang: Object.fromEntries(tracks.flatMap((track) => {
        const revision = value.publishedRevisionByLang?.[track];
        return typeof revision === 'string' && /^[A-Za-z0-9._-]{1,128}$/.test(revision)
          ? [[track, revision]]
          : [];
      })),
      timingStrategy: ['concise', 'smart_fit', 'stretch_video', 'strict_slot'].includes(
        value.timingStrategy,
      )
        ? value.timingStrategy
        : 'strict_slot',
      verifySpeech: value.verifySpeech === true,
      autoFitOverflow: value.autoFitOverflow === true,
      voiceMatch:
        value.voiceMatch === 'consistent' || value.voiceMatch === 'source_slice'
          ? value.voiceMatch
          : 'per_line',
      generatedTiming: ['concise', 'smart_fit', 'stretch_video', 'strict_slot'].includes(
        value.generatedTiming,
      )
        ? value.generatedTiming
        : undefined,
      pendingTiming: ['concise', 'smart_fit', 'stretch_video', 'strict_slot'].includes(
        value.pendingTiming,
      )
        ? value.pendingTiming
        : undefined,
      lastGenerationError:
        value.lastGenerationError &&
        typeof value.lastGenerationError === 'object' &&
        typeof value.lastGenerationError.code === 'string' &&
        typeof value.lastGenerationError.reason === 'string' &&
        typeof value.lastGenerationError.language === 'string' &&
        typeof value.lastGenerationError.revision === 'string'
          ? {
              code: value.lastGenerationError.code.slice(0, 100),
              reason: value.lastGenerationError.reason.slice(0, 2000),
              language: value.lastGenerationError.language.slice(0, 100),
              revision: value.lastGenerationError.revision.slice(0, 100),
              segment_id:
                typeof value.lastGenerationError.segment_id === 'string'
                  ? value.lastGenerationError.segment_id.slice(0, 200)
                  : undefined,
              ...(value.lastGenerationError.lines &&
              typeof value.lastGenerationError.lines === 'object'
                ? {
                    lines: Object.fromEntries(
                      Object.entries(value.lastGenerationError.lines).filter(
                        (entry): entry is [string, string] =>
                          typeof entry[1] === 'string' && entry[1].length <= 100,
                      ),
                    ),
                  }
                : {}),
            }
          : undefined,
      exportedRequestKeys:
        value.exportedRequestKeys && typeof value.exportedRequestKeys === 'object'
          ? Object.fromEntries(
              Object.entries(value.exportedRequestKeys).filter(
                (entry): entry is [string, string] =>
                  typeof entry[1] === 'string' && entry[1].length < 3000,
              ),
            )
          : {},
      pendingRequestKey:
        typeof value.pendingRequestKey === 'string' ? value.pendingRequestKey : undefined,
      generatedRequestKeys:
        value.generatedRequestKeys && typeof value.generatedRequestKeys === 'object'
          ? Object.fromEntries(
              Object.entries(value.generatedRequestKeys).filter(
                (entry): entry is [string, string] =>
                  typeof entry[1] === 'string' && entry[1].length < 100,
              ),
            )
          : {},
      fingerprintsByLang:
        value.fingerprintsByLang &&
        typeof value.fingerprintsByLang === 'object' &&
        !Array.isArray(value.fingerprintsByLang)
          ? Object.fromEntries(
              Object.entries(value.fingerprintsByLang).flatMap(([language, hashes]) => {
                if (!hashes || typeof hashes !== 'object' || Array.isArray(hashes)) return [];
                const entries = Object.entries(hashes).filter(
                  (entry): entry is [string, string] => typeof entry[1] === 'string',
                );
                return entries.length ? [[language, Object.fromEntries(entries)]] : [];
              }),
            )
          : {},
      sourceLanguage:
        typeof value.sourceLanguage === 'string' &&
        /^[a-zA-Z]{2,3}(-[a-zA-Z0-9]+)?$/.test(value.sourceLanguage)
          ? value.sourceLanguage
          : undefined,
      numSpeakers:
        Number.isInteger(value.numSpeakers) && value.numSpeakers >= 1 && value.numSpeakers <= 20
          ? value.numSpeakers
          : undefined,
      steps:
        Number.isInteger(value.steps) && value.steps >= 8 && value.steps <= 64
          ? value.steps
          : undefined,
      guidance:
        Number.isFinite(value.guidance) && value.guidance >= 0 && value.guidance <= 4
          ? value.guidance
          : undefined,
      speed:
        Number.isFinite(value.speed) && value.speed >= 0.5 && value.speed <= 2
          ? value.speed
          : undefined,
      instruct: typeof value.instruct === 'string' ? value.instruct : undefined,
      fitOptions:
        value.fitOptions && typeof value.fitOptions === 'object' && !Array.isArray(value.fitOptions)
          ? Object.fromEntries(
              Object.entries(value.fitOptions).filter(([key, item]) => {
                if (key === 'allow_video_retime') return typeof item === 'boolean';
                if (typeof item !== 'number' || !Number.isFinite(item)) return false;
                if (key === 'gap_guard_s') return item >= 0;
                if (key === 'min_audio_rate') return item >= 0.5 && item <= 1;
                return (
                  ['max_audio_only_rate', 'audio_rate_cap', 'video_slow_cap'].includes(key) &&
                  item >= 1
                );
              }),
            )
          : undefined,
      exportOptions: restoreExportPreferences(value.exportOptions),
      translationFallback: value.translationFallback === true,
      dialectIgnored: value.dialectIgnored === true,
      dialectUsed:
        value.dialectIgnored === true &&
        typeof value.dialectUsed === 'string' &&
        /^[a-zA-Z]{2,3}-[a-zA-Z]{2,4}$/.test(value.dialectUsed)
          ? value.dialectUsed
          : undefined,
      quality: ['fast', 'autofit', 'cinematic', 'agent'].includes(value.quality)
        ? value.quality
        : defaults.quality,
      agentCli: ['codex', 'claude', 'opencode', 'pi'].includes(value.agentCli)
        ? value.agentCli
        : undefined,
      autoGlossary:
        typeof value.autoGlossary === 'boolean' ? value.autoGlossary : defaults.autoGlossary,
      reflectPass:
        typeof value.reflectPass === 'boolean' ? value.reflectPass : defaults.reflectPass,
      condenseSuggest:
        typeof value.condenseSuggest === 'boolean'
          ? value.condenseSuggest
          : defaults.condenseSuggest,
      translationInstructions:
        typeof value.translationInstructions === 'string'
          ? value.translationInstructions.slice(0, 5000)
          : undefined,
      dialect:
        typeof value.dialect === 'string' && /^[a-zA-Z]{2,3}-[a-zA-Z]{2,4}$/.test(value.dialect)
          ? value.dialect
          : undefined,
      target,
      multiTargets: Array.isArray(value.multiTargets)
        ? value.multiTargets.filter((item: unknown): item is { lang: string; code: string } =>
            Boolean(
              item &&
              typeof item === 'object' &&
              typeof (item as Record<string, unknown>).lang === 'string' &&
              typeof (item as Record<string, unknown>).code === 'string' &&
              /^[a-zA-Z]{2,3}(-[a-zA-Z0-9]+)?$/.test(
                (item as Record<string, unknown>).code as string,
              ),
            ),
          )
        : defaults.multiTargets,
    };
  } catch {
    return defaults;
  }
}
