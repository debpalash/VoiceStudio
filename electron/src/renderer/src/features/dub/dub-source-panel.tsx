import { useRef, useState, type DragEvent, type RefObject } from 'react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { CheckIcon, FileTextIcon, UploadIcon } from 'lucide-react';
import { describeError } from '@/lib/api/client';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { DubSourceOptions } from './dub-source-options';
import { cn } from '@/lib/utils';
import { LANG_CODES } from '@shared/utils/languages';
import { DUB_CARD, DubFieldRow, DubStepHeading } from './dub-section';
import { setDubProduction, type DubSession } from './dub-session';
import {
  dubInputSelection,
  setDubInputSelection,
  submitDubInput,
  type PrepareInputResult,
  type DubInputOptions,
} from './dub-input-selection';
import { DubSourceRow } from './dub-source-row';
import { DubUrlForm } from './dub-url-form';

export interface DubSourcePanelProps {
  session: DubSession;
  busy: boolean;
  cancelling: boolean;
  inputRef: RefObject<HTMLInputElement | null>;
  localSize?: number;
  removable: boolean;
  confirmRemove: boolean;
  diarisationReady?: boolean;
  onFile: (
    file: File,
    subtitles?: File,
    profileId?: string,
    options?: DubInputOptions,
  ) => PrepareInputResult;
  onUrl: (url: string, cookieFile: File | undefined, fetchSubs: boolean) => void;
  onSubtitles: (file: File, profileId?: string, options?: DubInputOptions) => PrepareInputResult;
  onRemove: () => void;
}

