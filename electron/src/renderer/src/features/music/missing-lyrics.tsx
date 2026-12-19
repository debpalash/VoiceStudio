import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { AudioLinesIcon } from 'lucide-react';
import { InstallSttButton } from '@/components/install-stt-button';
import { SetUpLink } from '@/components/engine-notice';
import { Button } from '@/components/ui/button';
import { apiFetch, apiJson, describeError } from '@/lib/api/client';
import { queryKeys } from '@/lib/query';
import type { Track } from './music-profile';

function checkReadiness(signal: AbortSignal) {
  return apiJson<{
    ready: boolean;
    missing?: { missing_repo_id?: string; reason?: string } | null;
  }>('/dictation/readiness?purpose=transcribe', { signal });
}

export function MissingLyrics({
  track,
  drafts,
}: {
  track: Track;
  drafts: React.RefObject<Map<string, string>>;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [text, updateText] = useState(() => drafts.current.get(track.id) ?? '');
  const readiness = useQuery({
    queryKey: ['transcription-readiness', 'accurate'],
    queryFn: ({ signal }) => checkReadiness(signal),
    enabled: !text,
    refetchInterval: (query) => (query.state.data?.ready === false ? 15000 : false),
  });
  const missing = readiness.data?.missing;
  function setText(next: string) {
    if (next) drafts.current.set(track.id, next);
    else drafts.current.delete(track.id);
    updateText(next);
  }
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  async function transcribe() {
    const ctl = new AbortController();
    controller.current = ctl;
    const { signal } = ctl;
    setBusy(true);
    setError('');
    try {
      const ready = await checkReadiness(signal);
      if (signal.aborted) return;
      client.setQueryData(['transcription-readiness', 'accurate'], ready);
      if (!ready.ready) return;
      const audio = await apiFetch('/audio/' + encodeURIComponent(track.audio_path), { signal });
      const body = new FormData();
      body.set('audio', await audio.blob(), 'track.wav');
      body.set('mode', 'accurate');
      const result = await apiJson<{ text: string; segments?: { text: string }[] }>('/transcribe', {
        method: 'POST',
        body,
        signal,
      });
      if (signal.aborted) return;
      const words =
        result.segments
          ?.map((s) => s.text.trim())
          .filter(Boolean)
          .join('\n') || result.text?.trim();
      if (words) setText(words);
      else setError(t('capture.no_speech'));
    } catch (err) {
      if (!signal.aborted) setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }
  async function save() {
    setSaving(true);
    setError('');
    try {
      await apiJson('/api/music/tracks/' + encodeURIComponent(track.id) + '/lyrics', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ lyrics: text.trim() }),
      });
      drafts.current.delete(track.id);
      await client.invalidateQueries({ queryKey: queryKeys.history });
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSaving(false);
    }
  }
  const length = Array.from(text.trim()).length;
  return (
    <div className="space-y-3">
      {!text && !busy && readiness.data?.ready === false ? (
        <div className="flex flex-col gap-2">
          {missing?.reason === 'manual_install' ? (
            <SetUpLink family="asr" />
          ) : (
            <InstallSttButton
              key={missing?.missing_repo_id}
              repoId={missing?.missing_repo_id}
              onReady={() => void readiness.refetch()}
            />
          )}
        </div>
      ) : (
        !text && (
          <Button
            variant="secondary"
            disabled={busy}
            className="w-full"
            onClick={() => void transcribe()}
          >
            <AudioLinesIcon />
            {t(busy ? 'capture.transcribing_label' : 'nav.transcribe')}
          </Button>
        )
      )}
      {busy ? (
        <Button variant="ghost" onClick={() => controller.current?.abort()}>
          {t('common.cancel')}
        </Button>
      ) : (
        <>
          <textarea
            aria-label={t('music.words')}
            placeholder={t('music.lyrics')}
            dir="auto"
            value={text}
            disabled={saving}
            onChange={(e) => setText(e.target.value)}
            className="block min-h-48 w-full rounded-lg border bg-muted/30 p-3 leading-6 focus-visible:outline-primary"
          />
          {text && (
            <div className="flex items-center justify-between">
              <span className={length > 4096 ? 'text-destructive' : 'text-muted-foreground'}>
                {length} / 4096
              </span>
              <Button disabled={saving || !length || length > 4096} onClick={() => void save()}>
                {t('common.save')}
              </Button>
            </div>
          )}
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
