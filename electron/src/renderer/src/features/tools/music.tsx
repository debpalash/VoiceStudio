import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { MusicIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { PipelineFailure } from '@/components/pipeline-failure';
import { SaveAudioButton } from '@/components/save-audio-button';
import { WaveformPlayer } from '@/components/waveform-player';
import { EngineInstall } from '@/features/settings/engine-install';
import { apiJson, apiPath, describeError } from '@/lib/api/client';
import { queryKeys } from '@/lib/query';
import { acquireSynthesis } from '@/lib/synthesis-lock';
import { beginAppActivity } from '@/lib/app-activity';

const engine = 'ace-music-flash';
const example =
  'Instrumental, warm electric piano, upright bass and brushed drums. A relaxed jazz trio at 86 BPM. Start with a four-bar piano motif and end on a soft chord.';
type Status = { installed: boolean; bytes: number; runtime: string; terms: string };
type Take = { id: string; audio_url: string; seed: number; duration_s: number };

export function Music() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const status = useQuery({
    queryKey: ['ace-music-status'],
    queryFn: ({ signal }) => apiJson<Status>('/api/music/status', { signal }),
    refetchInterval: (q) => (q.state.data?.installed ? false : 5000),
  });
  const info = status.data;
  const [prompt, setPrompt] = useState(example);
  const [lyrics, setLyrics] = useState('');
  const [duration, setDuration] = useState(30);
  const [seed, setSeed] = useState('');
  const [score, setScore] = useState(false);
  const [take, setTake] = useState<Take>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const length = Array.from(prompt + lyrics).length;

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!info?.installed || request.current || !prompt.trim() || length > 4096) return;
    const release = acquireSynthesis();
    if (!release) return setError(t('tts_errors.generation_in_progress'));
    const finish = beginAppActivity('synthesis');
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError('');
    try {
      const result = await apiJson<Take>('/api/music/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt, lyrics, duration, score, seed: seed ? Number(seed) : null }),
        signal: controller.signal,
      });
      setTake(result);
      void client.invalidateQueries({ queryKey: queryKeys.history });
    } catch (err) {
      if (!controller.signal.aborted) setError(describeError(err));
    } finally {
      finish();
      release();
      request.current = null;
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto w-full max-w-3xl space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">
            <a
              className="underline underline-offset-4"
              href="https://acemusic.ai"
              target="_blank"
              rel="noopener noreferrer"
            >
              ACE Music
            </a>{' '}
            v1 Flash
          </h2>
          {info && (
            <p className="mt-1 text-sm text-muted-foreground">
              {info.runtime} · 48 kHz · WAV · {(info.bytes / 1e9).toFixed(1)} GB
            </p>
          )}
        </div>
        {info && !busy && (
          <EngineInstall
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
      {info && (
        <details className="text-sm">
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
      <form onSubmit={submit} className="space-y-5">
        <fieldset disabled={busy} className="min-w-0 space-y-4 text-sm">
          <label className="block space-y-2">
            <span className="flex justify-between gap-2">
              {t('music.prompt')}
              <span className={length > 4096 ? 'text-destructive' : 'text-muted-foreground'}>
                {length} / 4096
              </span>
            </span>
            <textarea
              required
              dir="auto"
              className="min-h-24 w-full resize-y rounded-lg border border-input bg-transparent p-3 leading-6"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
            />
          </label>
          <label className="block space-y-2">
            <span>{t('music.lyrics')}</span>
            <textarea
              dir="auto"
              className="min-h-32 w-full resize-y rounded-lg border border-input bg-transparent p-3 leading-6"
              value={lyrics}
              onChange={(e) => setLyrics(e.target.value)}
            />
          </label>
          <div className="flex flex-wrap items-end gap-5">
            <label className="flex-1 space-y-2">
              <span>{t('sfx.duration', { seconds: duration })}</span>
              <input
                className="block w-full accent-primary"
                type="range"
                min={1}
                max={600}
                value={duration}
                onChange={(e) => setDuration(Number(e.target.value))}
              />
            </label>
            <label className="w-40 space-y-2">
              <span>{t('clone.seed_label')}</span>
              <Input
                type="number"
                min={0}
                max={4294967295}
                placeholder={t('audiobook.seed_ph')}
                value={seed}
                onChange={(e) => setSeed(e.target.value)}
              />
            </label>
          </div>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={score} onChange={(e) => setScore(e.target.checked)} />
            {t('music.score')} (ABC)
          </label>
        </fieldset>
        {error && <PipelineFailure fallback={error} onDismiss={() => setError('')} />}
        <div className="flex gap-2">
          <Button
            type="submit"
            disabled={!info?.installed || busy || !prompt.trim() || length > 4096}
          >
            <MusicIcon />
            {busy ? t('sfx.generating') : t('sfx.generate')}
          </Button>
          {busy && (
            <Button type="button" variant="ghost" onClick={() => request.current?.abort()}>
              {t('common.cancel')}
            </Button>
          )}
        </div>
      </form>
      {take && (
        <section className="space-y-3 border-t pt-4">
          <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
            <span>
              {t('sfx.duration', { seconds: take.duration_s })} · {t('clone.seed_label')}{' '}
              {take.seed}
            </span>
            <SaveAudioButton
              url={apiPath(take.audio_url)}
              suggestedName={`voicestudio-music-${take.id}.wav`}
            />
          </div>
          <WaveformPlayer src={apiPath(take.audio_url)} source="music-result" height={56} />
        </section>
      )}
    </div>
  );
}