export function DubSourcePanel({
  session,
  busy,
  cancelling,
  inputRef,
  localSize,
  removable,
  confirmRemove,
  onFile,
  onUrl,
  onSubtitles,
  onRemove,
}: DubSourcePanelProps) {
  const { t } = useTranslation();
  const subtitles = useRef<HTMLInputElement>(null);
  const selected = useStore(dubInputSelection, (state) => state);
  const { media, captions, submitting, separateBackground, subtitlesInTarget, narrationWanted } =
    selected;
  const step = selected.step || 0;
  const [dragging, setDragging] = useState(false);
  const [linkModeJob, setLinkModeJob] = useState<string | null>(null);
  // A link form opened for one project closes once another project replaces it.
  const linkMode = Boolean(session.jobId) && linkModeJob === session.jobId;
  const locked = busy || submitting || Boolean(session.recovery);
  const staging = !session.jobId || Boolean(media || captions);
  const sourceName =
    LANG_CODES.find((item) => item.code === session.sourceLanguage)?.label ||
    t('dub.num_speakers_auto');
  const importedName =
    LANG_CODES.find((item) => item.code === (session.subtitleTargetLang || session.sourceLang))
      ?.label || session.sourceLang;
  const activeSteps = [
    0,
    1,
    ...(selected.srtChoice || captions ? [2] : []),
    ...(media ? [3] : []),
    4,
    5,
  ];
  const steps = [
    'flow_file',
    'flow_subtitles',
    'flow_srt_language',
    'keep_background',
    'flow_script',
    'flow_summary',
  ];
  const move = (direction: number) => {
    const index = activeSteps.indexOf(step);
    setDubInputSelection({
      step: activeSteps[Math.max(0, Math.min(activeSteps.length - 1, index + direction))],
    });
  };
  const choose = (file: File) => {
    if (/\.(srt|vtt)$/i.test(file.name))
      setDubInputSelection({
        captions: file,
        translatedCaptions: undefined,
        srtChoice: true,
        srtLanguageChosen: false,
        step: 2,
      });
    else setDubInputSelection({ media: file, step: 1 });
  };
  const linkForm = (
    <DubUrlForm
      disabled={locked || cancelling}
      autoFocus={linkMode}
      onCancel={() => setLinkModeJob(null)}
      onSubmit={(url, cookies, fetchSubs) => {
        onUrl(url, cookies, fetchSubs);
        setLinkModeJob(null);
      }}
    />
  );
  const valid =
    step === 0
      ? Boolean(media || captions)
      : step === 1
        ? selected.srtChoice === false || Boolean(captions)
        : step === 2
          ? Boolean(captions && selected.srtLanguageChosen)
          : true;
  const subtitleControl = (
    <Button
      variant="outline"
      className="w-full"
      disabled={locked}
      onClick={() => subtitles.current?.click()}
    >
      <FileTextIcon />
      {t('dub.import_srt')}
    </Button>
  );
  const pendingSummary = (
    <dl className="space-y-2 text-xs">
      <div>
        <dt className="text-muted-foreground">{t('dub.flow_file')}</dt>
        <dd className="break-all">
          {media?.name || (session.jobId ? session.filename : t('dub.subtitle_only_hint'))}
        </dd>
      </div>
      {captions && (
        <div>
          <dt className="text-muted-foreground">{t('dub.flow_subtitles')}</dt>
          <dd className="break-all">{captions.name}</dd>
          {selected.translatedCaptions && (
            <dd className="break-all">{selected.translatedCaptions.name}</dd>
          )}
        </div>
      )}
      <div>
        <dt className="text-muted-foreground">{t('dub.source_language')}</dt>
        <dd>{sourceName}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground">{t('dub.target_language')}</dt>
        <dd>{session.target}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground">{t('nav.transcribe')}</dt>
        <dd>{t(captions ? 'dub.skip_asr_hint' : 'dub.transcribe_hint')}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground">{t('dub.guide_text')}</dt>
        <dd>
          {t(
            captions && (subtitlesInTarget || selected.translatedCaptions)
              ? 'dub.srt_target_hint'
              : 'dub.srt_source_hint',
            {
              language: session.target,
            },
          )}
        </dd>
      </div>
      <div>
        <dt className="text-muted-foreground">{t('dub.keep_background')}</dt>
        <dd>
          {t(
            media && separateBackground !== false
              ? 'dub.flow_background_yes'
              : 'dub.flow_background_no',
          )}
        </dd>
      </div>
      <div>
        <dt className="text-muted-foreground">{t('dub.flow_script')}</dt>
        <dd>{t(narrationWanted ? 'dub.narration_prepare' : 'dub.narration_use_captions')}</dd>
      </div>
    </dl>
  );
  // Transcription reads the speaker count as it starts, so it is chosen with the
  // file, before Prepare project, as well as afterwards under source tools.
  const speakersRow = (
    <DubFieldRow label={t('dub.num_speakers_label')}>
      <Input
        type="number"
        aria-label={t('dub.num_speakers_label')}
        min={1}
        max={20}
        placeholder={t('dub.num_speakers_auto')}
        value={session.numSpeakers ?? ''}
        disabled={locked}
        onChange={(e) => {
          const n = Number(e.target.value);
          setDubProduction({ numSpeakers: n >= 1 && n <= 20 ? n : undefined });
        }}
      />
    </DubFieldRow>
  );
  return (
    <section
      className={cn(DUB_CARD, 'space-y-3', dragging && 'border-primary/60 bg-primary/5')}
      onDragEnter={(e) => {
        e.preventDefault();
        if (!locked) setDragging(true);
      }}
      onDragOver={(e) => e.preventDefault()}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
      }}
      onDrop={(e: DragEvent<HTMLElement>) => {
        e.preventDefault();
        setDragging(false);
        if (!locked) Array.from(e.dataTransfer.files).forEach(choose);
      }}
    >
      <DubStepHeading step={1}>
        {t(staging ? 'dub.prepare_project' : 'dub.flow_material_ready')}
      </DubStepHeading>
      <input
        ref={inputRef}
        type="file"
        accept="audio/*,video/*,.mkv,.mov,.mp4,.wav,.mp3"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = '';
          if (file) choose(file);
        }}
      />
      <input
        ref={subtitles}
        type="file"
        accept=".srt,application/x-subrip"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = '';
          if (file) choose(file);
        }}
      />
      {staging ? (
        <>
          <ol className="space-y-1 text-xs" aria-label={t('dub.prepare_project')}>
            {activeSteps.map((n, i) => (
              <li
                key={n}
                className={cn(
                  'flex items-center gap-2',
                  n === step
                    ? 'font-medium text-primary'
                    : n < step
                      ? 'text-emerald-600 dark:text-emerald-400'
                      : 'text-muted-foreground',
                )}
                aria-current={n === step ? 'step' : undefined}
              >
                <span aria-hidden="true">{n < step ? '✓' : n === step ? '→' : i + 1}</span>
                {t('dub.' + steps[n])}
              </li>
            ))}
          </ol>
          <hr role="presentation" className="border-border/40" />
          {step === 0 && (
            <div className="space-y-3">
              <p className="text-xs text-muted-foreground">{t('dub.flow_no_processing')}</p>
              <Button
                className="w-full"
                disabled={locked}
                onClick={() => inputRef.current?.click()}
              >
                <UploadIcon />
                {t('dub.flow_file')}
              </Button>
              <p className="text-xs text-muted-foreground">{t('dub.drop_here')}</p>
              {media && (
                <p className="break-all text-xs text-emerald-600 dark:text-emerald-400">
                  ✓ {media.name}
                </p>
              )}
              {subtitleControl}
              <p className="text-xs text-muted-foreground">{t('dub.subtitle_only_hint')}</p>
              <details>
                <summary className="cursor-pointer text-xs text-muted-foreground">
                  {t('dub.use_link')}
                </summary>
                {linkForm}
              </details>
            </div>
          )}
          <DubSourceOptions
            session={session}
            selected={selected}
            locked={locked}
            sourceName={sourceName}
            speakersRow={speakersRow}
            subtitleControl={subtitleControl}
          />
          {step === 5 && (
            <div className="space-y-3">
              {pendingSummary}
              <p className="text-xs text-muted-foreground">{t('dub.flow_prepare_hint')}</p>
            </div>
          )}
          <div className="flex gap-2">
            {step > 0 && (
              <Button variant="outline" disabled={locked} onClick={() => move(-1)}>
                {t('common.back')}
              </Button>
            )}
            <Button
              className="min-w-0 flex-1 whitespace-normal"
              disabled={
                locked ||
                !valid ||
                (step === 5 &&
                  !media &&
                  !session.jobId &&
                  !session.sourceLanguage &&
                  !subtitlesInTarget)
              }
              onClick={() =>
                step === 5
                  ? void submitDubInput(onFile, onSubtitles).catch((error) =>
                      toast.error(describeError(error)),
                    )
                  : move(1)
              }
            >
              {submitting && <CheckIcon />}
              {t(
                step === 5
                  ? captions && (!media || separateBackground === false)
                    ? 'dub.flow_import'
                    : 'dub.prepare_project'
                  : step === 4
                    ? 'dub.flow_summary'
                    : 'dub.guide_continue',
              )}
            </Button>
          </div>
          {step === 5 &&
            !media &&
            !session.jobId &&
            !session.sourceLanguage &&
            !subtitlesInTarget && (
              <p className="text-xs text-warning">{t('dub.flow_choose_source')}</p>
            )}
          <Button
            size="xs"
            variant="ghost"
            disabled={locked}
            onClick={() =>
              setDubInputSelection({
                media: undefined,
                captions: undefined,
                translatedCaptions: undefined,
                step: 0,
                srtChoice: undefined,
                srtLanguageChosen: false,
              })
            }
          >
            {t('common.clear')}
          </Button>
        </>
      ) : (
        <>
          <DubSourceRow
            filename={session.filename}
            inputType={session.inputType}
            duration={session.duration}
            size={localSize}
            issue={session.inputIssue}
            disabled={locked}
            removable={removable}
            linkMode={linkMode}
            confirmRemove={confirmRemove}
            recovering={Boolean(session.recovery)}
            onChangeFile={() => inputRef.current?.click()}
            onToggleLink={() => setLinkModeJob(linkMode ? null : session.jobId)}
            onRemove={onRemove}
          />
          {linkMode && linkForm}
          {session.skipTranscription && !session.segments.length && session.phase === 'editing' && (
            // The media is prepared but its SRT did not import (or a reload lost
            // the file): choosing it again imports into this project, without ASR.
            <div className="space-y-2" data-slot="dub-reselect-srt">
              <p className="text-xs text-warning">{t('dub.flow_reselect_srt')}</p>
              {subtitleControl}
            </div>
          )}
          <dl className="space-y-2 text-xs">
            <div>
              <dt className="text-muted-foreground">{t('dub.source_language')}</dt>
              <dd>{sourceName}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">{t('dub.flow_srt_language')}</dt>
              <dd>{importedName || t('dub.num_speakers_auto')}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">{t('dub.target_language')}</dt>
              <dd>{session.target}</dd>
            </div>
          </dl>
          <p className="text-xs text-muted-foreground">
            {t(
              session.separateBackground === false || session.subtitleOnly
                ? 'dub.flow_background_no'
                : 'dub.flow_background_yes',
            )}
          </p>
          {session.subtitleImport && (
            <p role="status" className="break-words text-xs text-emerald-600 dark:text-emerald-400">
              ✓{' '}
              {t('dub_workflow.imported_cues', {
                count: session.subtitleImport.stats.imported,
                file: session.subtitleImport.file,
              })}
              {/* A lossy import must say what it skipped, dropped or clamped. */}
              {(['skipped_malformed', 'dropped_overlap', 'clamped_to_duration'] as const).map(
                (key) =>
                  session.subtitleImport!.stats[key] ? (
                    <span key={key} className="block text-muted-foreground">
                      {t('dub_workflow.' + key, { count: session.subtitleImport!.stats[key] })}
                    </span>
                  ) : null,
              )}
            </p>
          )}
          <details>
            <summary className="cursor-pointer text-xs text-muted-foreground">
              {t('dub.flow_source_tools')}
            </summary>
            <div className="mt-3 space-y-2">
              <p className="text-xs text-warning">{t('dub.flow_replace_srt')}</p>
              {subtitleControl}
              {speakersRow}
            </div>
          </details>
        </>
      )}
    </section>
  );
}
