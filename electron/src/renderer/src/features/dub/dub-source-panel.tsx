import { useState, type DragEvent, type RefObject } from 'react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { CheckIcon, ChevronRightIcon, LinkIcon, UploadIcon } from 'lucide-react';
import { describeError } from '@/lib/api/client';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { DubSourceOptions } from './dub-source-options';
import { cn } from '@/lib/utils';
import { LANG_CODES } from '@shared/utils/languages';
import { DUB_CARD, DubFieldRow, DubStepHeading } from './dub-section';
import { usePaneTitle } from './dub-inspector';
import { setDubProduction, type DubSession } from './dub-session';
import {
  clearDubInputFiles,
  dubInputSelection,
  setDubInputSelection,
  submitDubInput,
  useDubProjectOpening,
  type PrepareInputResult,
  type DubInputOptions,
} from './dub-input-selection';
import { DubSourceFacts } from './dub-source-facts';
import { DubSourceRow } from './dub-source-row';
import { DubUrlForm, dubLinkMode, useDubLinkProject } from './dub-url-form';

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
  const paneTitle = usePaneTitle();
  const selected = useStore(dubInputSelection, (state) => state);
  const { media, captions, submitting, separateBackground, subtitlesInTarget, narrationWanted } =
    selected;
  const step = selected.step || 0;
  const [dragging, setDragging] = useState(false);
  useDubLinkProject(session.jobId ?? '');
  const linkModeJob = useStore(dubLinkMode);
  const setLinkModeJob = (key: string | null) => dubLinkMode.setState(() => key);
  // A link form opened for one project closes once another project replaces it.
  const linkKey = session.jobId ? `${session.jobId}:${session.playbackDraftId ?? ''}` : null;
  const linkMode = linkKey !== null && linkModeJob === linkKey;
  const projectOpening = useDubProjectOpening();
  const locked = busy || submitting || projectOpening || Boolean(session.recovery);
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
        subtitlesInTarget: false,
        srtChoice: true,
        srtLanguageChosen: false,
        step: 2,
      });
    else setDubInputSelection({ media: file, step: 1 });
  };
  const linkForm = (replacement = false) => (
    <DubUrlForm
      draftKey={replacement ? `replace:${linkKey}` : `new:${session.jobId ?? ''}`}
      disabled={locked || cancelling}
      autoFocus={replacement}
      onCancel={replacement ? () => setLinkModeJob(null) : undefined}
      onSubmit={(url, cookies, fetchSubs) => {
        onUrl(url, cookies, fetchSubs);
        setLinkModeJob(null);
      }}
    />
  );
  const initialChoice = step === 0 && !media && !captions;
  const valid =
    step === 0
      ? Boolean(media || captions)
      : step === 1
        ? selected.srtChoice === false || Boolean(captions)
        : step === 2
          ? Boolean(captions && selected.srtLanguageChosen)
          : true;
  const canPair = Boolean(media || (session.jobId && !session.subtitleOnly));
  const reselectSubtitles =
    session.skipTranscription && !session.segments.length && session.phase === 'editing';
  const pickSubtitle = (file: File, translated: boolean) => {
    const primaryIsTranslated = subtitlesInTarget === true;
    const original = !primaryIsTranslated && selected.srtLanguageChosen ? captions : undefined;
    const translation = primaryIsTranslated ? captions : selected.translatedCaptions;
    const nextOriginal = translated ? original : file;
    const nextTranslation = translated ? file : translation;
    const paired = canPair && nextOriginal && nextTranslation;
    if (!canPair && (translated ? original : translation)) return;
    setDubInputSelection({
      captions: paired ? nextOriginal : file,
      translatedCaptions: paired ? nextTranslation : undefined,
      subtitlesInTarget: !paired && translated,
      srtChoice: true,
      srtLanguageChosen: true,
      step: 2,
    });
  };
  const subtitleFields = (
    <div className="grid gap-3 sm:grid-cols-2" data-slot="dub-subtitle-fields">
      {([false, true] as const).map((translated) => {
        const label = translated ? 'dub.srt_translated_file' : 'dub.srt_original_file';
        const filename = translated
          ? (subtitlesInTarget ? captions : selected.translatedCaptions)?.name
          : selected.srtLanguageChosen && !subtitlesInTarget ? captions?.name : undefined;
        const otherRoleSelected = selected.srtLanguageChosen && captions &&
          (translated ? !subtitlesInTarget : subtitlesInTarget === true);
        return (
          <div key={label} className="min-w-0 space-y-1 rounded-lg border border-border/50 p-3">
            <label className="block text-xs font-medium">
              {t(label)}
              <input
                type="file"
                accept=".srt,application/x-subrip"
                disabled={locked || (!canPair && Boolean(otherRoleSelected))}
                className="mt-1 block w-full min-w-0 text-xs"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  event.target.value = '';
                  if (file) pickSubtitle(file, translated);
                }}
              />
            </label>
            {filename && <p className="break-all text-xs">{filename}</p>}
            {((translated && selected.translatedCaptions) || (!canPair && filename)) && (
              <Button
                size="xs"
                variant="ghost"
                disabled={locked}
                aria-label={t('common.clear') + ': ' + filename}
                onClick={() =>
                  setDubInputSelection(
                    !canPair
                      ? {
                          captions: undefined,
                          translatedCaptions: undefined,
                          subtitlesInTarget: false,
                          srtChoice: undefined,
                          srtLanguageChosen: false,
                          step: 0,
                        }
                      : { translatedCaptions: undefined },
                  )
                }
              >
                {t('common.clear')}
              </Button>
            )}
          </div>
        );
      })}
    </div>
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
          <dt className="text-muted-foreground">
            {t(subtitlesInTarget ? 'dub.srt_translated_file' : 'dub.srt_original_file')}
          </dt>
          <dd className="break-all">{captions.name}</dd>
          {selected.translatedCaptions && (
            <>
              <dt className="mt-2 text-muted-foreground">{t('dub.srt_translated_file')}</dt>
              <dd className="break-all">{selected.translatedCaptions.name}</dd>
            </>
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
        // A fixed width leaves the label room; a full-width field hid it.
        className="h-8 w-20 shrink-0"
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
      data-slot="dub-source-panel"
      className={cn(
        'space-y-2',
        // A card on the start screen; a flat sheet once it sits in the inspector.
        !session.jobId && [DUB_CARD, 'rounded-2xl p-4 sm:p-6'],
        dragging && 'border-primary/60 bg-primary/5',
      )}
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
      {(!staging || !initialChoice) &&
        (session.jobId ? (
          // A stacked pane already shows this title above.
          !paneTitle && (
            <h3 className="text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground">
              {t(staging ? 'dub.prepare_project' : 'dub.flow_material_ready')}
            </h3>
          )
        ) : (
          <DubStepHeading step={1}>
            {t(staging ? 'dub.prepare_project' : 'dub.flow_material_ready')}
          </DubStepHeading>
        ))}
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
      {staging ? (
        <>
          {!initialChoice && (
            <ol
              className="flex flex-wrap gap-x-3 gap-y-1 border-b border-border/50 pb-3 text-xs"
              aria-label={t('dub.prepare_project')}
            >
              {activeSteps.map((n, i) => (
                <li
                  key={n}
                  aria-current={n === step ? 'step' : undefined}
                  className={cn(
                    'flex items-center gap-1.5',
                    n === step ? 'font-medium text-foreground' : 'text-muted-foreground',
                  )}
                >
                  {n < step ? (
                    <CheckIcon aria-hidden="true" className="size-3 text-primary" />
                  ) : (
                    <span aria-hidden="true" className="tabular-nums">
                      {i + 1}
                    </span>
                  )}
                  {t('dub.' + steps[n])}
                </li>
              ))}
            </ol>
          )}
          {step === 0 && (
            <div className="space-y-4">
              <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed border-primary/35 bg-primary/[0.04] px-4 py-7 text-center">
                <UploadIcon aria-hidden="true" className="mb-1 size-7 text-primary" />
                <p className="text-base font-medium">{t('dub.drop_here')}</p>
                <p className="text-xs text-muted-foreground">{t('dub.supported_formats')}</p>
                <Button
                  data-slot="dub-choose-source"
                  className="mt-2"
                  disabled={locked}
                  onClick={() => inputRef.current?.click()}
                >
                  {t('dub.flow_file')}
                </Button>
                {media && <p className="break-all text-xs">{media.name}</p>}
              </div>
              <div className="space-y-3">
                <div>
                  {subtitleFields}
                  <p className="mt-2 text-xs text-muted-foreground">
                    {t('dub.subtitle_only_hint')}
                  </p>
                </div>
                <details className="min-w-0">
                  <summary className="flex min-h-9 cursor-pointer items-center justify-center gap-2 rounded-lg border border-border px-3 text-sm font-medium hover:bg-muted focus-visible:outline-ring">
                    <LinkIcon aria-hidden="true" className="size-4" />
                    {t('dub.use_link')}
                  </summary>
                  <div className="mt-2">{linkForm()}</div>
                </details>
              </div>
            </div>
          )}
          <DubSourceOptions
            session={session}
            selected={selected}
            locked={locked}
            sourceName={sourceName}
            speakersRow={speakersRow}
            subtitleFields={subtitleFields}
          />
          {step === 5 && (
            <div className="space-y-3">
              {pendingSummary}
              <p className="text-xs text-muted-foreground">{t('dub.flow_prepare_hint')}</p>
            </div>
          )}
          {!initialChoice && (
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
          )}
          {step === 5 &&
            !media &&
            !session.jobId &&
            !session.sourceLanguage &&
            !subtitlesInTarget && (
              <p className="text-xs text-warning">{t('dub.flow_choose_source')}</p>
            )}
          {!initialChoice && (
            <Button size="xs" variant="ghost" disabled={locked} onClick={clearDubInputFiles}>
              {t('common.clear')}
            </Button>
          )}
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
            onToggleLink={() => setLinkModeJob(linkMode ? null : linkKey)}
            onRemove={onRemove}
          />
          {linkMode && linkForm(true)}
          {reselectSubtitles && (
            // The media is prepared but its SRT did not import (or a reload lost
            // the file): choosing it again imports into this project, without ASR.
            <div className="space-y-2" data-slot="dub-reselect-srt">
              <p className="text-xs text-warning">{t('dub.flow_reselect_srt')}</p>
              {subtitleFields}
            </div>
          )}
          <DubSourceFacts
            spoken={sourceName}
            subtitles={importedName || t('dub.num_speakers_auto')}
            keepsBackground={session.separateBackground !== false && !session.subtitleOnly}
          />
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
          {/* Rarely needed once a source is prepared: closed until asked for. */}
          <details data-slot="dub-source-tools" className="group/tools">
            <summary className="flex min-h-7 cursor-pointer list-none items-center gap-1.5 rounded-md text-xs font-medium text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-details-marker]:hidden">
              <ChevronRightIcon
                aria-hidden="true"
                className="size-3.5 transition-transform group-open/tools:rotate-90 rtl:-scale-x-100"
              />
              {/* The inner span carries the colour: global styles outrank utilities here. */}
              <span className="text-xs font-medium text-muted-foreground">
                {t('dub.flow_source_tools')}
              </span>
            </summary>
            <div className="space-y-2 pt-2">
              {!reselectSubtitles && subtitleFields}
              {speakersRow}
              <p className="text-xs text-muted-foreground">{t('dub.flow_replace_srt')}</p>
            </div>
          </details>
        </>
      )}
    </section>
  );
}
