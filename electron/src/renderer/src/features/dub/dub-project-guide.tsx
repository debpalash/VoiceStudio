import { compareNarration } from './dub-narration';
import {
  ArrowRightIcon,
  AudioLinesIcon,
  ChevronsRightIcon,
  CheckIcon,
  DownloadIcon,
  FilmIcon,
  LanguagesIcon,
  LoaderCircleIcon,
  MicIcon,
  TriangleAlertIcon,
  type LucideIcon,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { DubInfoTip } from './dub-info-tip';
import { segmentGenInputs } from '@shared/utils/segments';
import { hasCompleteTranslation } from '@shared/utils/multiLang';
import type { DubSession } from './dub-session';
import { dubGenerationKey, dubExportRevision } from './dub-generation-request';

export type DubGuideStep = 'source' | 'voice' | 'text' | 'audio' | 'export';
const STEPS: DubGuideStep[] = ['source', 'text', 'voice', 'audio', 'export'];
const STEP_ICONS: Record<DubGuideStep, LucideIcon> = {
  source: FilmIcon,
  text: LanguagesIcon,
  voice: MicIcon,
  audio: AudioLinesIcon,
  export: DownloadIcon,
};

/**
 * Projects generated before guided completion records have no request key.
 * Their saved per-segment audio fingerprints are the evidence instead: every
 * spoken line must have one, and the backend's incremental check (when the
 * page has it) must not report any line as changed since that render.
 */
function legacyAudioCurrent(
  session: DubSession,
  code: string,
  spoken: DubSession['segments'],
  staleIds?: readonly string[] | null,
) {
  const stored = session.fingerprintsByLang?.[code];
  return Boolean(
    !session.narration?.enabled &&
    stored &&
    spoken.length &&
    spoken.every((segment) => Boolean(stored[segment.id])) &&
    !staleIds?.length,
  );
}

export function dubGuideState(
  session: DubSession,
  code: string | undefined,
  staleIds?: readonly string[] | null,
) {
  const spoken = session.segments.filter((segment) => segment.text.trim());
  const source = Boolean(session.jobId && session.segments.length);
  const voice =
    source &&
    Boolean(code) &&
    ((!session.narration?.enabled && session.voiceMatch === 'source_slice') ||
      spoken.every((segment) => {
        const inputs = segmentGenInputs(segment);
        return Boolean(inputs.profile_id || inputs.instruct?.trim());
      }));
  // After a target-language subtitle import the lines hold that language, not
  // the media's, so only it counts as already-written target text.
  const textLanguages = session.subtitleTargetLang
    ? [session.subtitleTargetLang]
    : [session.sourceLanguage, session.sourceLang];
  const sameLanguage = Boolean(code && textLanguages.includes(code));
  const text =
    source && Boolean(code && (sameLanguage || hasCompleteTranslation(session.segments, code)));
  const record = code ? session.generatedRequestKeys?.[code] : undefined;
  const audio = Boolean(
    code &&
    session.tracks.includes(code) &&
    (record === undefined
      ? legacyAudioCurrent(session, code, spoken, staleIds)
      : record === dubGenerationKey(session, session.target, code)),
  );
  const exported = Boolean(
    audio && code && session.exportedRequestKeys?.[code] === dubExportRevision(session, code),
  );
  const script =
    (!session.narrationWanted || Boolean(session.narration?.enabled)) &&
    (!session.narration?.enabled ||
      compareNarration(session.narration.captions, session.segments).every((row) => row.matches));
  const completed = [source, text, (voice || audio) && script, audio, exported];
  const allComplete = completed.every(Boolean);
  let next = allComplete ? 4 : completed.findIndex((value) => !value);
  if (session.phase === 'generating') next = 3;
  else if (session.phase === 'translating') next = 1;
  else if (['preparing', 'transcribing', 'importing'].includes(session.phase)) next = 0;
  return {
    completed,
    textReady: text,
    voiceReady: voice,
    scriptReady: script,
    audioReady: audio,
    allComplete,
    next,
    nextStep: STEPS[next],
    running: !['idle', 'editing', 'done'].includes(session.phase),
  };
}

export function DubProjectGuide({
  session,
  code,
  onSelect,
  disabled,
  audioBlocked,
  audioActionBlocked,
  staleIds,
  onSkipToAudio,
}: {
  staleIds?: readonly string[] | null;
  /** Opens the generation review straight away, keeping the current voices. */
  onSkipToAudio?: () => void;
  session: DubSession;
  code: string | undefined;
  onSelect: (step: DubGuideStep) => void;
  disabled: boolean;
  audioBlocked?: string | null;
  audioActionBlocked?: boolean;
}) {
  const { t } = useTranslation();
  const state = dubGuideState(session, code, staleIds);
  const done = state.completed.filter(Boolean).length;
  const progress = t('dub.guide_progress', { amount: done });
  const blocked = state.nextStep === 'audio' && Boolean(audioBlocked);
  const continuable = !state.running && (state.nextStep === 'source' || state.nextStep === 'voice');
  // The text is ready and only casting is left: generating now keeps each
  // line's current voice, so the Voice step is optional (#4719).
  const skippable = Boolean(
    onSkipToAudio && !session.recovery && !audioActionBlocked &&
    !state.running &&
    state.nextStep === 'voice' &&
    state.textReady &&
    state.scriptReady &&
    !audioBlocked,
  );


  // Only surface the shortcut once the existing guide permits that destination.
  let shortcut: 'audio' | 'export' | undefined;
  if (!disabled && !state.running && !session.recovery) {
    if (state.nextStep === 'audio' && !audioBlocked && !audioActionBlocked) shortcut = 'audio';
    else if (state.nextStep === 'export' && state.audioReady) shortcut = 'export';
  }
  const actionStep = shortcut ?? (continuable ? state.nextStep : undefined);
  const actionLabel =
    shortcut === 'audio'
      ? t('dub.guide_skip_to_audio')
      : shortcut === 'export'
        ? t('dub.guide_skip_to_export')
        : t('dub.guide_continue');
  return (
    <nav
      aria-label={t('dub.guide_title')}
      data-slot="dub-guide"
      // Opaque, so setup scrolling under it never shows through when it sticks.
      className="@container/guide shrink-0 border-b border-border bg-[color-mix(in_oklab,var(--muted)_10%,var(--background))] pb-3"
    >
      {/* The same height as the Preview and Transcript headers beside it. */}
      <div
        data-dock-handle=""
        className="mb-2 flex min-h-10 items-center gap-1.5 border-b border-border bg-card/50 px-3 py-1 text-xs"
      >
        <span role="status" aria-atomic="true" className="min-w-0 truncate text-sm font-semibold">
          {state.allComplete ? (
            t('dub.guide_all_done')
          ) : (
            <>
              {t('dub.guide_next')} {t('dub.guide_' + state.nextStep)}
            </>
          )}
        </span>
        {/* The step's how-to is one hover, focus or tap away. */}
        {!state.allComplete && <DubInfoTip text={t('dub.guide_' + state.nextStep + '_hint')} />}
        <span
          className="ml-auto tabular-nums text-muted-foreground"
          title={progress}
          aria-label={progress}
        >
          {done}/{STEPS.length}
        </span>
      </div>
      {/* One row of step icons: the header already names the next step, and
          each icon carries its name and state for hover and screen readers. */}
      <ol className="flex items-start px-4">
        {STEPS.map((step, index) => {
          const done = state.completed[index];
          const current = index === state.next;
          const Icon = STEP_ICONS[step];
          const status = t(
            done
              ? 'dub.guide_complete'
              : current
                ? state.running
                  ? 'dub.guide_running'
                  : 'dub.guide_now'
                : 'dub.guide_pending',
          );
          return (
            <li key={step} className="flex min-w-0 flex-1 items-start last:flex-none">
              <button
                type="button"
                aria-label={t('dub.guide_' + step) + ' · ' + status}
                title={t('dub.guide_' + step) + ' · ' + status}
                onClick={() => onSelect(step)}
                disabled={
                  disabled || index > state.next || (step === 'audio' && audioActionBlocked)
                }
                aria-current={current ? 'step' : undefined}
                className="group flex shrink-0 flex-col items-center gap-1 rounded-md text-[10px] outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default"
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    'grid size-7 place-items-center rounded-full border transition-colors',
                    done
                      ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-600 dark:text-emerald-400'
                      : current
                        ? 'border-primary bg-primary/15 text-primary ring-2 ring-primary/20'
                        : 'border-border/60 bg-muted/40 text-muted-foreground',
                  )}
                >
                  {done ? (
                    <CheckIcon className="size-3.5" />
                  ) : current && state.running ? (
                    <LoaderCircleIcon className="size-3.5 animate-spin" />
                  ) : (
                    <Icon className="size-3.5" />
                  )}
                </span>
                {/* One word per step; the full name is in the tooltip. */}
                <span
                  aria-hidden="true"
                  className={cn(
                    'max-w-16 truncate leading-tight',
                    current ? 'font-medium text-primary' : 'text-muted-foreground',
                  )}
                >
                  {t('dub.guide_short_' + step)}
                </span>
              </button>
              {index < STEPS.length - 1 && (
                <span
                  aria-hidden="true"
                  className={cn(
                    'mx-1 mt-3.5 h-px min-w-2 flex-1',
                    done ? 'bg-emerald-500/40' : 'bg-border/70',
                  )}
                />
              )}
            </li>
          );
        })}
      </ol>
      {(blocked || actionStep) && (
        <div className="mt-2 flex items-center gap-2 px-4">
          {blocked && (
            // Why audio cannot start yet, in full: in batch mode this is the only place.
            <p className="flex min-w-0 flex-1 items-start gap-1.5 text-xs text-warning">
              <TriangleAlertIcon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
              <span className="break-words">{audioBlocked}</span>
            </p>
          )}
          {skippable && (
            <Button
              size="xs"
              variant="ghost"
              className="ml-auto"
              disabled={disabled}
              onClick={onSkipToAudio}
            >
              {t('dub.guide_skip_to_audio')}
              <ChevronsRightIcon />
            </Button>
          )}
          {actionStep && (
            <Button
              size="xs"
              variant="secondary"
              className={skippable ? undefined : 'ml-auto'}
              disabled={disabled}
              onClick={() => onSelect(actionStep)}
            >
              {actionLabel}
              <ArrowRightIcon />
            </Button>
          )}
        </div>
      )}
    </nav>
  );
}
