import { Spinner } from '@/components/ui/spinner';
import { LoadFailed } from '@/components/load-failed';
import { MicPreviewButton } from './mic-preview-button';
import { createGenerationSession } from './generation-session';
import { useConversion, setConversion } from './conversion-state';
import { Link } from '@tanstack/react-router';
import { MediaInput } from './media-input';
import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ArrowLeftRightIcon, MicIcon, SquareIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { LanguagePicker } from '@/features/clone/language-picker';
import { CONVERT_SOURCE_LANGUAGES } from './convert-languages';
import { PipelineFailure } from '@/components/pipeline-failure';
import { AgentFixButton } from '@/components/agent-fix-button';
import { ProfileAvatar } from '@/components/profile-avatar';
import { WaveformPlayer } from '@/components/waveform-player';
import { SaveAudioButton } from '@/components/save-audio-button';
import { useEngines } from '@/hooks/use-engines';
import { useProfiles } from '@/hooks/use-profiles';
import { useRecording } from '@/hooks/use-recording';
import { ApiError, apiPath, describeError } from '@/lib/api/client';
import { ASR_DISABLED } from '@/lib/speech-to-text';
import { EnableSpeechToTextButton } from '@/components/speech-to-text-off';
import {
  convertSinging,
  convertSpeech,
  fetchSingingStatus,
  type ConvertResult,
} from '@/lib/api/convert';
import { queryKeys } from '@/lib/query';
import { beginAppActivity } from '@/lib/app-activity';
import { revokeObjectUrl } from '@/lib/audio/object-url';

// Containers the backend can swap the voice in (#3750). WebM stays audio.
const VIDEO_PATTERN = /\.(mp4|mov|m4v|mkv)$/i;
const isVideoFile = (file: File | null) => !!file && VIDEO_PATTERN.test(file.name);

export const convertSession = createGenerationSession({ needsModel: false, speechOff: false });

