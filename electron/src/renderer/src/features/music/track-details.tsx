import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from '@tanstack/react-router';
import { useQueryClient } from '@tanstack/react-query';
import { DownloadIcon, MusicIcon, Trash2Icon, XIcon, PencilIcon } from 'lucide-react';
import { MissingLyrics } from './missing-lyrics';
import { Button, buttonVariants } from '@/components/ui/button';
import { useDeleteHistoryItem } from '@/hooks/use-history';
import { apiJson, describeError } from '@/lib/api/client';
import { queryKeys } from '@/lib/query';
import { saveLocalFile } from '@/lib/local-export';
import { musicSession } from './music-session';
import {
  CreditFields,
  musicFields,
  singerFields,
  trackTitle,
  type Track,
  type Direction,
} from './music-profile';

function loadDraft(track: Track, existing?: Direction) {
  if (musicSession.request) return;
  const recipe = track.music;
  if (existing) {
    const singer = Object.fromEntries(
      Object.entries(recipe?.direction ?? {}).filter(([key]) => Object.hasOwn(singerFields, key)),
    );
    const music = Object.fromEntries(
      Object.entries(existing).filter(([key]) => Object.hasOwn(musicFields, key)),
    );
    musicSession.patch({ direction: { ...music, ...singer } });
    return;
  }
  musicSession.patch({
    prompt: track.text || '',
    custom: '',
    lyrics: recipe?.lyrics ?? '',
    score: recipe?.score ?? false,
    seed: track.seed?.toString() ?? '',
    duration:
      recipe?.duration ?? Math.min(600, Math.max(1, Math.round(track.duration_seconds || 30))),
    credits: recipe?.credits ?? {},
    direction: recipe?.direction ?? {},
    parent: recipe?.parent || track.id,
    operation: 'new',
    sourceTrack: null,
    take: undefined,
    takePrompt: '',
    error: '',
  });
}

