import { useMemo, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import {
  AudioLinesIcon,
  FilmIcon,
  FolderOpenIcon,
  LoaderCircleIcon,
  TriangleAlertIcon,
} from 'lucide-react';
import { videoSource } from '@/components/media-player';
import { Button } from '@/components/ui/button';
import { VideoPlayer } from '@/components/video-player';
import { WaveformPlayer } from '@/components/waveform-player';
import { cn } from '@/lib/utils';
import { DUB_INPUT_ISSUE_KEYS } from './dub-input-issue';
import type { DubSession } from './dub-session';
import { compactSourceLabel } from './dub-source-row';

const STEPS = ['dub.upload_transcribe', 'dub.translate', 'dub.generate_dub'] as const;

/** One compact line for the three steps; the numbered sidebar holds their controls. */
export function DubProgress({
  current,
  busy,
  skipTranscription = false,
  skipTranslation = false,
}: {
  current: number;
  busy?: boolean;
  skipTranscription?: boolean;
  skipTranslation?: boolean;
}) {
  const { t } = useTranslation();
  const steps = [
    skipTranscription ? 'dub.prepare_project' : STEPS[0],
    skipTranslation ? 'dub.srt_in_target' : STEPS[1],
    STEPS[2],
  ];
  return (
    <ol className="flex min-w-0 flex-wrap items-center justify-center gap-x-1 gap-y-1 text-xs text-muted-foreground">
      {steps.map((label, index) => {
        const active = index === current;
        return (
          <li key={label} className="flex min-w-0 items-center gap-1">
            {index > 0 && (
              <span aria-hidden="true" className="px-1 text-border">
                /
              </span>
            )}
            <span
              aria-current={active ? 'step' : undefined}
              className={cn(
                'flex items-center gap-1.5 rounded-full px-2 py-0.5',
                active && 'bg-primary/10 font-medium text-primary',
                index < current && 'text-foreground/80',
              )}
            >
              {active && busy ? (
                <LoaderCircleIcon
                  aria-hidden="true"
                  className="size-3 animate-spin motion-reduce:animate-none"
                />
              ) : (
                <span aria-hidden="true" className="tabular-nums">
                  {index + 1}
                </span>
              )}
              {t(label)}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

/**
 * The main pane before there are segments: the welcome placeholder when no
 * source is loaded, otherwise the loaded source with its preview and status.
 */
export function DubEmptyState({
  session,
  busy,
  localPreview,
  demo,
  preparation,
  onChangeFile,
  onTranscribe,
}: {
  session: DubSession;
  busy: boolean;
  /** Object URL of the file picked in this window, when the sidebar shows no preview. */
  localPreview?: string;
  /** The sample comparison, shown only while nothing is loaded. */
  demo?: ReactNode;
  preparation?: ReactNode;
  onChangeFile: () => void;
  /** Transcribes the prepared source; given when it has no transcript yet. */
  onTranscribe?: () => void;
}) {
  const { t } = useTranslation();
  const video = useMemo(
    () =>
      localPreview && session.inputType === 'video'
        ? videoSource(localPreview, session.filename, 'video/mp4')
        : null,
    [localPreview, session.filename, session.inputType],
  );
  if (!session.jobId)
    return (
      <div className="mx-auto w-full max-w-3xl space-y-4 px-1 pb-6 pt-[clamp(0.75rem,4vh,3rem)]">
        <header className="flex items-center gap-4">
          <span className="grid size-10 shrink-0 place-items-center rounded-xl border border-primary/20 bg-primary/10 text-primary">
            <FilmIcon aria-hidden="true" className="size-5" />
          </span>
          <h2 className="text-xl font-semibold tracking-tight">{t('dub.video_dubbing_studio')}</h2>
        </header>
        {preparation}
        {demo && (
          <details
            className="rounded-xl border border-border/60"
            onToggle={(event) => {
              if (!event.currentTarget.open)
                event.currentTarget
                  .querySelectorAll<HTMLMediaElement>('audio, video')
                  .forEach((media) => media.pause());
            }}
          >
            <summary className="cursor-pointer rounded-xl px-4 py-3 text-sm font-medium hover:bg-muted/40 focus-visible:outline-ring">
              {t('demo.dubbing_title')}
            </summary>
            <div className="px-2 pb-2">{demo}</div>
          </details>
        )}
      </div>
    );
  const issue = session.inputIssue;
  return (
    <div
      data-slot="dub-source-status"
      className="mx-auto flex w-full max-w-3xl flex-col items-center gap-4 py-6 text-center"
    >
      {video && (
        <div className="w-full overflow-hidden rounded-xl border border-border/40 bg-black/80">
          <VideoPlayer src={video} source="dub-source-preview" load="visible" />
        </div>
      )}
      {localPreview && session.inputType === 'audio' && (
        <WaveformPlayer
          src={localPreview}
          source="dub-source-preview"
          durationHint={session.duration || undefined}
          className="w-full"
        />
      )}
      <div className="min-w-0 max-w-full space-y-1">
        <h2 className="truncate text-base font-semibold" title={session.filename}>
          {compactSourceLabel(session.filename)}
        </h2>
        {!busy && issue && (
          <p role="status" className="flex items-center justify-center gap-1.5 text-sm">
            <TriangleAlertIcon aria-hidden="true" className="size-4 shrink-0 text-warning" />
            {t(DUB_INPUT_ISSUE_KEYS[issue])}
          </p>
        )}
      </div>
      {issue && !busy && (
        <Button size="sm" variant="outline" onClick={onChangeFile}>
          <FolderOpenIcon />
          {t('dub.change_file')}
        </Button>
      )}
      {!issue && !busy && onTranscribe && (
        // A transcription that was cancelled or never finished: the source is
        // already prepared, so it continues from there.
        <Button size="sm" onClick={onTranscribe}>
          <AudioLinesIcon />
          {t('dub.retry_transcription')}
        </Button>
      )}
      <DubProgress
        current={0}
        busy={busy}
        skipTranscription={session.skipTranscription}
        skipTranslation={Boolean(session.subtitleTargetLang)}
      />
    </div>
  );
}
