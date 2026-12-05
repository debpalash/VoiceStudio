import { compareNarration } from './dub-narration';
import { ArrowRightIcon, CheckIcon, LoaderCircleIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { segmentGenInputs } from '@shared/utils/segments';
import { hasCompleteTranslation } from '@shared/utils/multiLang';
import type { DubSession } from './dub-session';
import { dubGenerationKey, dubExportRevision } from './dub-generation-request';

export type DubGuideStep = 'source' | 'voice' | 'text' | 'audio' | 'export';
const STEPS: DubGuideStep[] = ['source', 'text', 'voice', 'audio', 'export'];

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
    spoken.every((segment) => {
      const inputs = segmentGenInputs(segment);
      return Boolean(inputs.profile_id || inputs.instruct?.trim());
    });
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
  const completed = [source, text, voice && script, audio, exported];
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
}: {
  staleIds?: readonly string[] | null;
  session: DubSession;
  code: string | undefined;
  onSelect: (step: DubGuideStep) => void;
  disabled: boolean;
  audioBlocked?: string | null;
  audioActionBlocked?: boolean;
}) {
  const { t } = useTranslation();
  const state = dubGuideState(session, code, staleIds);
  return (
    <nav
      aria-label={t('dub.guide_title')}
      className="@container/guide shrink-0 border-b border-border/50 bg-muted/10 pb-3"
    >
      {/* The same height as the Preview and Transcript headers beside it. */}
      <div className="mb-2 flex min-h-10 flex-wrap items-center justify-between gap-x-2 border-b border-border/50 bg-card/50 px-3 py-1 text-xs">
        <span role="status" aria-atomic="true" className="text-sm font-semibold">
          {state.allComplete ? (
            t('dub.guide_all_done')
          ) : (
            <>
              {t('dub.guide_next')} {t('dub.guide_' + state.nextStep)}
            </>
          )}
        </span>
        <span className="text-muted-foreground">
          {t('dub.guide_progress', { amount: state.completed.filter(Boolean).length })}
        </span>
      </div>
      <ol className="flex flex-col gap-px px-4 @min-[26rem]/guide:flex-row @min-[26rem]/guide:gap-1">
        {STEPS.map((step, index) => {
          const done = state.completed[index];
          const current = index === state.next;
          return (
            <li key={step} className="min-w-0 flex-1">
              <button
                type="button"
                aria-label={
                  t('dub.guide_' + step) +
                  ' · ' +
                  t(
                    done
                      ? 'dub.guide_complete'
                      : current
                        ? state.running
                          ? 'dub.guide_running'
                          : 'dub.guide_now'
                        : 'dub.guide_pending',
                  )
                }
                title={t('dub.guide_' + step)}
                onClick={() => onSelect(step)}
                disabled={
                  disabled || index > state.next || (step === 'audio' && audioActionBlocked)
                }
                aria-current={current ? 'step' : undefined}
                className={cn(
                  'flex h-full w-full flex-row items-center gap-2 @min-[26rem]/guide:flex-col @min-[26rem]/guide:items-start @min-[34rem]/guide:flex-row @min-[34rem]/guide:items-center @min-[34rem]/guide:gap-1.5 border-s-2 @min-[26rem]/guide:border-s-0 @min-[26rem]/guide:border-b-2 px-1 py-1 text-start text-xs disabled:cursor-default',
                  done
                    ? 'border-primary/50'
                    : current
                      ? 'border-primary text-primary'
                      : 'border-transparent text-muted-foreground',
                )}
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    'mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full text-[10px]',
                    done ? 'bg-emerald-500/20 text-emerald-600 dark:text-emerald-400' : 'bg-muted',
                  )}
                >
                  {done ? (
                    <CheckIcon className="size-3" />
                  ) : current && state.running ? (
                    <LoaderCircleIcon className="size-3 animate-spin" />
                  ) : (
                    index + 1
                  )}
                </span>
                <span className="min-w-0">
                  <span className="block break-words font-medium leading-tight">
                    {t('dub.guide_' + step)}
                  </span>
                  <span className="sr-only">
                    {t(
                      done
                        ? 'dub.guide_complete'
                        : current
                          ? state.running
                            ? 'dub.guide_running'
                            : 'dub.guide_now'
                          : 'dub.guide_pending',
                    )}
                  </span>
                </span>
              </button>
            </li>
          );
        })}
      </ol>
      <div className="mt-2 flex items-center gap-2 px-4">
        <p className="min-w-0 flex-1 text-xs text-muted-foreground">
          {state.nextStep === 'audio' && audioBlocked
            ? audioBlocked
            : t('dub.guide_' + state.nextStep + '_hint')}
        </p>
        {!state.running && (state.nextStep === 'source' || state.nextStep === 'voice') && (
          <Button
            size="xs"
            variant="secondary"
            disabled={disabled}
            onClick={() => onSelect(state.nextStep)}
          >
            {t('dub.guide_continue')}
            <ArrowRightIcon />
          </Button>
        )}
      </div>
    </nav>
  );
}
