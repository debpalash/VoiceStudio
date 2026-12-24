import { AudioLinesIcon, PauseIcon, PlayIcon, XIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { stopActivePlayback, usePlaybackSource } from '@/lib/audio/playback';
import { clipTitle, playbackKindLabelKey } from '@/lib/audio/playback-kind';
import {
  closeDock,
  dockSource,
  isClipPlaying,
  playInDock,
  useNowPlaying,
  type NowPlaying,
} from '@/lib/store/now-playing';
import { LazyBoundary, retryableLazy } from '@/lib/lazy-boundary';
import { cn } from '@/lib/utils';

/**
 * App-wide bottom player. Takes and renders opened from lists play here with
 * the same waveform player as Latest take, so playback keeps going while the
 * user moves between pages.
 */
// The app shell mounts the dock on every page, so the player (Vidstack and
// WaveSurfer) loads with the first clip played, not at startup.
const WaveformPlayer = retryableLazy(
  () =>
    import('@/components/waveform-player').then((m) => ({
      default: m.WaveformPlayer,
    })),
  <div className="min-w-0 flex-1" />,
);

/** What fits the 15rem title column, so the word-boundary cut wins over the CSS one. */
const DOCK_TITLE_CHARS = 32;

export function NowPlayingDock() {
  const { t } = useTranslation();
  const clip = useNowPlaying();
  if (!clip) return null;
  const label = t(playbackKindLabelKey(clip.kind));
  const title = clip.title.trim() || label;
  return (
    <section
      aria-label={t('player.now_playing')}
      data-slot="now-playing-dock"
      className="relative z-10 flex h-14 shrink-0 items-center gap-3 border-t border-border/60 bg-background/95 px-4 backdrop-blur-xl"
    >
      <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary">
        <AudioLinesIcon className="size-4" aria-hidden="true" />
      </span>
      <div className="w-60 min-w-0 shrink" title={title === label ? title : title + ' · ' + label}>
        <p className="truncate text-sm leading-5 font-medium">
          {clipTitle(title, DOCK_TITLE_CHARS)}
        </p>
        {title !== label && (
          <p className="truncate text-xs leading-4 text-muted-foreground">{label}</p>
        )}
      </div>
      {/* The music model's licence asks for this link wherever its music is played. */}
      {clip.kind === 'music' && (
        <a
          className="shrink-0 text-xs text-muted-foreground underline-offset-4 hover:underline"
          href="https://acemusic.ai"
          target="_blank"
          rel="noopener noreferrer"
        >
          ACE Music
        </a>
      )}
      <LazyBoundary
        key={clip.nonce}
        fallback={
          <p role="status" className="min-w-0 flex-1 truncate text-xs text-muted-foreground">
            {t('player.unavailable')}
          </p>
        }
      >
        <WaveformPlayer
          key={clip.nonce}
          src={clip.src}
          source={dockSource(clip.source)}
          durationHint={clip.duration ?? undefined}
          startTime={clip.startAt}
          continueAs={false}
          autoPlay
          compact
          height={32}
          className="min-w-0 flex-1 bg-transparent px-0"
        />
      </LazyBoundary>
      <Button
        variant="ghost"
        size="icon-sm"
        className="text-muted-foreground hover:text-foreground"
        aria-label={t('common.close')}
        title={t('common.close')}
        onClick={() => {
          stopActivePlayback();
          closeDock();
        }}
      >
        <XIcon />
      </Button>
    </section>
  );
}

/** Row play button that sends a clip to the bottom player; pressing it again pauses. */
export function PlayInDockButton({
  className,
  showLabel = false,
  ...clip
}: Omit<NowPlaying, 'nonce'> & { className?: string; showLabel?: boolean }) {
  const { t } = useTranslation();
  const playing = isClipPlaying(usePlaybackSource(), clip.source);
  const label = t(playing ? 'player.pause' : 'player.play');
  return (
    <Button
      variant="ghost"
      size={showLabel ? 'sm' : 'icon-xs'}
      aria-label={label}
      title={label}
      aria-pressed={playing}
      onClick={() => (playing ? stopActivePlayback() : playInDock(clip))}
      className={cn(playing && 'text-primary', className)}
    >
      {playing ? <PauseIcon /> : <PlayIcon />}
      {showLabel && label}
    </Button>
  );
}
