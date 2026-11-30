import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { claimPlayback } from '@/lib/audio/playback';
import {
  completePlaybackSeek,
  getPlaybackSeek,
  publishPlaybackClock,
  resetPlaybackClock,
  usePlaybackSeek,
} from '@/lib/audio/playback-clock';

/** Attach local media directly: a preview must load even after its pane was hidden. */
export function DubMediaPreview({
  src,
  kind,
  allowCueSeeks = true,
  poster,
  playerRef,
  onMetadata,
  onCanPlay,
  onLoadError,
  onPlaybackPosition,
  track,
  sourceKey = 'dub-preview',
}: {
  sourceKey?: string;
  track?: string;
  src: string;
  kind: 'audio' | 'video';
  allowCueSeeks?: boolean;
  poster?: string;
  playerRef?: RefObject<HTMLMediaElement | null>;
  onMetadata?: () => void;
  onCanPlay?: () => void;
  onLoadError?: () => void;
  onPlaybackPosition?: (media: HTMLMediaElement, appliedSeek?: { id: number; play?: boolean; end?: number }) => void;
}) {
  const { t } = useTranslation();
  const local = useRef<HTMLMediaElement>(null);
  const player = playerRef || local;
  const [failed, setFailed] = useState(false);
  const release = useRef<(() => void) | null>(null);
  const mediaLoad = useRef(0);
  const rangeEnd = useRef<number | undefined>(undefined);
  useLayoutEffect(() => {
    mediaLoad.current += 1;
    rangeEnd.current = undefined;
    return () => {
      mediaLoad.current += 1;
      release.current?.();
      release.current = null;
    };
  }, [src, kind]);
  const seek = usePlaybackSeek(sourceKey);
  const reportPlaybackPosition = () => {
    const media = player.current;
    if (media && media.readyState > 0) onPlaybackPosition?.(media);
  };
  const applySeek = () => {
    const element = player.current,
      request = getPlaybackSeek(sourceKey);
    if (!request) return;
    if ((request.cue && !allowCueSeeks) || (request.track && request.track !== track) ||
        (request.mediaSource && request.mediaSource !== src)) {
      completePlaybackSeek(sourceKey, request.id, false);
      return;
    }
    if (!element || element.readyState === 0) return;
    const duration = Number.isFinite(element.duration) ? element.duration : Infinity;
    const start = Math.min(request.time, duration);
    const end = request.end === undefined ? undefined : Math.min(request.end, duration);
    if (end !== undefined && end <= start) {
      completePlaybackSeek(sourceKey, request.id, false);
      return;
    }
    element.currentTime = start;
    completePlaybackSeek(sourceKey, request.id, true);
    rangeEnd.current = end;
    publishPlaybackClock(sourceKey, start, element.duration);
    if (request.play) {
      const load = mediaLoad.current;
      void element.play().catch((error: unknown) => {
        if (load === mediaLoad.current && !(error instanceof DOMException && error.name === 'AbortError'))
          setFailed(true);
      });
    }
    onPlaybackPosition?.(element, request);
  };
  useEffect(() => {
    applySeek();
  }, [seek, track, src, allowCueSeeks]);
  useEffect(() => {
    setFailed(false);
  }, [src, kind]);
  useEffect(() => {
    const media = player.current;
    if (media && media.readyState > 0)
      publishPlaybackClock(sourceKey, media.currentTime, media.duration);
    return () => resetPlaybackClock(sourceKey);
  }, [player, sourceKey]);
  const props = {
    src,
    controls: true,
    preload: 'metadata' as const,
    ref: (element: HTMLMediaElement | null) => {
      player.current = element;
    },
    onLoadedMetadata: () => {
      applySeek();
      onMetadata?.();
      applySeek();
      const media = player.current;
      if (media) {
        publishPlaybackClock(sourceKey, media.currentTime, media.duration);
        onPlaybackPosition?.(media);
      }
    },
    onCanPlay: () => {
      setFailed(false);
      applySeek();
      onCanPlay?.();
    },
    onError: () => {
      setFailed(true);
      onLoadError?.();
    },
    onPlay: () => {
      reportPlaybackPosition();
      release.current?.();
      release.current = claimPlayback(() => {
        player.current?.pause();
      }, sourceKey);
    },
    onPause: () => {
      reportPlaybackPosition();
      release.current?.();
      release.current = null;
    },
    onEnded: () => {
      reportPlaybackPosition();
      release.current?.();
      release.current = null;
    },
    onTimeUpdate: () => {
      const element = player.current;
      if (!element || element.readyState === 0) return;
      if (rangeEnd.current !== undefined && element.currentTime >= rangeEnd.current) {
        rangeEnd.current = undefined;
        element.pause();
      }
      onPlaybackPosition?.(element);
      publishPlaybackClock(sourceKey, element.currentTime, element.duration);
    },
  };
  return (
    <div className="space-y-2">
      {kind === 'video' ? (
        <video
          {...props}
          poster={poster}
          className="aspect-video w-full rounded-xl bg-black"
          playsInline
        />
      ) : (
        <audio {...props} className="w-full" />
      )}
      {failed && (
        <div role="alert" className="space-y-2 text-xs text-destructive">
          <p>{t('player.unavailable')}</p>
          <Button
            size="xs"
            variant="outline"
            onClick={() => {
              setFailed(false);
              mediaLoad.current += 1;
              rangeEnd.current = undefined;
              player.current?.load();
            }}
          >
            {t('common.retry')}
          </Button>
        </div>
      )}
    </div>
  );
}