export function TrackDetails({
  lyricDrafts,
  panel,
  track,
  close,
  select,
  tracks,
}: {
  lyricDrafts: React.RefObject<Map<string, string>>;
  panel: 'lyrics' | 'details';
  track: Track;
  close: () => void;
  select: (id: string) => void;
  tracks: Track[];
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const remove = useDeleteHistoryItem();
  const draft = musicSession.useSession();
  const busy = !!draft.request;
  function reuse(singerOnly = false) {
    if (musicSession.request) return;
    const { request: _request, error: _error, previous: _old, ...previous } = draft;
    loadDraft(track, singerOnly ? draft.direction : undefined);
    musicSession.patch({ previous });
  }
  function derive(operation: 'extend' | 'remix') {
    reuse();
    const seconds = track.duration_seconds ?? 0;
    musicSession.patch({
      operation,
      sourceTrack: { id: track.id, title: trackTitle(track), duration: seconds },
      duration:
        operation === 'extend'
          ? Math.min(30, Math.floor(600 - seconds))
          : Math.min(600, Math.max(1, Math.round(seconds || 30))),
      seed: '',
      score: operation === 'remix',
    });
  }
  const [credits, setCredits] = useState(track.music?.credits ?? {});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [confirm, setConfirm] = useState(false);
  const [edit, setEdit] = useState(false);
  const title = trackTitle(track);
  const recipe = track.music;
  const direction = recipe?.direction ?? {};
  const family = track.music?.parent || track.id;
  const versions = tracks.filter(
    (v) =>
      v.id !== track.id &&
      (v.id === family || v.music?.parent === family || v.music?.parent === track.id),
  );
  const hasSinger = Object.keys(singerFields).some((key) => Reflect.get(direction, key));
  async function save() {
    setSaving(true);
    setError('');
    try {
      await apiJson('/api/music/tracks/' + encodeURIComponent(track.id) + '/credits', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(credits),
      });
      await client.invalidateQueries({ queryKey: queryKeys.history });
      setEdit(false);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSaving(false);
    }
  }
  async function download(lyrics: boolean) {
    const data = lyrics
      ? recipe?.lyrics
      : JSON.stringify(
          {
            id: track.id,
            prompt: track.text,
            seed: track.seed,
            duration_seconds: track.duration_seconds,
            model: 'ACE Music v1 Flash',
            ...recipe,
          },
          null,
          2,
        );
    if (!data) return;
    try {
      await saveLocalFile(
        new Blob([data], { type: lyrics ? 'text/plain' : 'application/json' }),
        'voicestudio-music-' + track.id + (lyrics ? '.txt' : '.json'),
      );
    } catch (err) {
      setError(describeError(err));
    }
  }
  function notes(fields: Record<string, string>) {
    return Object.entries(fields).map(([key, label]) => {
      const value = direction[key as keyof Direction];
      return value ? (
        <div key={key} className="space-y-1">
          <dt className="text-xs text-muted-foreground">{label === 'BPM' ? label : t(label)}</dt>
          <dd dir="auto">{value}</dd>
        </div>
      ) : null;
    });
  }
  return (
    <aside
      aria-label={t(panel === 'lyrics' ? 'music.words' : 'clone.details')}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.stopPropagation();
          close();
        }
      }}
      className="flex min-h-0 min-w-0 w-full flex-col border-s border-border/70 ps-4 text-sm wrap-anywhere @min-[44rem]:w-[min(40%,25rem)] @max-[44rem]:border-0 @max-[44rem]:ps-0"
    >
      <div className="flex items-center gap-2 py-2">
        <h2 className="me-auto font-semibold text-base">
          {t(panel === 'lyrics' ? 'music.words' : 'clone.details')}
        </h2>
        {panel === 'details' && (
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={t('audiobook.details')}
            title={t('audiobook.details')}
            disabled={saving}
            aria-expanded={edit}
            onClick={() => setEdit(!edit)}
          >
            <PencilIcon />
          </Button>
        )}
        {panel === 'lyrics' && recipe?.lyrics && (
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={t('transcriptions.export')}
            title={t('transcriptions.export')}
            onClick={() => void download(true)}
          >
            <DownloadIcon />
          </Button>
        )}
        <Button variant="ghost" size="icon-sm" aria-label={t('common.close')} onClick={close}>
          <XIcon />
        </Button>
      </div>
      <div
        key={panel}
        className="studio-scrollbar min-h-0 flex-1 space-y-4 overflow-y-auto pe-2 py-2"
      >
        {panel === 'details' && edit ? (
          <>
            <fieldset disabled={saving} className="min-w-0">
              <CreditFields credits={credits} change={setCredits} />
            </fieldset>
            <Button disabled={saving} onClick={() => void save()}>
              {t('common.save')}
            </Button>
          </>
        ) : panel === 'lyrics' ? (
          recipe?.lyrics ? (
            <>
              <div className="space-y-3">
                {recipe?.lyrics?.split(/(?=^\[[^\]\n]+\]\s*$)/m).map((section, i) => {
                  const [heading, ...lines] = section.trim().split('\n');
                  const text = (
                    <p dir="auto" className="whitespace-pre-wrap leading-7">
                      {lines.join('\n')}
                    </p>
                  );
                  return heading.startsWith('[') && lines.length ? (
                    <details key={i} open>
                      <summary className="cursor-pointer text-xs font-medium text-primary">
                        {heading}
                      </summary>
                      {text}
                    </details>
                  ) : (
                    <p key={i} className="whitespace-pre-wrap leading-7" dir="auto">
                      {section}
                    </p>
                  );
                })}
              </div>
            </>
          ) : (
            <MissingLyrics track={track} drafts={lyricDrafts} />
          )
        ) : (
          <>
            <div className="text-xs text-muted-foreground">
              ACE Music v1 Flash{' '}
              {track.seed != null && (
                <>
                  {' '}
                  · {t('clone.seed_label')} {track.seed}
                </>
              )}{' '}
              {recipe?.score && ' · ABC'}
            </div>
            {track.music?.credits?.title && <h3 className="font-semibold">{title}</h3>}
            <p className="whitespace-pre-wrap leading-6" dir="auto">
              {track.text}
            </p>
            <dl className="grid grid-cols-2 gap-3">{notes(musicFields)}</dl>
            {hasSinger && (
              <div className="space-y-3 border-t pt-4">
                <h3 className="font-medium">
                  {t('music.singer')} · {t('music.direction')}
                </h3>
                <dl className="grid grid-cols-2 gap-3">{notes(singerFields)}</dl>
                {!busy && (
                  <Link
                    className={buttonVariants({ variant: 'secondary', size: 'xs' })}
                    to="/music/create"
                    onClick={() => reuse(true)}
                  >
                    {t('gallery.use_voice')}
                  </Link>
                )}
              </div>
            )}
            {versions.length > 0 && (
              <details>
                <summary className="cursor-pointer">
                  {t('projects.history')} · {versions.length}
                </summary>
                {versions.map((v) => (
                  <button
                    className="block py-1 text-start hover:underline"
                    key={v.id}
                    onClick={() => {
                      select(v.id);
                      close();
                    }}
                  >
                    {trackTitle(v)} · {v.seed}
                  </button>
                ))}
              </details>
            )}
            <details className="border-t pt-3 text-xs text-muted-foreground">
              <summary className="cursor-pointer">{t('segmentEditing.more')}</summary>
              <div className="flex items-center flex-wrap gap-2">
                <Button variant="ghost" onClick={() => void download(false)}>
                  <DownloadIcon />
                  JSON
                </Button>
                <Button
                  variant="ghost"
                  className="text-destructive"
                  onClick={() => setConfirm(true)}
                >
                  <Trash2Icon />
                  {t('common.delete')}
                </Button>
              </div>
              {confirm && (
                <div className="space-y-2 rounded-xl border p-3">
                  <p>{t('workflows.delete_confirm', { name: title })}</p>
                  <Button
                    variant="destructive"
                    disabled={remove.isPending}
                    onClick={() => remove.mutate(track.id, { onSuccess: close })}
                  >
                    {t('common.delete')}
                  </Button>
                  <Button variant="ghost" onClick={() => setConfirm(false)}>
                    {t('common.cancel')}
                  </Button>
                </div>
              )}
            </details>
          </>
        )}
        {error && <p role="alert">{error}</p>}
      </div>
      {!busy && panel === 'details' && !edit && (
        <div className="flex flex-wrap gap-2 my-2">
          <Link
            className={buttonVariants({ variant: 'secondary' })}
            to="/music/create"
            onClick={() => reuse()}
          >
            <MusicIcon />
            {t('music.make')}
          </Link>
          {(track.duration_seconds ?? 600) <= 599 && (
            <Link
              className={buttonVariants({ variant: 'outline' })}
              to="/music/create"
              onClick={() => derive('extend')}
            >
              {t('music.extend')}
            </Link>
          )}
          {track.music?.abc_score && (
            <Link
              className={buttonVariants({ variant: 'outline' })}
              to="/music/create"
              onClick={() => derive('remix')}
            >
              {t('music.remix')}
            </Link>
          )}
        </div>
      )}
    </aside>
  );
}
