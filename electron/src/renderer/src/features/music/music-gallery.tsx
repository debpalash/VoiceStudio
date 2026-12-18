import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Disc3Icon, StarIcon } from 'lucide-react';
import { useHistory, useToggleStarred } from '@/hooks/use-history';
import { apiPath, describeError } from '@/lib/api/client';
import { WaveformPlayer } from '@/components/waveform-player';
import { SaveAudioButton } from '@/components/save-audio-button';
import { formatClock } from '@/components/media-clock';
import { formatRelative } from '@/features/clone/format';
import { Link } from '@tanstack/react-router';
import { Button, buttonVariants } from '@/components/ui/button';
import { PipelineFailure } from '@/components/pipeline-failure';

export function MusicGallery() {
  const { t, i18n } = useTranslation();
  const history = useHistory('music');
  const star = useToggleStarred();
  const [selected, setSelected] = useState('');
  const tracks = history.data?.filter((item) => item.mode === 'music' && item.audio_path) ?? [];
  const track = tracks.find((item) => item.id === selected) ?? tracks[0];
  if (history.isError)
    return (
      <PipelineFailure
        fallback={describeError(history.error)}
        action={<Button onClick={() => void history.refetch()}>{t('common.retry')}</Button>}
      />
    );
  if (!track)
    return (
      <div className="flex flex-col items-center gap-4 py-24 text-muted-foreground">
        <Disc3Icon className="size-14" />
        {history.isPending ? (
          t('preferences.loading')
        ) : (
          <>
            <p>{t('common.empty')}</p>
            <Link to="/music/create" className={buttonVariants()}>
              {t('music.make')}
            </Link>
          </>
        )}
      </div>
    );
  const url = apiPath('/audio/' + encodeURIComponent(track.audio_path));
  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <section className="space-y-4 rounded-2xl border bg-card p-5">
        <div className="flex flex-wrap items-center gap-3">
          <Disc3Icon className="size-10 text-primary" />
          <div className="me-auto">
            <h2 className="font-semibold">ACE Music v1 Flash</h2>
            <span className="text-xs text-muted-foreground">
              {formatRelative(track.created_at, i18n.language)}{' '}
              {track.seed != null && (
                <>
                  {' '}
                  · {t('clone.seed_label')} {track.seed}
                </>
              )}
            </span>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            disabled={star.isPending}
            aria-label={t(track.starred ? 'clone.history_unstar' : 'clone.history_star')}
            aria-pressed={!!track.starred}
            onClick={() => star.mutate({ id: track.id, starred: !track.starred })}
          >
            <StarIcon fill={track.starred ? 'currentColor' : 'none'} />
          </Button>
          <SaveAudioButton url={url} suggestedName={'voicestudio-music-' + track.id + '.wav'} />
        </div>
        <p dir="auto" className="max-h-36 overflow-auto text-sm leading-6 wrap-anywhere">
          {track.text}
        </p>
        <WaveformPlayer
          key={track.id}
          src={url}
          source="music-gallery"
          height={80}
          continueAs={{ title: track.text?.trim() || track.audio_path || track.id, kind: 'music' }}
        />
      </section>
      <div className="space-y-1">
        {tracks.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => setSelected(item.id)}
            aria-pressed={track.id === item.id}
            className="flex w-full items-center gap-3 rounded-xl p-3 text-start text-sm hover:bg-muted aria-pressed:bg-primary/10"
          >
            <Disc3Icon className="size-6 shrink-0 text-primary" />
            <span className="min-w-0 flex-1">
              <span dir="auto" className="block truncate">
                {item.text}
              </span>
              <span className="text-xs text-muted-foreground">
                {formatRelative(item.created_at, i18n.language)}
              </span>
            </span>
            {!!item.starred && <StarIcon className="size-4" fill="currentColor" />}
            <span className="font-mono text-xs">{formatClock(item.duration_seconds ?? 0)}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
