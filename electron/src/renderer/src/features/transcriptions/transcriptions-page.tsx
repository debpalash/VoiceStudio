import { LoadFailed } from '@/components/load-failed';
import { CaptureSession } from './capture-session';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { focusSidebarControl, SecondarySidebar } from '@/components/workspace-sidebar';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { HistoryPreview, historyMatch } from './history-preview';
import { TranscriptEditor } from './transcript-editor';
import { TranscriptSegments } from './transcript-segments';
import { LiveDictation } from './live-dictation';
import {
  EnableSpeechToTextButton,
  SpeechToTextOff,
  useSpeechToTextOff,
} from '@/components/speech-to-text-off';
import { DictationSetup } from './dictation-setup';
import {
  formatTranscriptExport,
  preferredTranscript,
  canExportTranscriptSubtitles,
  type TranscriptExportFormat,
} from '@shared/utils/transcriptionFormat';
import { RecordingInputs } from '@/components/recording-inputs';
import { NotReadyNotice, SetUpLink } from '@/components/engine-notice';
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useLanguageName } from '@/lib/use-language-name';
import {
  Clock3Icon,
  KeyboardIcon,
  LanguagesIcon,
  XIcon,
  CopyIcon,
  PencilIcon,
  SearchIcon,
  DownloadIcon,
  FileTextIcon,
  GaugeIcon,
  HistoryIcon,
  MicIcon,
  ScanTextIcon,
  UploadIcon,
  Trash2Icon,
} from 'lucide-react';
import { toast } from 'sonner';
import { runRendererTask } from '@/lib/global-error-recovery';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { VirtualList } from '@/components/virtual-list';
import { Switch } from '@/components/ui/switch';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { WaveformPlayer } from '@/components/waveform-player';
import { useRecording } from '@/hooks/use-recording';
import { useDictationSelection } from '@/hooks/use-dictation-selection';
import { useEngines } from '@/hooks/use-engines';
import { apiJson, describeError } from '@/lib/api/client';
import { TranscriptionFailure } from './transcription-failure';
import { setCloneSetting } from '@/lib/store/clone-settings';
import { cn } from '@/lib/utils';
import {
  addTranscription,
  loadTranscriptions,
  subscribeTranscriptions,
  removeTranscription,
  TRANSCRIPTIONS_KEY,
  TRANSCRIPTION_EVENT,
  type TranscriptEntry,
} from '@shared/utils/transcriptionsStore';
import { formatRelative } from '@/features/clone/format';
import { useModelCatalogue } from '@/features/settings/model-catalogue-query';
import { useNativeShortcut } from '@/hooks/use-native-dictation';
import {
  cancelTranscription,
  clearTranscriptionFailure,
  setTranscriptionsViewing,
  startTranscription,
  useTranscriptionJob,
  type TranscriptionMode,
} from './transcription-job';
import { saveLocalFile } from '@/lib/local-export';
import { formatShortcut } from '@shared/utils/dictationShortcut';
import { revokeObjectUrl } from '@/lib/audio/object-url';

const TRANSCRIPTION_MODE_KEY = 'voicestudio.transcription.mode';
const TRANSCRIPTION_DIARIZE_KEY = 'voicestudio.transcription.diarize';

function initialDiarize(): boolean {
  try {
    return localStorage.getItem(TRANSCRIPTION_DIARIZE_KEY) === '1';
  } catch {
    return false;
  }
}

function initialTranscriptionMode(): TranscriptionMode {
  try {
    return localStorage.getItem(TRANSCRIPTION_MODE_KEY) === 'accurate' ? 'accurate' : 'fast';
  } catch {
    return 'fast';
  }
}

