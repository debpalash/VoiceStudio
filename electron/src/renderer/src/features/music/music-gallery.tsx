import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Disc3Icon, LoaderCircleIcon, StarIcon } from 'lucide-react';
import { useHistory, useToggleStarred } from '@/hooks/use-history';
import { apiPath, describeError } from '@/lib/api/client';
import { WaveformPlayer } from '@/components/waveform-player';
import { SaveAudioButton } from '@/components/save-audio-button';
import { formatClock } from '@/components/media-clock';
import { formatRelative } from '@/features/clone/format';
import { Link } from '@tanstack/react-router';
import { Button, buttonVariants } from '@/components/ui/button';
import { PipelineFailure } from '@/components/pipeline-failure';

// The same track keeps its sleeve as the history order changes.
function RecordSleeve({ id, large = false }: { id: string; large?: boolean }) {
  const hue = Array.from(id).reduce((sum, char) => (sum * 31 + char.charCodeAt(0)) % 360, 0);
  return (
    <span
      aria-hidden="true"
      className={`grid shrink-0 place-items-center overflow-hidden shadow-sm ${large ? 'size-14 rounded-xl' : 'size-10 rounded-lg'}`}
      style={{ background: `linear-gradient(135deg, hsl(${hue} 62% 76%), hsl(${hue + 48} 48% 36%))` }}
    >
      <span
        className="size-4/5 rounded-full shadow-sm"
        style={{ background: 'radial-gradient(circle, #171523 5%, #ffdc9b 6% 28%, transparent 29%), repeating-radial-gradient(circle, #191722 0 2px, #383540 2px 3px)' }}
      />
    </span>
  );
}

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
      <div className="mx-auto flex max-w-4xl flex-col items-center gap-4 rounded-2xl border border-dashed bg-card/40 py-20 text-center text-muted-foreground">
        {history.isPending ? (
          <span role="status" className="flex items-center gap-2">
            <LoaderCircleIcon aria-hidden className="size-5 motion-safe:animate-spin" />
            {t('preferences.loading')}
          </span>
        ) : (
          <>
            <Disc3Icon aria-hidden className="size-16 rounded-2xl bg-primary/10 p-3 text-primary" />
            <h2 className="text-lg font-semibold text-foreground">{t('common.empty')}</h2>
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
      <section className="studio-panel space-y-4 bg-linear-to-br from-primary/10 to-transparent p-4 sm:p-5">
        <div className="flex flex-wrap items-center gap-3">
          <RecordSleeve id={track.id} large />
          <div className="me-auto min-w-0 wrap-anywhere">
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
        <p dir="auto" className="studio-scrollbar max-h-36 overflow-auto text-sm leading-6 wrap-anywhere">
          {track.text?.trim() || track.audio_path || track.id}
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
            className="flex w-full items-center gap-3 rounded-xl border border-transparent p-3 text-start text-sm transition-colors hover:bg-muted focus-visible:outline-ring aria-pressed:border-primary/25 aria-pressed:bg-primary/10"
          >
            <RecordSleeve id={item.id} />
            <span className="min-w-0 flex-1">
              <span dir="auto" className="block truncate font-medium">
                {item.text?.trim() || item.audio_path || item.id}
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
