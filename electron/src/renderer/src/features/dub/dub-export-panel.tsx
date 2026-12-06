import { dubPreservesBackground } from './dub-flow-state';
import { dubGuideState } from './dub-project-guide';
import { translationTargetCode } from '@/lib/translation-targets';
import { useId } from 'react';
import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import {
  AudioLinesIcon,
  CaptionsIcon,
  CircleSlashIcon,
  DownloadIcon,
  FileAudioIcon,
  FileTextIcon,
  FilmIcon,
  FolderOpenIcon,
  LayersIcon,
  LoaderCircleIcon,
  MicVocalIcon,
  ScissorsIcon,
  SubtitlesIcon,
  type LucideIcon,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { DubInfoTip } from './dub-info-tip';
import { Button } from '@/components/ui/button';
import { Slider } from '@/components/ui/slider';
import { Switch } from '@/components/ui/switch';
import { getBridge } from '@/components/bridge';
import { PipelineFailure } from '@/components/pipeline-failure';
import { apiPath, describeError } from '@/lib/api/client';
import { saveExport } from '@/lib/export-history';
import {
  BED_LEVEL_MAX,
  clampBedLevel,
  dubExportRequest,
  syncDubTranscript,
  type DubExportFormat,
} from './dub-export';
import {
  setDubExportPreferences,
  recordDubExport,
  recordDubSavedFile,
  type DubSession,
} from './dub-session';

const FORMAT_ICONS: Record<DubExportFormat, LucideIcon> = {
  mp4: FilmIcon,
  wav: AudioLinesIcon,
  mp3: FileAudioIcon,
  txt: FileTextIcon,
  srt: CaptionsIcon,
  vtt: SubtitlesIcon,
  ass: MicVocalIcon,
  stems: LayersIcon,
  clips: ScissorsIcon,
};


/** The export being saved (one at a time) and its error, per project. */
export const dubExportJob = new Store<{
  jobId: string | null | undefined;
  saving: boolean;
  error: string | null;
}>({ jobId: null, saving: false, error: null });
export function DubExportPanel({ session, disabled }: { session: DubSession; disabled: boolean }) {
  const { t } = useTranslation();
  const preferences = session.exportOptions || {};
  const format =
    session.inputType === 'audio' && preferences.format === 'mp4'
      ? 'wav'
      : preferences.format || (session.inputType === 'audio' ? 'wav' : 'mp4');
  const setFormat = (format: DubExportFormat) => setDubExportPreferences({ format });
  const trackChoice = preferences.track || '';
  const setTrack = (track: string) => setDubExportPreferences({ track });
  const undubbed = session.tracks.length === 0;
  const excluded = preferences.excluded ?? (undubbed ? [] : ['original']);
  const setExcluded = (excluded: string[]) => setDubExportPreferences({ excluded });
  const preserveBg = dubPreservesBackground(session);
  const backgroundUnavailable = session.subtitleOnly || session.separateBackground === false;
  const setPreserveBg = (preserveBg: boolean) => setDubExportPreferences({ preserveBg });
  const bedLevel = clampBedLevel(preferences.bedLevel ?? 100);
  const setBedLevel = (bedLevel: number) =>
    setDubExportPreferences({ bedLevel: clampBedLevel(bedLevel) });
  const bedLevelId = useId();
  const burn = preferences.burn ?? false;
  const setBurn = (burn: boolean) => setDubExportPreferences({ burn });
  const dual = preferences.dual ?? false;
  const setDual = (dual: boolean) => setDubExportPreferences({ dual });
  const karaoke = preferences.karaoke ?? false;
  const setKaraoke = (karaoke: boolean) => setDubExportPreferences({ karaoke });
  const bitrate = preferences.bitrate || '192';
  const setBitrate = (bitrate: string) => setDubExportPreferences({ bitrate });
  // The save outlives the panel: closing the Export dropdown unmounts it while
  // the file may still be rendering, so its lock and result live outside.
  const job = useStore(dubExportJob);
  const saving = job.saving;
  const error = job.jobId === session.jobId ? job.error : null;
  const setError = (message: string | null) =>
    dubExportJob.setState((state) => ({ ...state, jobId: session.jobId, error: message }));
  const tracks = ['original', ...session.tracks];
  const selected = tracks.filter((code) => !excluded.includes(code));
  // Before any dub, the transcript still exports: as subtitles, or burned into
  // the original video with its own audio (#3393).
  const choices = format === 'mp4' ? selected : undubbed ? ['original'] : session.tracks;
  const track = choices.includes(trackChoice)
    ? trackChoice
    : choices.find((code) => code !== 'original') || choices[0] || '';
  const burnAllowed = session.generatedTiming !== 'stretch_video';
  const locked = disabled || saving;
  const subtitles = ['srt', 'vtt', 'ass'].includes(format);
  const transcript = subtitles || format === 'txt';
  const narrationPending = Boolean(
    session.narration?.enabled &&
    !dubGuideState(session, translationTargetCode(session.target)).completed[3],
  );
  const ready =
    // Transcripts never wait for narration audio; only audio formats do.
    (!narrationPending || transcript) &&
    !!session.jobId &&
    !!track &&
    (transcript || (format === 'mp4' && undubbed)
      ? session.segments.length > 0
      : session.tracks.length > 0);
  const labels: Record<DubExportFormat, string> = {
    mp4: t('exportModal.mp4_h264'),
    wav: t('exportModal.wav_lossless'),
    mp3: t('exportModal.mp3_compressed'),
    txt: t('transcriptions.export_plain'),
    srt: 'SRT',
    vtt: 'VTT',
    ass: t('exportModal.subs_style_karaoke'),
    stems: t('exportModal.pkg_stems_title'),
    clips: t('exportModal.pkg_clips_title'),
  };
  const save = async () => {
    if (!ready || locked || dubExportJob.state.saving) return;
    dubExportJob.setState(() => ({ jobId: session.jobId, saving: true, error: null }));
    try {
      if (undubbed && (transcript || format === 'mp4'))
        await syncDubTranscript(
          session.jobId!,
          session.narration?.enabled ? session.narration.captions : session.segments,
        );
      const request = dubExportRequest({
        jobId: session.jobId!,
        format,
        track,
        tracks: selected,
        preserveBg,
        bedLevel,
        burn: burn && burnAllowed,
        dual,
        karaoke,
        bitrate,
      });
      const url = apiPath(request.path);
      const saved = await saveExport(url, request.name);
      if (saved && !saved.canceled && saved.path) {
        recordDubSavedFile(session, saved.path);
        const code = translationTargetCode(session.target);
        // Only a file that carries the current dubbed audio completes the export
        // step: a retained track from before an edit is saved, not "exported".
        if (
          code &&
          !transcript &&
          (format === 'mp4' ? selected.includes(code) : track === code) &&
          dubGuideState(session, code).audioReady
        ) {
          recordDubExport(session, code);
        }
      }
    } catch (error) {
      setError(describeError(error));
    } finally {
      dubExportJob.setState((state) => ({ ...state, saving: false }));
    }
  };
  const toggle = (
    label: string,
    checked: boolean,
    change: (value: boolean) => void,
    unavailable = false,
    hint?: string | false,
  ) => (
    <div key={label} className="flex items-center gap-1.5 text-xs">
      <span className="min-w-0 truncate">{label}</span>
      {hint && <DubInfoTip text={hint} />}
      <Switch
        className="ml-auto"
        aria-label={label}
        checked={checked}
        onCheckedChange={change}
        disabled={locked || unavailable}
      />
    </div>
  );
  // Notes about the chosen format sit in its info tip, not under the controls.
  const formatNotes = [
    subtitles && t('exportModal.subs_note'),
    undubbed &&
      format === 'mp4' &&
      session.segments.length > 0 &&
      t('exportModal.undubbed_video_note'),
  ]
    .filter(Boolean)
    .join(' ');
  return (
    <div data-slot="dub-export" className="space-y-4">
      {/* min-w-0: a fieldset otherwise never shrinks below its content, so a
          narrow sidebar clipped the tiles and switches. */}
      <fieldset disabled={locked} className="min-w-0 space-y-3">
        <legend className="mb-2.5 flex w-full items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground">
          {t('exportModal.format')}
          {formatNotes && <DubInfoTip text={formatNotes} />}
        </legend>
        {/* Format tiles (icon and short name; the full name is the label), as many
            columns as fit: three in a narrow sidebar, one row when wide. */}
        <div className="grid grid-cols-[repeat(auto-fill,minmax(4.25rem,1fr))] gap-1">
          {(Object.keys(labels) as DubExportFormat[])
            .filter((value) => value !== 'mp4' || session.inputType === 'video')
            .map((value) => {
              const Icon = FORMAT_ICONS[value];
              return (
                <button
                  key={value}
                  type="button"
                  aria-label={labels[value]}
                  title={labels[value]}
                  aria-pressed={format === value}
                  onClick={() => setFormat(value)}
                  className={cn(
                    'flex min-w-0 flex-col items-center gap-1 rounded-md border px-1 py-2 text-[11px] @max-[17rem]/inspector:py-1.5 outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50',
                    format === value
                      ? 'border-primary/60 bg-primary/10 text-foreground'
                      : 'border-border/50 text-muted-foreground hover:bg-muted/50 hover:text-foreground',
                  )}
                >
                  <Icon aria-hidden="true" className="size-4" />
                  <span className="w-full truncate text-center font-medium">
                    {['stems', 'clips'].includes(value)
                      ? t('dub.export_tile_' + value)
                      : value.toUpperCase()}
                  </span>
                </button>
              );
            })}
        </div>
        {format === 'mp4' && (
          <div className="space-y-2">
            <p className="text-xs text-muted-foreground">{t('exportModal.tracks')}</p>
            {tracks.map((code) =>
              toggle(
                code === 'original' ? t('exportModal.original') : code.toUpperCase(),
                selected.includes(code),
                (on) =>
                  setExcluded(on ? excluded.filter((item) => item !== code) : [...excluded, code]),
              ),
            )}
          </div>
        )}
        <div className="space-y-2">
          <p className="text-xs text-muted-foreground">
            {t(format === 'mp4' ? 'exportModal.default_audio_track' : 'exportModal.languages')}
          </p>
          <div className="flex flex-wrap gap-1">
            {choices.map((code) => (
              <Button
                key={code}
                size="xs"
                aria-pressed={track === code}
                variant={track === code ? 'secondary' : 'ghost'}
                onClick={() => setTrack(code)}
              >
                {code === 'original' ? t('exportModal.original') : code.toUpperCase()}
              </Button>
            ))}
          </div>
        </div>
        {['mp4', 'wav', 'mp3'].includes(format) &&
          !undubbed &&
          toggle(
            t('exportModal.bg_audio'),
            preserveBg,
            setPreserveBg,
            backgroundUnavailable,
            backgroundUnavailable && t('dub.flow_background_no'),
          )}
        {['mp4', 'wav', 'mp3'].includes(format) && !undubbed && preserveBg && (
          <div className="space-y-2 text-xs">
            <div className="flex items-center justify-between gap-3">
              <span id={bedLevelId}>{t('exportModal.bg_level')}</span>
              <output className="tabular-nums text-muted-foreground">{bedLevel}%</output>
            </div>
            <Slider
              thumbProps={{ 'aria-labelledby': bedLevelId }}
              min={0}
              max={BED_LEVEL_MAX}
              step={10}
              value={[bedLevel]}
              disabled={locked}
              onValueChange={(value) => setBedLevel(Array.isArray(value) ? value[0] : value)}
            />
          </div>
        )}
        {format === 'mp3' && (
          <div className="space-y-2">
            <p className="text-xs text-muted-foreground">{t('exportModal.bitrate')}</p>
            <div className="flex flex-wrap gap-1">
              {['128', '192', '256', '320'].map((value) => (
                <Button
                  key={value}
                  size="xs"
                  aria-pressed={bitrate === value}
                  variant={bitrate === value ? 'secondary' : 'ghost'}
                  onClick={() => setBitrate(value)}
                >
                  {value} kbps
                </Button>
              ))}
            </div>
          </div>
        )}
        {format === 'mp4' &&
          toggle(
            t('exportModal.hardsub'),
            burn && burnAllowed,
            setBurn,
            !burnAllowed,
            !burnAllowed && t('exportModal.stretch_subs_note'),
          )}
        {(['srt', 'vtt'].includes(format) || (format === 'mp4' && burn && burnAllowed)) &&
          toggle(t('exportModal.dual_subs'), dual, setDual)}
        {format === 'mp4' &&
          burn &&
          burnAllowed &&
          toggle(
            t('exportModal.subs_style_karaoke'),
            karaoke && !dual,
            setKaraoke,
            dual,
            dual && t('exportModal.karaoke_dual_note'),
          )}
        {!ready && (
          <p className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
            <CircleSlashIcon aria-hidden="true" className="size-3.5 shrink-0" />
            <span className="truncate">
              {t(narrationPending ? 'dub.guide_audio_hint' : 'exportModal.nothing_selected')}
            </span>
          </p>
        )}
        <div className="flex items-center gap-2">
          <Button className="flex-1" disabled={!ready || locked} onClick={() => void save()}>
            {saving ? <LoaderCircleIcon className="animate-spin" /> : <DownloadIcon />}
            {t(saving ? 'common.loading' : 'dub.flow_save')}
          </Button>
          <DubInfoTip text={t('dub.export_destination_hint')} />
        </div>
      </fieldset>
      {session.lastExport && (
        <div
          role="status"
          className="mt-3 space-y-2 rounded-lg border border-emerald-500/30 p-2 text-xs"
        >
          <p className="font-medium">{t('dub.export_saved')}</p>
          <p className="break-all select-text">{session.lastExport.path}</p>
          {getBridge() && (
            <Button
              size="xs"
              variant="outline"
              onClick={() => {
                void getBridge()
                  ?.files.revealPath(session.lastExport!.path)
                  .catch((error) => setError(describeError(error)));
              }}
            >
              <FolderOpenIcon />
              {t('dub.export_show_folder')}
            </Button>
          )}
        </div>
      )}
      {error && (
        <PipelineFailure fallback={error} onDismiss={() => setError(null)} className="text-xs" />
      )}
    </div>
  );
}