export function TranscriptionsPage() {
  const { t, i18n } = useTranslation();
  const languageName = useLanguageName();
  const navigate = useNavigate();
  const live = useMemo(() => new LiveDictation(), []);
  const liveState = useSyncExternalStore(live.subscribe, live.getSnapshot);
  const liveBusy = ['starting', 'recording', 'transcribing'].includes(liveState.stage);
  useEffect(() => () => live.leave(), [live]);
  const [entries, setEntries] = useState(loadTranscriptions);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const searchInput = useRef<HTMLInputElement>(null);
  const [search, setSearch] = useState('');
  const [player, setPlayer] = useState<{ id: number; url: string; name: string } | null>(null);
  const [mode, setMode] = useState<TranscriptionMode>(initialTranscriptionMode);
  const [diarize, setDiarize] = useState(initialDiarize);
  const job = useTranscriptionJob();
  const { running: busy, error: failed, file, saved } = job;
  const [confirmClear, setConfirmClear] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const engines = useEngines();
  const dictation = useDictationSelection();
  const [pendingModel, setPendingModel] = useState(false);
  const shortcut = useNativeShortcut();
  const catalogue = useModelCatalogue();
  const dictationReadiness = useQuery({
    queryKey: ['transcription-readiness'],
    queryFn: () => apiJson<{ ready: boolean }>('/dictation/readiness'),
    refetchInterval: (query) => (query.state.data?.ready === false ? 15_000 : false),
  });
  const accurateReadiness = useQuery({
    queryKey: ['transcription-readiness', 'accurate'],
    queryFn: () => apiJson<{ ready: boolean }>('/dictation/readiness?purpose=transcribe'),
    enabled: mode === 'accurate',
    refetchInterval: (query) =>
      mode === 'accurate' && query.state.data?.ready === false ? 15_000 : false,
  });
  const speechToTextOff = useSpeechToTextOff();
  const fileReadiness = mode === 'accurate' ? accurateReadiness : dictationReadiness;
  // Without an answer the buttons stay off, and only a new request can turn them on.
  const unchecked = [fileReadiness, dictationReadiness].filter(
    (check) => check.isError && !check.data,
  );
  const selectedModel = useMemo(() => {
    if (mode === 'fast') return dictation.data?.model?.label;
    const modelId = engines.data?.asr.active_model;
    return catalogue.data?.models.find((entry) => entry.repo_id === modelId)?.label ?? modelId;
  }, [catalogue.data?.models, dictation.data?.model?.label, engines.data?.asr.active_model, mode]);
  const chooseMode = (next: string | undefined) => {
    if (next !== 'fast' && next !== 'accurate') return;
    setMode(next);
    clearTranscriptionFailure();
    try {
      localStorage.setItem(TRANSCRIPTION_MODE_KEY, next);
    } catch {
      // A denied storage write should not prevent the current selection.
    }
  };
  const chooseDiarize = (next: boolean) => {
    setDiarize(next);
    try {
      localStorage.setItem(TRANSCRIPTION_DIARIZE_KEY, next ? '1' : '0');
    } catch {
      // A denied storage write should not prevent the current selection.
    }
  };
  const transcribe = async (audio: File) => {
    const outcome = await startTranscription(audio, mode, { diarize });
    if (outcome === 'not-ready') void fileReadiness.refetch();
  };
  const recording = useRecording((audio) => void transcribe(audio));
  const capturing = liveBusy || recording.isStarting || recording.isRecording;
  useEffect(() => {
    setTranscriptionsViewing(true);
    const unsubscribe = subscribeTranscriptions(setEntries);
    return () => {
      setTranscriptionsViewing(false);
      unsubscribe();
    };
  }, []);
  useEffect(() => {
    // A job that finished while this page was unmounted: show its result.
    if (!saved) return;
    setSelectedId(saved.id);
    const url = URL.createObjectURL(saved.file);
    setPlayer({ id: saved.id, url, name: saved.file.name });
    return () => revokeObjectUrl(url);
  }, [saved]);
  const historyRef = useRef<HTMLDivElement>(null);
  const detailRef = useRef<HTMLDivElement>(null);
  const [editing, setEditing] = useState<TranscriptEntry | null>(null);
  const query = search.trim();
  const visible = useMemo(
    () => (query ? entries.filter((entry) => historyMatch(entry, query)) : entries),
    [entries, query],
  );
  const copyText = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      toast.success(t('transcriptions.copied'));
    } catch {
      toast.error(t('transcriptions.copy_failed'));
    }
  };
  const selected = visible.find((entry) => entry.id === selectedId);
  const subtitlesAvailable = useMemo(
    () => !!selected && canExportTranscriptSubtitles(selected),
    [selected],
  );
  useEffect(() => {
    const next = visible[0]?.id ?? null;
    if (!visible.some((entry) => entry.id === selectedId) && selectedId !== next) {
      setSelectedId(next);
    }
  }, [selectedId, visible]);
  const remove = (id: number) => {
    try {
      removeTranscription(id);
      if (selectedId === id) setSelectedId(null);
    } catch {
      toast.error(t('modelSettings.failed'));
    }
  };
  const clearAll = () => {
    if (busy || capturing) return;
    try {
      localStorage.setItem(TRANSCRIPTIONS_KEY, '[]');
      setEntries([]);
      setSelectedId(null);
      setConfirmClear(false);
      window.dispatchEvent(new CustomEvent(TRANSCRIPTION_EVENT));
    } catch {
      toast.error(t('modelSettings.failed'));
    }
  };
  const exportText = async (
    list: TranscriptEntry[],
    format: TranscriptExportFormat = 'history',
  ) => {
    try {
      const text = formatTranscriptExport(list, { format });
      const result = await saveLocalFile(
        new Blob([text], {
          type:
            format === 'srt' ? 'application/x-subrip;charset=utf-8' : 'text/plain;charset=utf-8',
        }),
        format === 'history'
          ? `transcriptions_${new Date().toISOString().slice(0, 10)}.txt`
          : `transcript.${format === 'srt' ? 'srt' : 'txt'}`,
      );
      if (!result.canceled) toast.success(t('transcriptions.exported'));
    } catch (cause) {
      toast.error(t('clone.download_failed', { message: describeError(cause) }));
    }
  };
  const startLiveDictation = () => {
    const save = (entry: Partial<TranscriptEntry>) => {
      const saved = addTranscription(entry);
      setEntries(loadTranscriptions());
      setSelectedId(saved.id);
    };
    return live.start(save, recording.selectedInputId || undefined, (text) => save({ text }));
  };
  const focused = busy || capturing;
  const welcome = !entries.length && !busy && !capturing && !failed && liveState.stage === 'idle';
  return (
    <div className="flex h-full min-h-0 flex-col">
      {editing && (
        <TranscriptEditor entry={editing} copy={copyText} close={() => setEditing(null)} />
      )}
      <WorkspaceHeader>
        <h1 className="text-sm font-medium">{t('nav.transcribe')}</h1>
      </WorkspaceHeader>
      {focused ? (
        <CaptureSession
          live={live}
          state={liveState}
          recording={recording}
          busy={busy}
          file={file}
          cancelJob={cancelTranscription}
        />
      ) : (
        <div className="flex min-h-0 flex-1 @max-[40rem]:flex-col">
          {entries.length > 0 && (
            <SecondarySidebar
              title={t('projects.history')}
              icon={HistoryIcon}
              variant="library"
              className="flex flex-col"
              meta={query ? visible.length : entries.length}
            >
              <div className="relative">
                <SearchIcon className="pointer-events-none absolute start-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                  ref={searchInput}
                  className="ps-8 pe-9"
                  aria-label={t('transcriptions.search_placeholder')}
                  placeholder={t('transcriptions.search_placeholder')}
                  value={search}
                  onKeyDown={(event) => {
                    if (event.key === 'Escape' && !event.nativeEvent.isComposing) setSearch('');
                  }}
                  onChange={(event) => setSearch(event.target.value)}
                />
                {search && visible.length > 0 && (
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    className="absolute end-1 top-1/2 -translate-y-1/2"
                    aria-label={t('languagePicker.clearSearch')}
                    onClick={() => {
                      setSearch('');
                      searchInput.current?.focus();
                    }}
                  >
                    <XIcon />
                  </Button>
                )}
              </div>
              <div
                ref={historyRef}
                className="studio-scrollbar mt-3 min-h-0 flex-1 overflow-y-auto"
              >
                <VirtualList
                  items={visible}
                  scrollRef={historyRef}
                  getKey={(entry) => entry.id}
                  activeKey={selectedId}
                  estimateSize={72}
                  rowClassName="pb-1"
                  renderRow={(entry) => (
                    <div className="group/entry relative">
                      <button
                        className={cn(
                          'w-full rounded-lg ps-3 pe-9 py-2.5 text-start text-sm transition-colors hover:bg-accent/60',
                          selectedId === entry.id &&
                            'bg-primary/10 shadow-[inset_2px_0_0_var(--primary)] rtl:shadow-[inset_-2px_0_0_var(--primary)]',
                        )}
                        aria-pressed={selectedId === entry.id}
                        onClick={() => setSelectedId(entry.id)}
                      >
                        <p
                          className="line-clamp-2 text-[13px] leading-5 font-medium [overflow-wrap:anywhere]"
                          dir="auto"
                        >
                          <HistoryPreview entry={entry} query={query} />
                        </p>
                        <div className="mt-1 flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
                          <span className="inline-flex min-w-0 items-center gap-1">
                            <Clock3Icon className="size-3 shrink-0" aria-hidden="true" />
                            <span className="truncate">
                              {formatRelative(entry.timestamp, i18n.language)}
                            </span>
                          </span>
                          {entry.language && !['unknown', 'auto'].includes(entry.language) && (
                            <span className="inline-flex min-w-0 items-center gap-1">
                              <LanguagesIcon className="size-3 shrink-0" aria-hidden="true" />
                              <span className="truncate">{languageName(entry.language)}</span>
                            </span>
                          )}
                          {Number(entry.duration_s) > 0 && (
                            <span className="shrink-0 tabular-nums">
                              {Number(entry.duration_s).toFixed(1)}s
                            </span>
                          )}
                        </div>
                      </button>
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        aria-label={
                          t('transcriptions.copy') + ' · ' + preferredTranscript(entry).slice(0, 60)
                        }
                        title={t('transcriptions.copy')}
                        className="absolute end-1 top-1.5 text-muted-foreground transition-opacity [@media(hover:hover)]:opacity-0 group-hover/entry:opacity-100 group-focus-within/entry:opacity-100"
                        onClick={() => void copyText(preferredTranscript(entry))}
                      >
                        <CopyIcon />
                      </Button>
                    </div>
                  )}
                />
              </div>
              <div className="flex flex-wrap items-center justify-between gap-1 border-t border-border/40 pt-2">
                <Button size="sm" variant="ghost" onClick={() => void exportText(entries)}>
                  <DownloadIcon />
                  {t('transcriptions.export_title')}
                </Button>
                {confirmClear ? (
                  <div className="space-y-2 p-3 text-xs">
                    <p>
                      {t('transcriptions.clear_title')} ({entries.length})
                    </p>
                    <div className="flex gap-2">
                      <Button
                        size="sm"
                        variant="destructive"
                        disabled={busy || capturing}
                        onClick={clearAll}
                      >
                        {t('common.confirm')}
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setConfirmClear(false)}>
                        {t('common.cancel')}
                      </Button>
                    </div>
                  </div>
                ) : (
                  <Button
                    variant="ghost"
                    disabled={busy || capturing}
                    size="sm"
                    className="text-muted-foreground"
                    onClick={() => setConfirmClear(true)}
                  >
                    <Trash2Icon />
                    {t('transcriptions.clear_title')}
                  </Button>
                )}
              </div>
            </SecondarySidebar>
          )}
          <section className="@container/reader flex min-h-0 min-w-0 flex-1 flex-col">
            <div
              className={
                welcome
                  ? 'studio-scrollbar flex min-h-0 flex-1 flex-col overflow-y-auto px-4 py-6 @min-[32rem]/reader:px-6 @min-[32rem]/reader:py-10'
                  : 'studio-scrollbar max-h-[45%] shrink-0 overflow-y-auto border-b border-border/40 px-3 py-3 @min-[32rem]/reader:px-5 @min-[32rem]/reader:py-4'
              }
            >
              <div
                className={welcome ? 'mx-auto my-auto w-full max-w-xl' : 'mx-auto w-full max-w-4xl'}
              >
                {welcome && (
                  <div className="mb-7 text-center">
                    <div
                      aria-hidden="true"
                      className="mb-5 flex h-16 items-center justify-center gap-3 text-primary"
                    >
                      {[false, true].map((reverse, i) => (
                        <div
                          key={i}
                          className={
                            'flex items-center gap-1 ' + (reverse ? 'flex-row-reverse' : '')
                          }
                        >
                          {[5, 10, 7, 16, 24, 11, 8, 23, 37, 24, 12, 29, 52, 38, 17, 10].map(
                            (height, j) => (
                              <span
                                key={j}
                                className="w-0.5 rounded-full bg-current"
                                style={{ height, opacity: (j + 2) / 20 }}
                              />
                            ),
                          )}
                          {!reverse && <MicIcon className="ml-4 size-8" strokeWidth={1.6} />}
                        </div>
                      ))}
                    </div>
                    <h2 className="text-2xl font-semibold tracking-tight">
                      {t('homeUi.transcribe')}
                    </h2>
                  </div>
                )}
                <div className="flex flex-wrap items-center justify-center gap-2">
                  {mode === 'fast' && (
                    <div className="min-w-[min(13rem,100%)] flex-1 @max-[32rem]/reader:basis-full">
                      <DictationSetup
                        compact={!welcome}
                        currentId={dictation.data?.model?.id}
                        onPending={setPendingModel}
                        ready={dictationReadiness.data?.ready}
                        disabled={busy || capturing}
                        onReady={() => void dictationReadiness.refetch()}
                      />
                    </div>
                  )}
                  <input
                    ref={input}
                    type="file"
                    accept="audio/*,video/*,.wav,.mp3,.m4a,.flac,.ogg,.webm,.mov,.mp4"
                    className="hidden"
                    onChange={(event) => {
                      const audio = event.target.files?.[0];
                      event.target.value = '';
                      if (audio) void transcribe(audio);
                    }}
                  />
                  {!welcome && (
                    <>
                      <Button
                        variant="outline"
                        title={t('transcriptions.upload_media')}
                        disabled={busy || capturing || pendingModel || !fileReadiness.data?.ready}
                        onClick={() => input.current?.click()}
                      >
                        <UploadIcon />
                        <span className="sr-only @min-[30rem]/reader:not-sr-only">
                          {t('transcriptions.upload_media')}
                        </span>
                      </Button>
                      <Button
                        variant="outline"
                        disabled={busy || capturing || pendingModel || !fileReadiness.data?.ready}
                        onClick={() => void recording.start()}
                      >
                        <MicIcon />
                        {t('clone.record')}
                      </Button>
                      <Button
                        disabled={busy || capturing || pendingModel || !dictationReadiness.data?.ready}
                        title={
                          shortcut.data?.accelerator
                            ? `${t('engineSidebar.dictation')} · ${formatShortcut(shortcut.data.accelerator)}`
                            : undefined
                        }
                        onClick={() => void startLiveDictation()}
                      >
                        <KeyboardIcon />
                        {t('engineSidebar.dictation')}
                        {shortcut.data?.accelerator ? (
                          <kbd className="hidden rounded border border-border/50 bg-background/30 px-1.5 py-0.5 font-mono text-[10px] font-normal text-muted-foreground @min-[52rem]/reader:inline">
                            {formatShortcut(shortcut.data.accelerator)}
                          </kbd>
                        ) : null}
                      </Button>
                    </>
                  )}
                </div>
                {mode === 'accurate' && speechToTextOff && (
                  <div className="flex justify-center px-6 py-3">
                    <SpeechToTextOff
                      onEnabled={() => {
                        live.enabled();
                        void accurateReadiness.refetch();
                      }}
                    />
                  </div>
                )}
                {unchecked.length > 0 && (
                  <div className="flex justify-center border-b border-border/50 px-6 py-3">
                    <LoadFailed retry={() => unchecked.forEach((check) => void check.refetch())} />
                  </div>
                )}
                {mode === 'accurate' &&
                  !speechToTextOff &&
                  accurateReadiness.data &&
                  !accurateReadiness.data.ready && (
                    <div className="border-b border-border/50 px-6 py-3">
                      <NotReadyNotice
                        compact
                        className="mx-auto w-full max-w-4xl"
                        title={t('transcriptions.missing_model')}
                        action={<SetUpLink family="asr" />}
                      />
                    </div>
                  )}
                {job.awaitingModel && file && (
                  <div role="status" className="mt-3 flex flex-wrap items-center gap-2 text-sm">
                    <span className="min-w-0 flex-1 truncate" title={file.name}>
                      {file.name}
                    </span>
                    <Button
                      size="sm"
                      disabled={busy || capturing || pendingModel || !fileReadiness.data?.ready}
                      onClick={() => void transcribe(file)}
                    >
                      {t('common.retry')}
                    </Button>
                  </div>
                )}
                {welcome &&
                  !pendingModel &&
                  (fileReadiness.data?.ready || dictationReadiness.data?.ready) && (
                    <div className="mt-6 flex flex-wrap justify-center gap-2">
                      <Button
                        disabled={
                          busy || capturing || pendingModel || !dictationReadiness.data?.ready
                        }
                        onClick={() => void startLiveDictation()}
                      >
                        <KeyboardIcon />
                        {t('transcriptions.capture')}
                      </Button>
                      <Button
                        variant="outline"
                        disabled={busy || capturing || pendingModel || !fileReadiness.data?.ready}
                        onClick={() => input.current?.click()}
                      >
                        <UploadIcon />
                        {t('transcriptions.upload_media')}
                      </Button>
                      <Button
                        variant="outline"
                        disabled={busy || capturing || pendingModel || !fileReadiness.data?.ready}
                        onClick={() => void recording.start()}
                      >
                        <MicIcon />
                        {t('clone.record')}
                      </Button>
                    </div>
                  )}
                <div className="mt-3 flex flex-wrap items-center justify-center gap-3">
                  <ToggleGroup
                    value={[mode]}
                    onValueChange={(value) => chooseMode(value[0])}
                    disabled={busy || capturing}
                    size="sm"
                    spacing={0}
                    aria-label={t('transcriptions.mode_label')}
                    className="rounded-lg border border-border/50 bg-background/25 p-0.5"
                  >
                    <ToggleGroupItem
                      value="fast"
                      title={t('transcriptions.mode_fast_desc')}
                      className="gap-1.5"
                    >
                      <GaugeIcon />
                      {t('transcriptions.mode_fast')}
                    </ToggleGroupItem>
                    <ToggleGroupItem
                      value="accurate"
                      title={t('transcriptions.mode_accurate_desc')}
                      className="gap-1.5"
                    >
                      <ScanTextIcon />
                      {t('transcriptions.mode_accurate')}
                    </ToggleGroupItem>
                  </ToggleGroup>
                  {mode === 'accurate' ? (
                    <label className="inline-flex items-center gap-2 px-1 text-xs text-muted-foreground">
                      <Switch
                        size="sm"
                        checked={diarize}
                        onCheckedChange={chooseDiarize}
                        disabled={busy || capturing}
                      />
                      {t('transcriptions.identify_speakers')}
                    </label>
                  ) : null}
                  {mode === 'accurate' && selectedModel ? (
                    <span
                      className="inline-flex min-w-0 max-w-72 items-center gap-1.5 px-1 text-xs text-muted-foreground"
                      title={t('transcriptions.active_model', { model: selectedModel })}
                    >
                      {mode === 'accurate' ? (
                        <ScanTextIcon className="size-3.5 shrink-0" aria-hidden="true" />
                      ) : (
                        <KeyboardIcon className="size-3.5 shrink-0" aria-hidden="true" />
                      )}
                      <span className="truncate">{selectedModel}</span>
                    </span>
                  ) : null}
                </div>
                {(dictationReadiness.data?.ready || mode === 'accurate') && (
                  <details className="mt-2">
                    <summary
                      className={
                        'cursor-pointer text-xs text-muted-foreground ' +
                        (welcome ? 'text-center' : '')
                      }
                    >
                      {t('recording.input_device')}
                    </summary>
                    <div className="mt-3 flex flex-wrap items-center gap-3">
                      <RecordingInputs rec={recording} disabled={busy || liveBusy} />
                    </div>
                  </details>
                )}
              </div>
            </div>
            {(liveState.stage === 'error' || (liveState.stage === 'done' && !liveState.text)) && (
              <div className="space-y-2 border-b border-border/50 px-6 py-4">
                <div
                  className="flex items-center gap-3 text-sm"
                  role={liveState.stage === 'error' ? 'alert' : 'status'}
                >
                  <KeyboardIcon className="size-4 text-primary" />
                  <span>
                    {liveState.stage === 'error'
                      ? t(
                          liveState.issue === 'off'
                            ? 'asr_missing.off'
                            : liveState.issue === 'model'
                              ? 'transcriptions.missing_model'
                              : 'transcriptions.failed',
                        )
                      : t('capture.no_speech')}
                  </span>
                  {liveState.issue === 'off' && (
                    <EnableSpeechToTextButton onEnabled={live.enabled} />
                  )}
                  {liveState.issue === 'model' && <SetUpLink family="dictation" />}
                  {liveState.stage === 'error' && liveState.text && (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() =>
                        void navigator.clipboard
                          .writeText(liveState.text)
                          .then(() => toast.success(t('transcriptions.copied')))
                          .catch(() => toast.error(t('transcriptions.copy_failed')))
                      }
                    >
                      <CopyIcon />
                      {t('transcriptions.copy')}
                    </Button>
                  )}
                  {!liveBusy && (
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      onClick={() => live.cancel()}
                      aria-label={t('common.dismiss')}
                    >
                      <XIcon />
                    </Button>
                  )}
                </div>
                {liveState.text && (
                  <p
                    className="max-w-4xl select-text text-sm leading-relaxed whitespace-pre-wrap"
                    aria-live="polite"
                  >
                    {liveState.text}
                  </p>
                )}
              </div>
            )}
            {failed && (
              <TranscriptionFailure
                failure={failed}
                retryDisabled={!file || busy}
                onRetry={() => file && void transcribe(file)}
                onDismiss={clearTranscriptionFailure}
              />
            )}
            {entries.length > 0 && (
              <div
                ref={detailRef}
                className="studio-scrollbar min-h-0 flex-1 overflow-y-auto px-3 py-2 @min-[32rem]/reader:px-6 @min-[32rem]/reader:py-5"
              >
                {selected ? (
                  <article className="mx-auto max-w-3xl space-y-6 py-3">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex min-w-0 flex-wrap items-center gap-3 text-xs text-muted-foreground">
                        <span className="inline-flex items-center gap-1">
                          <Clock3Icon className="size-3" aria-hidden="true" />
                          {new Date(selected.timestamp).toLocaleString()}
                        </span>
                        {selected.language && !['unknown', 'auto'].includes(selected.language) ? (
                          <span className="inline-flex items-center gap-1">
                            <LanguagesIcon className="size-3" aria-hidden="true" />
                            {selected.language}
                          </span>
                        ) : null}
                      </div>
                      <div className="flex flex-wrap gap-1">
                        <Button variant="outline" size="sm" onClick={() => setEditing(selected)}>
                          <PencilIcon />
                          {t('clone.edit')}
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => void copyText(preferredTranscript(selected))}
                        >
                          <CopyIcon />
                          {t('transcriptions.copy')}
                        </Button>
                        <Popover key={selected.id}>
                          <PopoverTrigger render={<Button variant="outline" size="sm" />}>
                            <DownloadIcon />
                            {t('transcriptions.export')}
                          </PopoverTrigger>
                          <PopoverContent
                            align="end"
                            className="flex w-60 flex-col items-stretch gap-1 p-1.5 [&_button]:justify-start"
                          >
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => void exportText([selected])}
                            >
                              <DownloadIcon />
                              {t('projects.history')} · TXT
                            </Button>
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => void exportText([selected], 'text')}
                            >
                              <FileTextIcon />
                              {t('transcriptions.export_plain')}
                            </Button>
                            <Button
                              variant="ghost"
                              size="sm"
                              disabled={!subtitlesAvailable}
                              aria-describedby={
                                !subtitlesAvailable ? 'transcript-subtitle-hint' : undefined
                              }
                              title={t('transcriptions.original_transcript')}
                              onClick={() => void exportText([selected], 'srt')}
                            >
                              <DownloadIcon />
                              {t('transcriptions.export_srt')}
                            </Button>
                            {!subtitlesAvailable && (
                              <p
                                id="transcript-subtitle-hint"
                                className="px-3 pb-2 text-xs leading-5 text-muted-foreground"
                              >
                                {t('transcriptions.timestamps_unavailable')}
                              </p>
                            )}
                          </PopoverContent>
                        </Popover>
                        <Button
                          variant="ghost"
                          size="icon-sm"
                          aria-label={t('transcriptions.delete')}
                          onClick={() => remove(selected.id)}
                        >
                          <Trash2Icon />
                        </Button>
                      </div>
                    </div>
                    <p
                      className="select-text text-base leading-7 whitespace-pre-wrap [overflow-wrap:anywhere] @min-[32rem]/reader:text-lg @min-[32rem]/reader:leading-8"
                      dir="auto"
                    >
                      {preferredTranscript(selected)}
                    </p>
                    {preferredTranscript(selected).trim() !== selected.text.trim() ? (
                      <details className="rounded-lg border border-border/50 p-4">
                        <summary className="cursor-pointer text-sm font-medium text-muted-foreground">
                          {t('transcriptions.original_transcript')}
                        </summary>
                        <p className="mt-3 whitespace-pre-wrap text-sm leading-7 text-muted-foreground">
                          {selected.text}
                        </p>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => void copyText(selected.text)}
                        >
                          <CopyIcon />
                          {t('transcriptions.copy')}
                        </Button>
                      </details>
                    ) : null}
                    {selected.segments?.length > 0 &&
                      (selected.segments.length > 1 ||
                        (selected.timestamps_available !== false &&
                          selected.segments[0]?.start != null &&
                          selected.segments[0]?.end != null)) && (
                        <TranscriptSegments
                          key={selected.id}
                          segments={selected.segments}
                          scrollRef={detailRef}
                        />
                      )}
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-muted-foreground"
                      onClick={() => {
                        const language =
                          selected.language && !['unknown', 'auto'].includes(selected.language)
                            ? selected.language
                            : undefined;
                        setCloneSetting('text', preferredTranscript(selected));
                        if (language) setCloneSetting('language', language);
                        runRendererTask('Reuse transcription in voice cloning', () =>
                          navigate({ to: '/clone' }),
                        );
                      }}
                    >
                      <FileTextIcon />
                      {t('clone.history_reuse')}
                    </Button>
                  </article>
                ) : (
                  <div className="mx-auto flex min-h-64 max-w-lg flex-col items-center justify-center px-6 text-center">
                    <div className="mb-4 flex size-14 items-center justify-center rounded-2xl bg-primary/10 text-primary">
                      {search ? (
                        <FileTextIcon className="size-6" />
                      ) : (
                        <MicIcon className="size-6" />
                      )}
                    </div>
                    <h2 className="text-lg font-semibold">
                      {t(
                        search ? 'transcriptions.empty_search_title' : 'transcriptions.empty_title',
                      )}
                    </h2>
                    {search ? (
                      <Button
                        className="mt-3"
                        variant="outline"
                        size="sm"
                        onClick={() => {
                          setSearch('');
                          focusSidebarControl(searchInput.current);
                        }}
                      >
                        {t('languagePicker.clearSearch')}
                      </Button>
                    ) : null}
                  </div>
                )}
              </div>
            )}
            {player && selected?.id === player.id && (
              <div className="shrink-0 border-t border-border/50 p-4">
                <p className="mb-2 truncate text-xs text-muted-foreground">{player.name}</p>
                <WaveformPlayer
                  key={player.url}
                  src={player.url}
                  source="transcription-reference"
                />
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
