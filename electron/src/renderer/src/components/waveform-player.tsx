import { PauseIcon, PlayIcon } from 'lucide-react';
import { memo, useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isAudioProvider, type MediaPlayerProps } from '@vidstack/react';
import WaveSurfer from 'wavesurfer.js';
import { Button } from '@/components/ui/button';
import { useTheme } from '@/hooks/use-theme';
import {
  publishPlaybackClock,
  resetPlaybackClock,
  usePlaybackSeek,
} from '@/lib/audio/playback-clock';
import { holdObjectUrl } from '@/lib/audio/object-url';
import type { PlaybackKind } from '@/lib/audio/playback-kind';
import { playInDock } from '@/lib/store/now-playing';
import { cn } from '@/lib/utils';
import { formatClock } from './media-clock';
import {
  StudioMediaPlayer,
  audioSource,
  audioLoaders,
  MediaProvider,
  useMediaState,
  type MediaPlayerInstance,
} from './media-player';

/**
 * The page an address shows: its path and, for hash routes, the hash path,
 * without query strings (a page updating its own filters is still that page).
 */
export function routeOf(href: string) {
  const url = new URL(href, 'http://local');
  return url.pathname + url.hash.split('?')[0];
}

export interface WaveformPlayerProps {
  src: string;
  source?: string;
  loop?: boolean;
  autoPlay?: boolean;
  height?: number;
  showWaveform?: boolean;
  compact?: boolean;
  /** Known clip length in seconds, shown until the audio's own metadata loads. */
  durationHint?: number;
  /** Seconds to start from once the audio can play. */
  startTime?: number;
  /**
   * What the bottom player calls this clip if the page closes while it plays:
   * playback then continues there instead of stopping. False for the bottom
   * player itself.
   */
  continueAs?: { title: string; kind?: PlaybackKind } | false;
  onEnded?: () => void;
  onCanPlay?: MediaPlayerProps['onCanPlay'];
  playerRef?: React.RefObject<MediaPlayerInstance | null>;
  className?: string;
}
export function waveColors(el: HTMLElement): { waveColor: string; progressColor: string } {
  const probe = document.createElement('span');
  probe.hidden = true;
  el.appendChild(probe);
  probe.style.color = 'var(--muted-foreground, #a3a3a3)';
  const muted = getComputedStyle(probe).color;
  probe.style.color = 'var(--primary, #4b6ee8)';
  const primary = getComputedStyle(probe).color;
  probe.remove();
  return { waveColor: muted, progressColor: primary };
}

/**
 * The URL WaveSurfer must be given for a media element Vidstack already loaded.
 * WaveSurfer compares it to `media.currentSrc`, which is always absolute; a
 * relative `/api/audio/...` path never matches, so WaveSurfer swaps the element
 * onto its own blob URL behind Vidstack and the play button and clock go stale.
 */
export function waveformUrl(src: string, base = document.baseURI): string {
  try {
    return new URL(src, base).href;
  } catch {
    return src;
  }
}

/**
 * Longest clip that still gets a decoded waveform. WaveSurfer fetches the file a
 * second time and decodes it to PCM, so a long recording would cost hundreds of MB;
 * past this length the plain seek bar is used instead.
 */
export const WAVEFORM_MAX_SECONDS = 600;

/**
 * Whether a waveform may be decoded for a clip of this length. An unknown length
 * (no hint and metadata not loaded yet) waits: the limit cannot be checked, and
 * until then the seek bar is shown.
 */
export function waveformAllowed(duration: number): boolean {
  return Number.isFinite(duration) && duration > 0 && duration <= WAVEFORM_MAX_SECONDS;
}

/**
 * True once the element has been on screen. Sticky, so a waveform that was built is
 * not torn down and refetched on scroll. Without IntersectionObserver it is always true.
 */
