import { Spinner } from '@/components/ui/spinner';
import { LoadFailed } from '@/components/load-failed';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
// @ts-expect-error Shared JSX component has no declaration file.
import SearchableSelect from '@shared/components/SearchableSelect';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { PipelineFailure } from '@/components/pipeline-failure';
import { EngineInstall } from '@/features/settings/engine-install';
import { trackTitle, type Track } from '@/features/music/music-profile';
import { useHistory } from '@/hooks/use-history';
import { ApiError, apiFetch, describeError } from '@/lib/api/client';
import { fetchSfxStatus, SFX_ENGINE_ID, sfxErrorKey, sfxReasonKey } from '@/lib/api/sfx';
import { saveLocalFile } from '@/lib/local-export';
import { acquireSynthesis } from '@/lib/synthesis-lock';
import { beginAppActivity } from '@/lib/app-activity';
import type { Draft, Mode } from './longform-session';
import type { StoryTimeline } from './story-timeline-model';

const MAX_SOUNDTRACK_SECONDS = 7200;

export interface Cue {
  id: string;
  prompt: string;
  seconds: number;
}

// English prose cues are recognised locally, avoiding another model installation.
// The English phrases below are editable MOSS model prompts, not UI labels.
// Keep them in the detected prose language regardless of the app locale.
const sounds = [
  [/\b(?:footsteps?|boots? (?:crunched|clattered)|steps? echoed)\b/i, 'Footsteps'],
  [
    /\b(?:doorbell|door (?:slammed|creaked|opened|closed)|knock(?:ed|ing)? (?:at|on) the door)\b/i,
    'Door sound',
  ],
  [/\b(?:thunder|lightning struck)\b/i, 'Thunder'],
  [/\b(?:rain (?:fell|pattered|drummed|poured)|raindrops|downpour)\b/i, 'Rain'],
  [/\b(?:wind (?:howled|whistled|rustled)|gust of wind)\b/i, 'Wind'],
  [/\b(?:explosion|exploded|gunshots?|gunfire)\b/i, 'Explosion or gunfire'],
  [/\b(?:waves (?:crashed|lapped)|surf roared)\b/i, 'Ocean waves'],
  [/\b(?:glass (?:broke|shattered)|shattering glass)\b/i, 'Breaking glass'],
  [/\b(?:birds? (?:chirped|sang)|birdsong)\b/i, 'Birdsong'],
  [/\b(?:phone rang|telephone rang|alarm (?:rang|sounded)|bell rang)\b/i, 'Ringing'],
] as const;

export function suggestSoundCues(lines: Draft['lines'], timeline: StoryTimeline): Cue[] {
  const clips = new Map(timeline.clips.map((clip) => [clip.id, clip]));
  return lines
    .flatMap((line) => {
      const clip = clips.get(line.id);
      if (!clip) return [];
      const text = line.text.replace(/\[[^\]]*\]/g, '');
      const match = sounds.find(([pattern]) => pattern.test(text));
      if (!match) return [];
      const offset = text.search(match[0]) / Math.max(1, text.length);
      return [
        {
          id: line.id,
          prompt: `${match[1]}, isolated sound effect, no speech. Scene: ${text}`.slice(0, 500),
          seconds: Math.round((clip.start + offset * (clip.end - clip.start)) * 10) / 10,
        },
      ];
    })
    .slice(0, 50);
}

export function StorySoundtrack({
  draft,
  mode,
  timeline,
  disabled,
  onBusy,
}: {
  draft: Draft;
  mode: Mode;
  timeline: StoryTimeline;
  disabled: boolean;
  onBusy: (busy: boolean) => void;
}) {
  const { t } = useTranslation();
  const [opened, setOpened] = useState(false);
  const [visible, setVisible] = useState(false);
  return (
    <details
      className="studio-panel p-3"
      onToggle={(event) => {
        const open = event.currentTarget.open;
        setVisible(open);
        if (open) setOpened(true);
      }}
    >
      <summary className="cursor-pointer text-sm font-medium">{t('stories.soundtrack')}</summary>
      {opened && (
        <SoundtrackEditor
          draft={draft}
          mode={mode}
          timeline={timeline}
          visible={visible}
          disabled={disabled}
          onBusy={onBusy}
        />
      )}
    </details>
  );
}

