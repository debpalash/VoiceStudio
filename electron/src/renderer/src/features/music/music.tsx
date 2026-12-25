import { CreativeProfile, directionText, singerFields } from './music-profile';
import { musicSession, type Take } from './music-session';
export { musicSession } from './music-session';
import { useId, useRef, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { MusicPresets, presets } from './music-presets';
import { AudioLinesIcon, Disc3Icon, MusicIcon, Clock3Icon, LoaderCircleIcon } from 'lucide-react';
import { SynthesisDock } from '@/components/synthesis-dock';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { PipelineFailure } from '@/components/pipeline-failure';
import { SaveAudioButton } from '@/components/save-audio-button';
import { MusicExport, MusicPlayer } from './music-export';
import { EngineInstall } from '@/features/settings/engine-install';
import { apiJson, apiPath, describeError } from '@/lib/api/client';
import { queryKeys } from '@/lib/query';
import { acquireSynthesis } from '@/lib/synthesis-lock';
import { beginAppActivity } from '@/lib/app-activity';

const engine = 'ace-music-flash';
type Status = { installed: boolean; bytes: number; runtime: string; terms: string };
export function Music() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const status = useQuery({
    queryKey: ['ace-music-status'],
    queryFn: ({ signal }) => apiJson<Status>('/api/music/status', { signal }),
    refetchInterval: (q) => (q.state.data?.installed ? false : 5000),
  });
  const info = status.data;
  const {
    prompt,
    custom,
    previous,
    credits,
    direction,
    parent,
    operation,
    sourceTrack,
    lyrics,
    duration,
    seed,
    score,
    take,
    takePrompt,
    error,
    request,
  } = musicSession.useSession();
  const busy = !!request;
  const patch = musicSession.patch;
  const formId = useId();
  const editor = useRef<HTMLTextAreaElement>(null);

  function choose(text: string) {
    if (!presets.some((p) => p.prompt === prompt)) patch({ custom: prompt });
    patch({ prompt: prompt === text && custom ? custom : text });
  }

  function insertSection(tag: string) {
    const input = editor.current;
    if (!input) return;
    const start = input.selectionStart;
    const line = start && lyrics[start - 1] !== '\n' ? '\n' : '';
    input.setRangeText(line + tag + '\n', start, input.selectionEnd, 'end');
    patch({ lyrics: input.value });
    input.focus();
  }
  const maxDuration =
    operation === 'extend' ? Math.max(1, Math.floor(600 - (sourceTrack?.duration ?? 0))) : 600;
  const submittedLyrics = lyrics.trim();
  const hasVocals =
    submittedLyrics || Object.keys(singerFields).some((key) => Reflect.get(direction, key)?.trim());
  const description =
    hasVocals && prompt === presets[0].prompt ? prompt.replace(/^Instrumental, /, '') : prompt;
  const length = Math.max(
    Array.from(lyrics).length,
    Array.from(
      [description.trim(), directionText(direction)].filter(Boolean).join('\n') + submittedLyrics,
    ).length,
  );

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!info?.installed || musicSession.request || !prompt.trim() || length > 4096) return;
    const release = acquireSynthesis();
    if (!release) return patch({ error: t('tts_errors.generation_in_progress') });
    const finish = beginAppActivity('synthesis');
    const controller = new AbortController();
    musicSession.start(controller);
    try {
      const result = await apiJson<Take>('/api/music/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          prompt: description.trim(),
          credits,
          direction,
          parent,
          operation,
          source_track: sourceTrack?.id ?? null,
          lyrics: submittedLyrics ? lyrics : '',
          duration,
          score,
          seed: seed ? Number(seed) : null,
        }),
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      patch({ take: result, takePrompt: credits.title?.trim() || description.trim() });
      void client.invalidateQueries({ queryKey: queryKeys.history });
    } catch (err) {
      if (!controller.signal.aborted) patch({ error: describeError(err) });
    } finally {
      finish();
      release();
      musicSession.finish(controller);
    }
  }

  return (
    <div className="@container flex min-h-0 w-full flex-1 flex-col">
      <div
        data-slot="music-editor"
        className="studio-scrollbar -mx-2 mb-2 min-h-0 flex-1 space-y-4 overflow-y-auto px-2 py-4 sm:py-6"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <Disc3Icon className="size-12 shrink-0 rounded-2xl bg-primary/10 p-2 text-primary" />
            <div>
              <h2 className="text-xl font-semibold tracking-tight">
                <a
                  className="hover:underline underline-offset-4"
                  href="https://acemusic.ai"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  ACE Music
                </a>{' '}
                <span className="font-normal text-muted-foreground">v1 Flash</span>
              </h2>
              {info && (
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {info.runtime} · 48 kHz · WAV · {(info.bytes / 1e9).toFixed(1)} GB
                </p>
              )}
            </div>
          </div>
          {info && !busy && (
            <EngineInstall
              inline
              id={engine}
              name="ACE Music v1 Flash"
              repairOnly={info.installed}
              onRemoved={() => void status.refetch()}
            />
          )}
        </div>
        {status.isError && (
          <PipelineFailure
            fallback={describeError(status.error)}
            action={
              <Button type="button" onClick={() => void status.refetch()}>
                {t('common.retry')}
              </Button>
            }
          />
        )}

        <fieldset disabled={busy} className="min-w-0 space-y-4 text-sm">
          {sourceTrack && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3">
              <span>
                {t(operation === 'extend' ? 'music.extend' : 'music.remix')} ·{' '}
                <bdi>{sourceTrack.title}</bdi>
              </span>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => patch({ operation: 'new', sourceTrack: null })}
              >
                {t('common.cancel')}
              </Button>
            </div>
          )}
          <div className="space-y-2.5">
            <div className="flex justify-between items-center">
              <h3 className="font-medium">{t('batch.presets')}</h3>
              {previous && (
                <Button
                  variant="ghost"
                  size="xs"
                  onClick={() => patch({ ...previous, previous: undefined })}
                >
                  {t('segmentEditing.undo')}
                </Button>
              )}
            </div>
            <MusicPresets prompt={prompt} choose={choose} />
          </div>
          <div className="grid overflow-hidden rounded-2xl border bg-card shadow-sm @min-[48rem]:grid-cols-2">
            <label className="min-w-0 space-y-2 p-4 transition-colors focus-within:bg-primary/5">
              <span className="flex min-h-6 flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
                <span className="flex items-center gap-2 text-sm font-medium">
                  <AudioLinesIcon className="size-4 text-primary" />
                  {t('music.prompt')}
                </span>
                <span className={length > 4096 ? 'text-destructive' : 'text-muted-foreground'}>
                  {length} / 4096
                </span>
              </span>
              <textarea
                form={formId}
                required
                dir="auto"
                className="block min-h-18 w-full resize-y @min-[48rem]:min-h-40 rounded bg-transparent leading-6 focus-visible:outline-primary"
                value={description}
                onChange={(e) => patch({ prompt: e.target.value })}
              />
            </label>
            <div className="min-w-0 space-y-2 border-t p-4 @min-[48rem]:border-t-0 @min-[48rem]:border-s transition-colors focus-within:bg-primary/5">
              <div className="flex flex-wrap items-center gap-1.5">
                <label htmlFor="ace-lyrics" className="me-auto flex items-center gap-2 font-medium">
                  <MusicIcon className="size-4 text-primary" />
                  {t('music.lyrics')}
                </label>
                <div className="flex flex-wrap gap-1">
                  {['[Verse]', '[Chorus]', '[Bridge]', '[Outro]'].map((tag) => (
                    <button
                      key={tag}
                      type="button"
                      onClick={() => insertSection(tag)}
                      className="rounded-md bg-muted px-2 py-1 text-xs text-muted-foreground hover:bg-primary/15 hover:text-foreground"
                    >
                      {tag}
                    </button>
                  ))}
                </div>
              </div>
              <textarea
                form={formId}
                id="ace-lyrics"
                ref={editor}
                dir="auto"
                className="block min-h-20 w-full resize-y @min-[48rem]:min-h-40 rounded bg-transparent leading-6 focus-visible:outline-primary"
                value={lyrics}
                onChange={(e) => patch({ lyrics: e.target.value })}
              />
            </div>
          </div>
          <CreativeProfile
            credits={credits}
            direction={direction}
            setCredits={(credits) => patch({ credits })}
            setDirection={(direction) => patch({ direction })}
          />
        </fieldset>
        {info && (
          <details className="text-xs text-muted-foreground">
            <summary className="w-fit cursor-pointer">{t('about.model_terms')}</summary>
            <div
              className="mt-2 max-h-60 overflow-auto whitespace-pre-wrap rounded-lg border p-3"
              lang="en"
              dir="ltr"
            >
              {info.terms}
            </div>
          </details>
        )}
      </div>
      <SynthesisDock
        className="w-full max-w-none p-0"
        output={
          (error || take) && (
            <div className="studio-scrollbar max-h-[22dvh] overflow-y-auto">
              {error && <PipelineFailure fallback={error} onDismiss={() => patch({ error: '' })} />}

              {take && (
                <section className="space-y-3 border-b p-4">
                  <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
                    <span>
                      {t('sfx.duration', { seconds: take.duration_s })} · {t('clone.seed_label')}{' '}
                      {take.seed}
                    </span>
                    {take.wav_only ? (
                      <SaveAudioButton
                        url={apiPath(take.audio_url)}
                        suggestedName={'voicestudio-music-' + take.id + '.wav'}
                        label={t('clone.download_wav')}
                      />
                    ) : (
                      <MusicExport id={take.id} />
                    )}
                  </div>
                  <MusicPlayer
                    key={take.id}
                    src={take.audio_url}
                    source="music-result"
                    height={56}
                    continueAs={{ title: takePrompt, kind: 'music' }}
                  />
                </section>
              )}
            </div>
          )
        }
      >
        <form id={formId} onSubmit={submit}>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-3 px-4 py-3 text-sm">
            <fieldset disabled={busy} className="min-w-0 flex-1 basis-80">
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-1">
                  <label
                    htmlFor="ace-duration"
                    className="me-auto flex items-center gap-2 font-medium tabular-nums"
                  >
                    <Clock3Icon className="size-4 text-primary" />
                    {t(operation === 'extend' ? 'music.added_duration' : 'sfx.duration', {
                      seconds: duration,
                    })}
                  </label>
                  <div className="flex flex-wrap gap-1">
                    {[15, 30, 60, 120]
                      .filter((n) => n <= maxDuration)
                      .map((n) => (
                        <button
                          type="button"
                          key={n}
                          aria-pressed={duration === n}
                          className="rounded-md px-2 py-1 font-mono text-xs text-muted-foreground hover:bg-muted aria-pressed:bg-primary/15 aria-pressed:text-foreground"
                          onClick={() => patch({ duration: n })}
                        >
                          {Math.floor(n / 60)}:{String(n % 60).padStart(2, '0')}
                        </button>
                      ))}
                  </div>
                </div>
                <input
                  id="ace-duration"
                  className="block h-6 w-full cursor-pointer accent-primary"
                  type="range"
                  min={1}
                  max={maxDuration}
                  value={duration}
                  onChange={(e) => patch({ duration: Number(e.target.value) })}
                />
              </div>
            </fieldset>
            <details className="contents [&::details-content]:order-first [&::details-content]:min-w-0 [&::details-content]:basis-full [&:not([open])::details-content]:hidden">
              <summary className="w-fit cursor-pointer py-2 text-sm font-medium text-muted-foreground hover:text-foreground">
                {t('dub.advanced')}
              </summary>
              <fieldset
                disabled={busy}
                className="flex min-w-0 flex-wrap items-center gap-5 border-b pb-3 max-h-[18dvh] overflow-y-auto"
              >
                <label className="w-36 space-y-2">
                  <span>{t('clone.seed_label')}</span>
                  <Input
                    type="number"
                    min={0}
                    max={4294967295}
                    placeholder={t('audiobook.seed_ph')}
                    value={seed}
                    onChange={(e) => patch({ seed: e.target.value })}
                  />
                </label>
                <label className="flex items-center gap-2">
                  <input
                    className="size-4 accent-primary"
                    type="checkbox"
                    checked={score || operation === 'remix'}
                    disabled={operation === 'remix'}
                    onChange={(e) => patch({ score: e.target.checked })}
                  />
                  {t('music.score')} (ABC)
                </label>
              </fieldset>
            </details>
            <div className="ms-auto flex max-w-full flex-wrap items-center justify-end gap-2 @max-[40rem]:flex-1 @max-[40rem]:basis-36">
              <Button
                className="min-h-11 h-auto max-w-full rounded-xl px-6 py-2 whitespace-normal @min-[40rem]:min-w-44 @max-[40rem]:flex-1"
                type="submit"
                disabled={!info?.installed || busy || !prompt.trim() || length > 4096}
              >
                {busy ? <LoaderCircleIcon className="animate-spin" /> : <MusicIcon />}
                {busy ? t('sfx.generating') : t('sfx.generate')}
              </Button>
              {busy && (
                <Button type="button" variant="ghost" onClick={() => musicSession.request?.abort()}>
                  {t('common.cancel')}
                </Button>
              )}
            </div>
          </div>
        </form>
      </SynthesisDock>
    </div>
  );
}