export function useSeenOnScreen(el: Element | null): boolean {
  const [seen, setSeen] = useState(() => typeof IntersectionObserver === 'undefined');
  useEffect(() => {
    if (seen || !el) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        setSeen(true);
        observer.disconnect();
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [el, seen]);
  return seen;
}

/** The media's duration once known; until then the caller's hint (e.g. the take's stored length). */
export function displayDuration(duration: number, hint?: number): number {
  if (Number.isFinite(duration) && duration > 0) return duration;
  return hint != null && Number.isFinite(hint) && hint > 0 ? hint : 0;
}

/** Keep controls aligned with the concrete audio element even if provider state is stale. */
export function subscribeMediaPaused(
  media: HTMLMediaElement,
  onPaused: (paused: boolean) => void,
): () => void {
  const sync = () => onPaused(media.paused);
  const events = ['play', 'playing', 'pause', 'ended', 'emptied'] as const;
  sync();
  for (const event of events) media.addEventListener(event, sync);
  return () => {
    for (const event of events) media.removeEventListener(event, sync);
  };
}

export const WaveformPlayer = memo(function WaveformPlayer({
  src,
  source = 'output',
  loop = false,
  autoPlay = false,
  showWaveform = true,
  height = 44,
  compact = false,
  durationHint,
  startTime,
  continueAs,
  onEnded,
  onCanPlay,
  playerRef: externalPlayerRef,
  className,
}: WaveformPlayerProps) {
  const localPlayerRef = useRef<MediaPlayerInstance>(null);
  const player = externalPlayerRef ?? localPlayerRef;
  const [media, setMedia] = useState<HTMLMediaElement | null>(null);
  return (
    <StudioMediaPlayer
      playerRef={player}
      sourceKey={source}
      src={audioSource(src)}
      viewType="audio"
      loop={loop}
      autoPlay={autoPlay}
      load="eager"
      onEnded={onEnded}
      onCanPlay={onCanPlay}
      className={cn(
        'flex min-w-0 items-center rounded-lg bg-muted/40',
        compact ? 'gap-2 px-2 py-1' : 'gap-3 px-3 py-2',
        className,
      )}
      onProviderChange={(provider) => setMedia(isAudioProvider(provider) ? provider.media : null)}
    >
      <MediaProvider loaders={audioLoaders} className="hidden" />
      <WaveformControls
        showWaveform={showWaveform}
        src={src}
        height={height}
        compact={compact}
        durationHint={durationHint}
        startTime={startTime}
        continueAs={continueAs}
        media={media}
        player={player}
        source={source}
      />
    </StudioMediaPlayer>
  );
});
function WaveformControls({
  showWaveform,
  src,
  height,
  compact,
  durationHint,
  startTime,
  continueAs,
  media,
  player,
  source,
}: {
  showWaveform: boolean;
  src: string;
  height: number;
  compact: boolean;
  durationHint?: number;
  startTime?: number;
  continueAs?: WaveformPlayerProps['continueAs'];
  media: HTMLMediaElement | null;
  player: React.RefObject<MediaPlayerInstance | null>;
  source: string;
}) {
  const { t } = useTranslation();
  const { theme, paletteId } = useTheme();
  const container = useRef<HTMLDivElement | null>(null);
  // State copy of the node so effects rerun when an error unmounts or remounts it.
  const [containerNode, setContainerNode] = useState<HTMLDivElement | null>(null);
  const setContainer = useCallback((node: HTMLDivElement | null) => {
    container.current = node;
    setContainerNode(node);
  }, []);
  const waveform = useRef<WaveSurfer | null>(null);
  const rangeEnd = useRef<number | null>(null);
  const [waveReady, setWaveReady] = useState(false);
  const providerPaused = useMediaState('paused');
  const [mediaPaused, setMediaPaused] = useState(true);
  const paused = media ? mediaPaused : providerPaused;
  const canPlay = useMediaState('canPlay');
  const mediaDuration = useMediaState('duration');
  const duration = displayDuration(mediaDuration, durationHint);
  const time = useMediaState('currentTime');
  const error = useMediaState('error');
  const seek = usePlaybackSeek(source);
  const seen = useSeenOnScreen(containerNode);
  const wantWaveform = showWaveform && seen && waveformAllowed(duration);
  useEffect(() => {
    if (!media) return;
    return subscribeMediaPaused(media, setMediaPaused);
  }, [media]);
  useEffect(() => {
    resetPlaybackClock(source);
    return () => resetPlaybackClock(source);
  }, [source, src]);
  // Playback outlives the page: if this player is playing when a navigation
  // unmounts it, the bottom player picks the clip up where it was. The page's
  // route is taken once, when the player mounts: during a navigation the
  // outgoing page can stay mounted (and keep publishing playback updates)
  // after the address has changed, so it must not follow the address. Other
  // unmounts on the same page (a closed preview, a deleted take) still stop.
  const [home] = useState(() => routeOf(window.location.href));
  const latest = useRef({ paused, time, duration: mediaDuration });
  useEffect(() => {
    latest.current = { paused, time, duration: mediaDuration };
  });
  const title = continueAs === false ? null : (continueAs?.title ?? t('player.generated_audio'));
  const kind = (continueAs && continueAs.kind) || 'audio';
  useEffect(() => {
    if (title === null) return;
    return () => {
      const state = latest.current;
      if (state.paused || routeOf(window.location.href) === home) return;
      playInDock({
        src,
        source,
        title,
        kind,
        duration: Number.isFinite(state.duration) && state.duration > 0 ? state.duration : null,
        startAt: state.time,
      });
    };
  }, [src, source, title, kind, home]);
  // A playing blob URL stays valid even if its owner revokes it, so the
  // hand-off above (and the audio itself) never loses its data mid-play.
  useEffect(() => {
    if (paused) return;
    return holdObjectUrl(src);
  }, [paused, src]);
  const started = useRef(false);
  useEffect(() => {
    if (started.current || !canPlay || !startTime || !player.current) return;
    started.current = true;
    player.current.currentTime = startTime;
  }, [canPlay, player, startTime]);
  useEffect(() => publishPlaybackClock(source, time, mediaDuration), [mediaDuration, source, time]);
  useEffect(() => {
    if (!seek || !player.current) return;
    player.current.currentTime = seek.time;
    rangeEnd.current = seek.end ?? null;
    if (seek.play) void player.current.play().catch(() => {});
  }, [player, seek]);
  useEffect(() => {
    if (rangeEnd.current == null || time < rangeEnd.current) return;
    rangeEnd.current = null;
    void player.current?.pause().catch(() => {});
  }, [player, time]);
  useEffect(() => {
    setWaveReady(false);
    if (!wantWaveform || !container.current || !media) return;
    const ws = WaveSurfer.create({
      container: container.current,
      media,
      url: waveformUrl(src),
      height,
      ...waveColors(container.current),
      cursorWidth: 1,
      barWidth: 2,
      barGap: 1,
      barRadius: 2,
      normalize: true,
      interact: false,
    });
    waveform.current = ws;
    ws.on('ready', () => setWaveReady(true));
    ws.on('error', () => setWaveReady(false));
    return () => {
      ws.unAll();
      ws.destroy();
      waveform.current = null;
    };
  }, [media, src, height, wantWaveform, containerNode]);
  useEffect(() => {
    if (container.current) waveform.current?.setOptions(waveColors(container.current));
  }, [theme, paletteId]);
  return (
    <>
      <Button
        type="button"
        size={compact ? 'icon-xs' : 'icon-sm'}
        className="rounded-full"
        disabled={Boolean(error) || !canPlay}
        aria-label={t(paused ? 'player.play' : 'player.pause')}
        aria-pressed={!paused}
        onClick={() => {
          rangeEnd.current = null;
          if (paused) void player.current?.play().catch(() => {});
          else void player.current?.pause();
        }}
      >
        {paused ? <PlayIcon /> : <PauseIcon />}
      </Button>
      {error ? (
        <p role="status" className="flex-1 text-xs text-muted-foreground">
          {t('player.unavailable')}
        </p>
      ) : (
        <div className="relative min-w-0 flex-1" style={{ height }}>
          <div ref={setContainer} className="pointer-events-none" />
          <input
            type="range"
            min={0}
            max={duration > 0 ? duration : 1}
            step="0.01"
            value={Number.isFinite(time) ? time : 0}
            disabled={!mediaDuration}
            aria-label={t('player.seek')}
            className={cn(
              'absolute inset-0 h-full w-full cursor-pointer accent-primary focus-visible:outline-2 focus-visible:outline-primary',
              waveReady && 'opacity-0 focus-visible:opacity-100',
            )}
            onInput={(event) => {
              rangeEnd.current = null;
              if (player.current) player.current.currentTime = Number(event.currentTarget.value);
            }}
          />
        </div>
      )}
      <span className="shrink-0 text-right font-mono text-xs whitespace-nowrap text-muted-foreground tabular-nums">
        {formatClock(time)} / {formatClock(duration)}
      </span>
    </>
  );
}