function SoundtrackEditor({
  draft,
  mode,
  timeline,
  visible,
  disabled,
  onBusy,
}: {
  draft: Draft;
  mode: Mode;
  timeline: StoryTimeline;
  visible: boolean;
  disabled: boolean;
  onBusy: (busy: boolean) => void;
}) {
  const { t } = useTranslation();
  const musicHistory = useHistory('music', visible);
  const [music, setMusic] = useState('');
  const [gain, setGain] = useState(25);
  const [cues, setCues] = useState<Cue[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const status = useQuery({
    queryKey: ['sfx-status'],
    queryFn: ({ signal }) => fetchSfxStatus(signal),
    enabled: visible && cues.length > 0,
    refetchInterval: (query) => {
      const info = query.state.data;
      // Retry a failed availability check, but never poll an unsupported host.
      return (info ? info.supported && !info.available : query.state.status === 'error')
        ? 5000
        : false;
    },
  });
  useEffect(() => () => controller.current?.abort(), []);
  const tracks = (musicHistory.data ?? []).filter(
    (track) => track.mode === 'music' && track.audio_path,
  ) as Track[];
  const blocked = disabled || busy;
  const cannotGenerate = cues.length > 0 && !status.data?.available;
  const renderedSeconds = draft.outputChapters.reduce(
    (sum, chapter) =>
      sum + (chapter.duration_ms != null ? chapter.duration_ms / 1000 : (chapter.duration_s ?? 0)),
    0,
  );
  const tooLong = renderedSeconds > MAX_SOUNDTRACK_SECONDS;
  const maxPrompt = status.data?.max_prompt_chars ?? 500;
  const updateCue = (id: string, patch: Partial<Cue>) =>
    setCues((current) => current.map((cue) => (cue.id === id ? { ...cue, ...patch } : cue)));

  const render = async () => {
    if (blocked || controller.current || cannotGenerate || tooLong) return;
    const release = cues.length ? acquireSynthesis() : () => {};
    if (!release) return setError(t('tts_errors.generation_in_progress'));
    const finish = cues.length ? beginAppActivity('synthesis') : () => {};
    const current = new AbortController();
    controller.current = current;
    setError('');
    setBusy(true);
    onBusy(true);
    try {
      const effects = cues.map((cue) => ({
        prompt: cue.prompt.trim(),
        duration: status.data?.default_seconds,
        seconds: cue.seconds,
      }));
      current.signal.throwIfAborted();
      const response = await apiFetch('/stories/soundtrack', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: current.signal,
        body: JSON.stringify({
          narration: draft.output,
          music: music || null,
          music_gain: gain / 100,
          effects,
        }),
      });
      const blob = await response.blob();
      current.signal.throwIfAborted();
      await saveLocalFile(blob, 'soundtrack.' + (draft.output.endsWith('.mp3') ? 'mp3' : 'm4b'));
    } catch (cause) {
      if (!current.signal.aborted) {
        const detail = cause instanceof ApiError ? cause.payload?.detail : null;
        const code =
          detail && typeof detail === 'object' ? (detail as { code?: unknown }).code : null;
        setError(
          typeof code === 'string' && code.startsWith('sfx_')
            ? t(sfxErrorKey(cause), {
                min: status.data?.min_seconds,
                max: status.data?.max_seconds,
                max_chars: maxPrompt,
              })
            : code === 'soundtrack_probe_failed'
              ? t('stories.probeFailed')
              : describeError(cause),
        );
      }
    } finally {
      finish();
      release();
      controller.current = null;
      setBusy(false);
      onBusy(false);
    }
  };

  return (
    <div className="space-y-3 pt-3 text-sm">
      <p className={tooLong ? 'text-destructive' : 'text-xs text-muted-foreground'}>
        {t('calls.max_duration')} · {t('calls.minutes', { minutes: MAX_SOUNDTRACK_SECONDS / 60 })}
      </p>
      <label className="block space-y-1">
        <span>{t('stories.backgroundMusic')}</span>
        <SearchableSelect
          value={music}
          options={tracks.map((track) => ({ value: track.id, label: trackTitle(track) }))}
          onChange={setMusic}
          disabled={blocked}
          ariaLabel={t('stories.backgroundMusic')}
          placeholder={t('stories.backgroundMusic')}
          menuPortal
        />
      </label>
      {musicHistory.isError && <PipelineFailure fallback={describeError(musicHistory.error)} />}
      {music && (
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex flex-1 items-center gap-2">
            {t('player.volume')} {gain}%
            <input
              aria-label={t('player.volume')}
              type="range"
              min={0}
              max={100}
              value={gain}
              onChange={(event) => setGain(Number(event.target.value))}
              disabled={blocked}
              className="flex-1 accent-primary"
            />
          </label>
          <Button size="xs" variant="ghost" disabled={blocked} onClick={() => setMusic('')}>
            {t('common.remove', { term: t('stories.backgroundMusic') })}
          </Button>
        </div>
      )}
      <div className="flex items-center flex-wrap gap-2">
        {mode === 'stories' && timeline.measured && (
          <Button
            size="sm"
            variant="outline"
            disabled={blocked}
            onClick={() => {
              const known = new Set(cues.map((cue) => cue.id));
              const additions = suggestSoundCues(draft.lines, timeline).filter(
                (cue) => !known.has(cue.id),
              );
              setError(!additions.length && !cues.length ? t('stories.noSoundCues') : '');
              setCues([...cues, ...additions].slice(0, 50));
            }}
          >
            {t('stories.suggestEffects')}
          </Button>
        )}
        <Button
          size="sm"
          variant="outline"
          disabled={blocked || cues.length >= 50}
          onClick={() =>
            setCues((current) => [...current, { id: crypto.randomUUID(), prompt: '', seconds: 0 }])
          }
        >
          {t('stories.addEffect')}
        </Button>
      </div>
      {cues.length > 0 &&
        !status.data &&
        (status.isError ? (
          <LoadFailed retry={() => void status.refetch()} />
        ) : (
          <Spinner aria-label={t('common.loading')} />
        ))}
      {cues.length > 0 && status.data && !status.data.available && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-muted-foreground">{t(sfxReasonKey(status.data.reason_code))}</span>
          {status.data.supported && !status.data.installed && (
            <EngineInstall id={SFX_ENGINE_ID} active={visible} />
          )}
        </div>
      )}
      {cues.map((cue) => (
        <div key={cue.id} className="flex flex-wrap gap-2 items-end rounded-lg border p-2">
          <label className="flex-1 min-w-40 space-y-1">
            <span>{t('sfx.prompt_label')}</span>
            <Input
              value={cue.prompt}
              maxLength={maxPrompt}
              disabled={blocked}
              onChange={(event) => updateCue(cue.id, { prompt: event.target.value })}
            />
          </label>
          <label className="w-28 space-y-1">
            <span>{t('stories.cueTime')}</span>
            <Input
              type="number"
              min={0}
              max={MAX_SOUNDTRACK_SECONDS}
              step={0.1}
              disabled={blocked}
              value={cue.seconds}
              onChange={(event) => updateCue(cue.id, { seconds: Number(event.target.value) })}
            />
          </label>
          <Button
            size="sm"
            variant="ghost"
            disabled={blocked}
            onClick={() => setCues((current) => current.filter(({ id }) => id !== cue.id))}
          >
            {t('common.remove', { term: t('sfx.title') })}
          </Button>
        </div>
      ))}
      {error && <PipelineFailure fallback={error} onDismiss={() => setError('')} />}
      <div className="flex flex-wrap gap-2">
        <Button
          disabled={
            blocked ||
            cannotGenerate ||
            tooLong ||
            (!music && !cues.length) ||
            cues.some(
              (cue) =>
                !cue.prompt.trim() ||
                cue.prompt.length > maxPrompt ||
                !Number.isFinite(cue.seconds) ||
                cue.seconds < 0 ||
                cue.seconds >= MAX_SOUNDTRACK_SECONDS,
            )
          }
          onClick={() => void render()}
        >
          {busy ? t('sfx.generating') : t('audiobook.download')}
        </Button>
        {busy && (
          <Button variant="ghost" onClick={() => controller.current?.abort()}>
            {t('common.cancel')}
          </Button>
        )}
      </div>
    </div>
  );
}
