import { LoaderCircleIcon, MicIcon, SquareIcon, UploadCloudIcon } from 'lucide-react';
import { useStore } from '@tanstack/react-store';
import { useCallback, useEffect, useId, useRef, useState, type DragEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { TrimAudio } from '@/features/gallery/trim-audio';
import { Dialog, DialogContent } from '@/components/ui/dialog';
import { RecordingInputs } from '@/components/recording-inputs';
import { useRecording } from '@/hooks/use-recording';
import { useEngines } from '@/hooks/use-engines';
import { CLONE_MAX_SECONDS, REF_HARD_MAX_SECONDS } from '@/lib/api/generate';
import { probeAudioDuration } from '@/lib/audio/probe';
import { referenceUsageNote } from '@/lib/reference-usage';
import {
  recordingBusyStore,
  reserveReference,
  setReferenceFile,
  type ReferenceReservation,
} from '@/lib/store/reference';
import { cn } from '@/lib/utils';

const ACCEPT = 'audio/*,.mp3,.wav,.m4a,.flac,.ogg,.aac,.webm';
const AUDIO_EXT = /\.(mp3|wav|m4a|flac|ogg|aac|webm)$/i;
const LEVEL_THRESHOLD = 0.025;

function isAudioFile(file: File): boolean {
  return file.type.startsWith('audio/') || AUDIO_EXT.test(file.name);
}

/** Resolves true once the clip is in use; false when refused, superseded or being trimmed. */
type IngestFn = (file: File | null) => Promise<boolean>;

/** Receives an accepted clip instead of the composer's shared reference. */
export type AcceptReference = (file: File, durationSeconds: number | null) => void;

// The trimmer decodes the whole file in the renderer: full quality up to ten
// minutes, a lower rate up to an hour, and nothing that could exhaust memory.
const FULL_RATE_SOURCE_SECONDS = 600;
const MAX_TRIM_SOURCE_SECONDS = 3600;
const MAX_TRIM_SOURCE_BYTES = 1024 ** 3;

interface PendingTrim {
  file: File;
  seconds: number;
  /** False once a later pick or a saved voice replaced this one. */
  isCurrent: () => boolean;
}

/**
 * The one way in for a reference clip, uploaded, dropped or recorded. A clip
 * over the recommended length opens the trimmer instead of being refused.
 * Without `onAccept` the clip becomes the composer's reference; with it (the
 * saved-profile editor) the clip is handed back.
 */
function useIngest(onAccept?: AcceptReference) {
  const { t } = useTranslation();
  const [trimming, setTrimming] = useState<PendingTrim | null>(null);
  const [accepting, setAccepting] = useState<PendingTrim | null>(null);
  // Recording and uploading exclude each other, so neither can start while the
  // other is still delivering a clip.
  const recording = useStore(recordingBusyStore);
  const [checking, setChecking] = useState(false);
  // Monotonic pick token: a slow probe for an earlier clip must never replace
  // (or toast over) a later one, whichever way either came in.
  const latestPick = useRef(0);
  const reservation = useRef<ReferenceReservation | null>(null);
  const retire = useCallback(() => {
    latestPick.current += 1;
    reservation.current?.release();
    reservation.current = null;
    setChecking(false);
    setTrimming(null);
  }, []);
  // Leaving the picker (a clip was accepted, or the user cancelled) retires
  // every probe still running, so none can replace the choice afterwards.
  useEffect(() => retire, [retire]);

  const refuse = (seconds: number) =>
    toast.error(
      t('tts_errors.too_long', {
        duration: Number(seconds.toFixed(6)),
        max: REF_HARD_MAX_SECONDS,
      }),
    );

  const commit = (file: File, seconds: number | null) => {
    if (onAccept) onAccept(file, seconds);
    else void setReferenceFile(file, seconds);
  };

  // One cut per trimmer session; a session left behind never blocks the next.
  const accept = async (file: File, session: PendingTrim) => {
    if (accepting === session) return;
    setAccepting(session);
    try {
      const durationSeconds = await probeAudioDuration(file, REF_HARD_MAX_SECONDS);
      if (!session.isCurrent()) return;
      if (durationSeconds !== null && durationSeconds > REF_HARD_MAX_SECONDS) {
        refuse(durationSeconds);
        return;
      }
      setTrimming(null);
      commit(file, durationSeconds);
    } finally {
      setAccepting((current) => (current === session ? null : current));
    }
  };

  const ingest: IngestFn = async (file) => {
    if (!file) return false;
    // A file that cannot be used must not retire one that can.
    if (!isAudioFile(file)) {
      toast.error(t('clone.unsupported_audio'));
      return false;
    }
    retire();
    const pick = latestPick.current;
    setChecking(true);
    const claim = onAccept ? null : reserveReference();
    reservation.current = claim;
    const isCurrent = () => pick === latestPick.current && (claim?.isCurrent() ?? true);
    const seconds = await probeAudioDuration(file, REF_HARD_MAX_SECONDS);
    if (pick === latestPick.current) setChecking(false);
    if (!isCurrent()) return false;
    if (
      seconds !== null &&
      seconds > CLONE_MAX_SECONDS &&
      seconds <= MAX_TRIM_SOURCE_SECONDS &&
      file.size <= MAX_TRIM_SOURCE_BYTES
    ) {
      setTrimming({ file, seconds, isCurrent });
      return false;
    }
    // Short enough to use whole, even when too big to decode here.
    if (seconds === null || seconds <= REF_HARD_MAX_SECONDS) {
      commit(file, seconds);
      return true;
    }
    retire();
    refuse(seconds);
    return false;
  };

  const keepWhole = trimming !== null && trimming.seconds <= REF_HARD_MAX_SECONDS;
  const trimmer = trimming && (
    <Dialog open onOpenChange={(open) => !open && retire()}>
      <DialogContent
        showCloseButton={false}
        aria-label={t('trimmer.title')}
        className="flex max-h-[85vh] flex-col p-0 pt-4 sm:max-w-3xl"
      >
        <TrimAudio
          src={trimming.file}
          name={trimming.file.name.replace(/\.[^.]+$/, '')}
          busy={accepting === trimming}
          maxSeconds={REF_HARD_MAX_SECONDS}
          sampleRate={trimming.seconds <= FULL_RATE_SOURCE_SECONDS ? 48000 : 24000}
          keepWhole={keepWhole}
          // A clip the engine can take whole stays usable if it cannot be drawn.
          onUnreadable={keepWhole ? () => void accept(trimming.file, trimming) : undefined}
          onSave={(file) => void accept(file, trimming)}
          onCancel={retire}
        />
      </DialogContent>
    </Dialog>
  );
  return { ingest, checking, recording, trimmer };
}

/** How much of a clip longer than the 5–15 s recommendation the active engine uses. */
export function ReferenceUsageNote({ durationSeconds }: { durationSeconds: number | null }) {
  const { t } = useTranslation();
  const { activeTts } = useEngines();
  const note = referenceUsageNote(activeTts, durationSeconds);
  if (!note) return null;
  return (
    <p className="text-[length:var(--text-caption)] text-muted-foreground" role="status">
      {note.kind === 'best_window'
        ? t('clone.ref_usage_best_window', { seconds: note.seconds })
        : note.kind === 'head'
          ? t('clone.ref_usage_head', { seconds: note.seconds })
          : t('clone.ref_usage_long', { seconds: note.seconds })}
    </p>
  );
}

function UploadZone({
  ingestFile,
  compact,
  disabled,
}: {
  ingestFile: IngestFn;
  compact: boolean;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const id = useId();

  const onDrop = (event: DragEvent<HTMLButtonElement>) => {
    event.preventDefault();
    setDragging(false);
    if (!disabled) void ingestFile(event.dataTransfer.files[0] ?? null);
  };

  return (
    <div className="flex">
      <input
        ref={inputRef}
        type="file"
        accept={ACCEPT}
        hidden
        onChange={(event) => {
          if (!disabled) void ingestFile(event.target.files?.[0] ?? null);
          event.target.value = '';
        }}
      />
      <button
        type="button"
        aria-describedby={compact ? id : undefined}
        aria-label={compact ? t('clone.upload_audio') : undefined}
        // Not `disabled`: the zone must still swallow a dropped file.
        aria-disabled={disabled || undefined}
        onClick={() => !disabled && inputRef.current?.click()}
        className={cn(
          'flex w-full cursor-pointer rounded-2xl border border-border/70 outline-none transition-colors hover:border-primary/50 hover:bg-muted/40 focus-visible:ring-2 focus-visible:ring-ring',
          compact
            ? 'items-start gap-3 border-primary/30 bg-primary/5 p-4 text-start hover:bg-primary/10'
            : 'min-h-36 flex-col items-center justify-center gap-2 border-dashed bg-muted/30 px-4 py-6 text-center',
          dragging && !disabled && 'border-primary bg-primary/10',
          disabled && 'cursor-not-allowed opacity-50',
        )}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <span
          className={cn(
            'shrink-0',
            compact && 'grid size-9 place-items-center rounded-xl bg-primary/10 text-primary',
          )}
        >
          <UploadCloudIcon
            className={compact ? 'size-4' : 'size-6 text-muted-foreground'}
            aria-hidden="true"
          />
        </span>
        <span className={cn('min-w-0', compact && 'flex flex-col gap-1 pt-1')}>
          {compact && <span className="text-base font-semibold">{t('clone.upload_audio')}</span>}
          <span id={id} className="text-sm text-muted-foreground">
            {t('clone.drop_audio')}
          </span>
        </span>
      </button>
    </div>
  );
}

function RecordZone({
  ingestFile,
  compact,
  disabled,
}: {
  ingestFile: IngestFn;
  compact: boolean;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const rec = useRecording(ingestFile, true, REF_HARD_MAX_SECONDS);
  const hasSignal = rec.level >= LEVEL_THRESHOLD;
  const compactControl =
    'inline-flex min-h-9 items-center gap-3 rounded-xl pe-3 text-base font-semibold';
  let micButton;
  if (rec.isStarting) {
    micButton = (
      <div
        className={cn(
          'text-muted-foreground',
          compact
            ? compactControl
            : 'flex size-24 flex-col items-center justify-center gap-1.5 rounded-full bg-muted text-[length:var(--text-label)] font-medium',
        )}
        role="status"
        aria-live="polite"
      >
        <LoaderCircleIcon className="size-5 animate-spin motion-reduce:animate-none" />
        {t('clone.starting_recording')}
      </div>
    );
  } else if (rec.isRecording) {
    micButton = (
      <button
        type="button"
        onClick={() => rec.stop()}
        aria-label={t('clone.stop_recording')}
        className={cn(
          'relative text-destructive outline-none focus-visible:ring-2 focus-visible:ring-destructive/40',
          compact
            ? compactControl
            : 'flex size-24 flex-col items-center justify-center gap-1.5 rounded-full border-2 border-destructive bg-destructive/10 text-[length:var(--text-label)] font-semibold',
        )}
      >
        <span
          className={cn(
            'absolute inset-0 rounded-full border border-destructive/60',
            !compact && 'animate-ping motion-reduce:animate-none',
          )}
          aria-hidden="true"
        />
        <SquareIcon className="size-5 fill-current" />
        <span className="tabular-nums">
          {t('clone.duration_seconds', { seconds: rec.seconds })}
        </span>
      </button>
    );
  } else {
    micButton = (
      <button
        type="button"
        disabled={disabled}
        onClick={() => void rec.start()}
        className={cn(
          'disabled:cursor-not-allowed disabled:opacity-50',
          'outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring',
          compact
            ? cn(compactControl, 'group/record')
            : 'flex size-24 flex-col items-center justify-center gap-2 rounded-full bg-muted text-[length:var(--text-label)] font-medium text-muted-foreground hover:bg-destructive/10 hover:text-destructive',
        )}
      >
        <span
          className={cn(
            'shrink-0',
            // Red like a record button, so it reads as the action it starts.
            compact &&
              'grid size-9 place-items-center rounded-full bg-destructive/12 text-destructive transition-colors group-hover/record:bg-destructive group-hover/record:text-white',
          )}
        >
          <MicIcon className={compact ? 'size-4' : 'size-5'} aria-hidden="true" />
        </span>
        {t('clone.record')}
      </button>
    );
  }

  return (
    <div
      className={cn(
        'flex flex-col gap-3 rounded-2xl p-4',
        compact ? 'border border-border/70 bg-card/50' : 'bg-muted/30',
      )}
    >
      <div className={cn('flex', compact ? 'justify-start' : 'justify-center py-2')}>
        {micButton}
      </div>
      <RecordingInputs rec={rec} allowSystemAudio />
      {rec.isRecording ? (
        <div
          className="flex items-center gap-2 text-[length:var(--text-label)]"
          role="status"
          aria-live="polite"
        >
          <span
            className={cn(
              'size-2 shrink-0 rounded-full',
              hasSignal ? 'bg-success' : 'bg-muted-foreground',
            )}
            aria-hidden="true"
          />
          <div
            className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-muted"
            role="meter"
            aria-label={t('recording.input_level')}
            aria-valuemin={0}
            aria-valuemax={1}
            aria-valuenow={Number(rec.level.toFixed(3))}
          >
            <div
              className="h-full rounded-full bg-success transition-[width] duration-75 motion-reduce:transition-none"
              style={{ width: `${Math.min(100, Math.round(rec.level * 100))}%` }}
            />
          </div>
          <span className={hasSignal ? 'text-success' : 'text-muted-foreground'}>
            {hasSignal ? t('recording.input_detected') : t('recording.no_input_detected')}
          </span>
        </div>
      ) : null}
    </div>
  );
}

/**
 * Upload and record side by side: both ways in are visible at once instead of
 * hidden behind a toggle. Stacks on narrow containers.
 */
export function ReferenceSourcePicker({
  onAccept,
  compact = false,
}: { onAccept?: AcceptReference; compact?: boolean } = {}) {
  const { ingest, checking, recording, trimmer } = useIngest(onAccept);
  return (
    <div className="@container">
      <div className="grid gap-3 @md:grid-cols-2 [&>*]:min-w-0">
        <UploadZone compact={compact} ingestFile={ingest} disabled={recording} />
        <RecordZone compact={compact} ingestFile={ingest} disabled={checking} />
      </div>
      {trimmer}
    </div>
  );
}