export function ConvertVoice() {
  const { t } = useTranslation();
  const profiles = useProfiles();
  const engines = useEngines();
  const canClone = engines.activeTtsReady && engines.activeTts?.supports_cloning === true;
  // Keep my delivery (#3421) runs on any installed engine that converts speech
  // to speech, not only the active one.
  const canKeepDelivery = (engines.data?.tts?.backends ?? []).some(
    (b) =>
      b.available && b.supports_voice_conversion === true && b.routing_status !== 'unavailable',
  );
  const client = useQueryClient();
  const singingStatus = useQuery({
    queryKey: ['singing-status'],
    queryFn: ({ signal }) => fetchSingingStatus(signal),
    staleTime: 0,
    retry: false,
  });
  const singingAvailable = singingStatus.isSuccess && singingStatus.data.available;

  const {
    file,
    voice,
    search,
    match,
    keepDelivery: keepDeliveryChoice,
    singing: singingChoice,
    language,
    result,
  } = useConversion();
  // A video always swaps the voice in place: re-speaking could not stay in sync.
  const video = isVideoFile(file);
  const keepDelivery = keepDeliveryChoice || video;
  const singing = singingChoice && !video;
  const ready = singing ? singingAvailable : keepDelivery ? canKeepDelivery : canClone;
  useEffect(() => {
    if (singingChoice && (singingStatus.isError || singingStatus.data?.available === false)) {
      setConversion('singing', false);
    }
  }, [singingChoice, singingStatus.isError, singingStatus.data?.available]);
  const setFile = (value: File | null) => setConversion('file', value);
  const setVoice = (value: string) => setConversion('voice', value);
  const setSearch = (value: string) => setConversion('search', value);
  const setMatch = (value: boolean) => setConversion('match', value);
  const setKeepDelivery = (value: boolean) => setConversion('keepDelivery', value);
  const setLanguage = (value: string) => setConversion('language', value);
  const setResult = (value: ConvertResult | null) => setConversion('result', value);
  const [sourceUrl, setSourceUrl] = useState('');
  const { needsModel, speechOff, error, request } = convertSession.useSession();
  const [monitoring, setMonitoring] = useState(false);
  const busy = !!request || monitoring;
  const patch = convertSession.patch;
  const invalidate = () => {
    convertSession.request?.abort();
    patch({ request: null, error: '' });
    setResult(null);
    patch({ needsModel: false, speechOff: false });
  };
  const ingest = (next: File) => {
    if (
      !next.size ||
      !(
        next.type.startsWith('audio/') ||
        isVideoFile(next) ||
        /\.(mp3|wav|m4a|flac|ogg|opus|aac|aiff|webm)$/i.test(next.name)
      )
    ) {
      patch({ error: t('clone.unsupported_audio') });
      return;
    }
    invalidate();
    setFile(next);
    if (isVideoFile(next)) setConversion('singing', false);
  };
  const recording = useRecording(ingest, false);
  const recordingBusy = recording.isStarting || recording.isRecording;
  useEffect(() => {
    const url = file ? URL.createObjectURL(file) : '';
    setSourceUrl(url);
    return () => {
      if (url) revokeObjectUrl(url);
    };
  }, [file]);
  // Match the backend's profile conditioning: designs use their saved sample
  // or instructions; clones need a reference (a locked take takes precedence).
  // Keep my delivery converts into a recording, so a design without a saved
  // sample has nothing to convert into.
  const voices = (profiles.data ?? []).filter(
    (p) =>
      (!keepDelivery && p.kind === 'design') ||
      p.ref_audio_path ||
      (p.is_locked && p.locked_audio_path),
  );
  const valid = ready && file && (singing || voices.some((p) => p.id === voice)) && !recordingBusy;
  const run = async () => {
    if (!valid || convertSession.request) return;
    const controller = new AbortController();
    convertSession.start(controller);
    const finishTranscription =
      singing || keepDelivery ? () => {} : beginAppActivity('transcription');
    const finishSynthesis = beginAppActivity('synthesis');
    patch({ needsModel: false, speechOff: false });
    setResult(null);
    try {
      const converted = singing
        ? await convertSinging(file, controller.signal)
        : await convertSpeech(file, voice, match, controller.signal, language, keepDelivery);
      if (!controller.signal.aborted) {
        setResult(converted);
        void client.invalidateQueries({ queryKey: queryKeys.history });
      }
    } catch (e) {
      if (!controller.signal.aborted) {
        const detail = e instanceof ApiError ? e.payload?.detail : null;
        const code =
          detail && typeof detail === 'object' && 'error' in detail ? detail.error : null;
        patch({
          speechOff: code === ASR_DISABLED,
          needsModel: code === 'asr_model_missing' || code === 'voice_conversion_engine_missing',
        });
        patch({ error: describeError(e) });
      }
    } finally {
      finishTranscription();
      finishSynthesis();
      convertSession.finish(controller);
    }
  };
  // Enabling takes a moment: a changed input clears `speechOff` meanwhile, and a
  // refused run on the new input must not be retried with the old one. Leaving
  // the page drops the retry too.
  const latest = useRef<{ run: () => Promise<void>; speechOff: boolean } | null>(null);
  useEffect(() => {
    latest.current = { run, speechOff };
    return () => {
      latest.current = null;
    };
  });
  const retryEnabled = () => {
    if (latest.current?.speechOff) void latest.current.run();
  };
  return (
    <div className="mx-auto w-full max-w-3xl studio-panel p-4 @min-[36rem]:p-6 space-y-6">
      <div>
        <p className="mt-1 text-sm text-muted-foreground">
          {t(singing ? 'convert.singing_hint' : 'convert.need_source_and_voice')}
        </p>
      </div>
      {singingAvailable && (
        <div className="space-y-1">
          <label className="flex items-center gap-3 text-sm">
            <Switch
              checked={singing}
              disabled={busy || video || recordingBusy}
              onCheckedChange={(value) => {
                invalidate();
                setConversion('singing', value);
              }}
            />
            {t('convert.singing')}
          </label>
        </div>
      )}
      <section className="space-y-3" aria-label={t('convert.source_kicker')}>
        <h3 className="text-sm font-medium">{t('convert.source_kicker')}</h3>
        <MediaInput
          file={file}
          label={t('convert.source_kicker')}
          hint={t('convert.drop_audio')}
          disabled={recordingBusy || monitoring}
          onFile={ingest}
          video={singing ? false : 'conversion'}
        />
        {sourceUrl &&
          (video ? (
            <video
              src={sourceUrl}
              controls
              className="max-h-60 w-full rounded-md bg-black"
              aria-label={t('convert.video_result')}
            />
          ) : (
            <WaveformPlayer src={sourceUrl} source="convert-source" height={36} />
          ))}
        <div className="flex items-center gap-2">
          <Button
            variant="ghost"
            disabled={recording.isStarting || monitoring}
            onClick={() => {
              if (recording.isRecording) recording.stop();
              else {
                invalidate();
                void recording.start();
              }
            }}
          >
            {recording.isRecording ? <SquareIcon /> : <MicIcon />}
            {recording.isRecording ? t('clone.stop_recording') : t('clone.record')}
          </Button>
          {file && (
            <Button
              variant="ghost"
              disabled={monitoring}
              onClick={() => {
                invalidate();
                setFile(null);
              }}
            >
              {t('clone.clear')}
            </Button>
          )}
        </div>
      </section>
      {!singing && (
        <section className="space-y-3" aria-label={t('convert.target_voice')}>
          <h3 className="text-sm font-medium">{t('convert.target_voice')}</h3>
          <Input
            aria-label={t('convert.pick_voice')}
            placeholder={t('convert.pick_voice')}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <div className="max-h-48 space-y-1 overflow-y-auto">
            {voices
              .filter((p) => p.name.toLocaleLowerCase().includes(search.toLocaleLowerCase()))
              .map((p) => (
                <Button
                  key={p.id}
                  variant={voice === p.id ? 'secondary' : 'ghost'}
                  className="w-full justify-start"
                  disabled={monitoring}
                  aria-pressed={voice === p.id}
                  onClick={() => {
                    invalidate();
                    setVoice(p.id);
                  }}
                >
                  <ProfileAvatar name={p.name} imageUrl={p.image_url} className="size-6" />
                  {p.name}
                </Button>
              ))}
            {!voices.length &&
              (profiles.data ? (
                <p className="text-sm text-muted-foreground">
                  {keepDelivery && profiles.data.length
                    ? t('convert.keep_delivery_no_voices')
                    : t('clone.no_profiles')}
                </p>
              ) : profiles.isError ? (
                <LoadFailed
                  message={t('pronunciation.voices_error')}
                  retry={() => void profiles.refetch()}
                />
              ) : (
                <Spinner aria-label={t('common.loading')} />
              ))}
          </div>
        </section>
      )}
      {!singing && (
        <div className="space-y-1">
          <label className="flex items-center gap-3 text-sm">
            <Switch
              checked={keepDelivery}
              disabled={busy || video}
              onCheckedChange={(value) => {
                invalidate();
                setKeepDelivery(value);
              }}
            />
            {t('convert.keep_delivery')}
          </label>
          <p className="text-xs text-muted-foreground">
            {video ? t('convert.video_hint') : t('convert.keep_delivery_hint')}
          </p>
          {keepDelivery &&
            !video &&
            ready &&
            !request &&
            !recordingBusy &&
            voices.some((p) => p.id === voice) && (
              <MicPreviewButton profile={voice} onActive={setMonitoring} />
            )}
        </div>
      )}
      {!singing && !keepDelivery && (
        <div className="space-y-2 text-sm">
          <p>{t('convert.source_language')}</p>
          <div>
            <LanguagePicker
              value={language}
              supportedOptions={CONVERT_SOURCE_LANGUAGES}
              recentsScope="convert-source-language"
              disabled={busy}
              onValueChange={(value) => {
                invalidate();
                setLanguage(value);
              }}
            />
          </div>
        </div>
      )}
      {!singing && !keepDelivery && (
        <div className="space-y-1">
          <label className="flex items-center gap-3 text-sm">
            <Switch
              checked={match}
              onCheckedChange={(value) => {
                invalidate();
                setMatch(value);
              }}
            />
            {t('convert.match_duration')}
          </label>
          <p className="text-xs text-muted-foreground">{t('convert.match_duration_hint')}</p>
        </div>
      )}
      {!singing && engines.isError && !engines.data && !busy && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground"
        >
          <span>{describeError(engines.error)}</span>
          <Button variant="outline" size="sm" onClick={engines.retry}>
            {t('common.retry')}
          </Button>
        </div>
      )}
      {!singing && !engines.data && !engines.isError && !busy && (
        <Spinner aria-label={t('common.loading')} />
      )}
      {!singing && !ready && engines.data && !busy && (
        <div
          role="status"
          className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground"
        >
          <span>
            {keepDelivery
              ? t('convert.keep_delivery_engine_required')
              : t('convert.cloning_required')}
          </span>
          <Link
            to="/settings/models/$family"
            params={{ family: 'tts' }}
            className="font-medium text-primary hover:underline"
          >
            {t('modelSettings.models')}
          </Link>
        </div>
      )}
      {error && (
        <PipelineFailure
          fallback={error}
          onDismiss={() => patch({ error: '' })}
          action={
            speechOff ? (
              <EnableSpeechToTextButton onEnabled={retryEnabled} />
            ) : needsModel ? (
              <div className="flex shrink-0 items-center gap-2">
                <Link
                  to="/settings/models/$family"
                  params={{ family: keepDelivery ? 'tts' : 'asr' }}
                  className="text-xs font-medium text-primary hover:underline"
                >
                  {t('modelSettings.models')}
                </Link>
                <AgentFixButton
                  request={
                    keepDelivery
                      ? `Install CosyVoice 3 so Voice Conversion can keep the speaker's delivery, then keep the current source and target voice available for retry. Conversion reported: ${error}`
                      : `Restore local ASR readiness for Voice Conversion, then keep the current source and target voice available for retry. Conversion reported: ${error}`
                  }
                />
              </div>
            ) : undefined
          }
        />
      )}
      <div className="flex items-center gap-2">
        <Button className="min-w-48" disabled={!valid || busy} onClick={() => void run()}>
          <ArrowLeftRightIcon />
          {request ? t('convert.converting') : t('convert.convert')}
        </Button>
        {request && (
          <Button variant="ghost" onClick={invalidate}>
            {t('common.cancel')}
          </Button>
        )}
      </div>
      {result && (
        <section className="space-y-3 border-t pt-4" aria-label={t('convert.result_kicker')}>
          <div className="flex items-center justify-between gap-3">
            <h3 className="text-sm font-medium">{t('convert.result_kicker')}</h3>
            <SaveAudioButton
              url={apiPath(result.video_url ?? result.audio_url)}
              suggestedName={`voicestudio-${result.id}${result.video_url ? (/\.\w+$/.exec(result.video_url)?.[0] ?? '.mp4') : '.wav'}`}
            />
          </div>
          {result.video_url ? (
            <video
              src={apiPath(result.video_url)}
              controls
              className="max-h-80 w-full rounded-md bg-black"
              aria-label={t('convert.video_result')}
            />
          ) : (
            <WaveformPlayer src={apiPath(result.audio_url)} source="convert-result" height={40} />
          )}
          {result.notes?.includes('no_separation') && (
            <p role="status" className="text-xs text-muted-foreground">
              {t('convert.video_no_separation')}
            </p>
          )}
          {result.notes?.includes('no_background') && (
            <p role="status" className="text-xs text-muted-foreground">
              {result.message}
            </p>
          )}
          {result.notes?.includes('audio_only') && (
            <p role="status" className="text-xs text-muted-foreground">
              {t('convert.video_audio_only')}
            </p>
          )}
          {result.text && (
            <p className="text-sm">
              <span className="text-muted-foreground">{t('convert.transcript')}: </span>
              {result.text}
            </p>
          )}
        </section>
      )}
    </div>
  );
}
