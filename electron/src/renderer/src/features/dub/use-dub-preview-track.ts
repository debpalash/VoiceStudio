import type { Dispatch, SetStateAction } from 'react';
import type { DubGuideStep } from './dub-project-guide';
import type { DubSession } from './dub-session';
import { translationTargetLabel } from '@/lib/translation-targets';
import { useQuery } from '@tanstack/react-query';
import { apiJson } from '@/lib/api/client';
import { readPublishedCuePlayback, cuePlaybackBounds } from './dub-cue-playback';
import { useMemo, useCallback } from 'react';

export interface DubPreviewTrackInput {
  narrationPending: boolean;
  session: NoInfer<DubSession>;
  paneChoice: { jobId: string | null; collapsed: boolean } | undefined;
  guide: {
    completed: boolean[];
    textReady: boolean;
    voiceReady: boolean;
    scriptReady: boolean;
    audioReady: boolean;
    allComplete: boolean;
    next: number;
    nextStep: DubGuideStep;
    running: boolean;
  };
  compact: boolean;
  setPaneChoice: Dispatch<SetStateAction<{ jobId: string | null; collapsed: boolean } | undefined>>;
  code: string | undefined;
  previewChoice: { job: string | null; track: string } | undefined;
  playbackSource: string;
  setPreviewChoice: Dispatch<SetStateAction<{ job: string | null; track: string } | undefined>>;
}

/** The active preview track and its published playback. */
export function useDubPreviewTrack({
  narrationPending,
  session,
  paneChoice,
  guide,
  compact,
  setPaneChoice,
  code,
  previewChoice,
  playbackSource,
  setPreviewChoice,
}: DubPreviewTrackInput) {
  const previewTracks = narrationPending ? [] : session.tracks;
  const sidebarCollapsed =
    paneChoice?.jobId === session.jobId
      ? paneChoice.collapsed
      : guide.audioReady || (compact && session.segments.length > 0 && !session.subtitleOnly);
  const setSidebarCollapsed = (collapsed: boolean) =>
    setPaneChoice({ jobId: session.jobId, collapsed });
  const defaultTrack =
    code && previewTracks.includes(code)
      ? code
      : session.subtitleOnly
        ? previewTracks[0]
        : 'original';
  const preferred = previewChoice?.job === session.jobId ? previewChoice.track : undefined;
  const preview =
    preferred &&
    (previewTracks.includes(preferred) || (!session.subtitleOnly && preferred === 'original'))
      ? preferred
      : defaultTrack || 'original';
  const previewLanguage = translationTargetLabel(preview);
  const publishedPlaybackKey = [
    'dub-published-playback',
    playbackSource,
    session.publishedRevisionByLang,
  ] as const;
  const publishedPlayback = useQuery({
    queryKey: publishedPlaybackKey,
    enabled: Boolean(
      session.jobId &&
      (session.tracks.length ||
        (!session.subtitleOnly && ['editing', 'done'].includes(session.phase))),
    ),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: 1,
    queryFn: async ({ signal }) => {
      const id = encodeURIComponent(session.jobId || '');
      const result = await apiJson<{ tracks: unknown; source_voices?: unknown }>(
        `/dub/tracks/${id}?playback=true`,
        {
          signal,
          cache: 'no-store',
        },
      );
      return {
        mixes: readPublishedCuePlayback(result.tracks),
        sourceVoices: Array.isArray(result.source_voices)
          ? result.source_voices.filter((name): name is string => typeof name === 'string')
          : [],
      };
    },
  });
  const publishedMixes = publishedPlayback.data?.mixes;
  const publicationLookupUnavailable =
    publishedPlayback.isError || Boolean(session.tracks.length && publishedPlayback.isPending);
  const canSeekTrack = (track: string) =>
    !publicationLookupUnavailable &&
    (Boolean(publishedMixes?.[track]) ||
      !Object.keys(session.cuePlaybackByLang?.[track] ?? {}).length);
  const canSeekPreview = preview === 'original' || canSeekTrack(preview);
  const playbackCuesByLang = useMemo(
    () =>
      Object.fromEntries(
        Object.entries(publishedMixes ?? {}).map(([track, mix]) => [track, mix.cues]),
      ),
    [publishedMixes],
  );
  const cueRangeForTrack = useCallback(
    (track: string, cue: (typeof session.segments)[number] | undefined) => {
      if (!cue) return undefined;
      const published = publishedMixes?.[track];
      if (published)
        return Object.hasOwn(published.cues, cue.id) ? published.cues[cue.id] : undefined;
      return cuePlaybackBounds(playbackCuesByLang, track, cue);
    },
    [publishedMixes, playbackCuesByLang],
  );
  const editsDifferentTrack = preview !== 'original' && preview !== code;
  const canEditPreviewCue =
    !editsDifferentTrack || Boolean(previewLanguage && !session.narration?.enabled);
  const setPreview = (track: string) => setPreviewChoice({ job: session.jobId, track });
  const hasMonitor = Boolean(
    session.jobId &&
    !['idle', 'preparing', 'importing'].includes(session.phase) &&
    (!session.subtitleOnly || previewTracks.length),
  );
  return {
    previewTracks,
    sidebarCollapsed,
    setSidebarCollapsed,
    preview,
    previewLanguage,
    publishedPlaybackKey,
    publishedPlayback,
    publishedMixes,
    publicationLookupUnavailable,
    canSeekTrack,
    canSeekPreview,
    playbackCuesByLang,
    cueRangeForTrack,
    editsDifferentTrack,
    canEditPreviewCue,
    setPreview,
    hasMonitor,
  };
}
