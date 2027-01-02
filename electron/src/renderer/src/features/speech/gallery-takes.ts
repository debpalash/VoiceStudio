import { useMemo } from 'react';
import { useQueries } from '@tanstack/react-query';
import type { Archetype } from '@shared/api/archetypes-types';
import { useHistory } from '@/hooks/use-history';
import { useProfiles } from '@/hooks/use-profiles';
import { apiJson } from '@/lib/api/client';
import type { HistoryItem, Profile } from '@/lib/api/types';

const ARCHETYPE = 'archetype:';
const RECENT_VOICES = 12;

/** What a saved voice's avatar is drawn from: its gallery voice's id where it has one. */
export function savedVoiceLook(profile: Profile): { id: string; gender: string | null } {
  return {
    id: profile.personality?.startsWith(ARCHETYPE)
      ? profile.personality.slice(ARCHETYPE.length)
      : profile.id,
    // A designed voice keeps its traits as a tag list: "female, low pitch, …".
    gender: profile.instruct?.split(',').some((tag) => tag.trim() === 'female') ? 'female' : null,
  };
}

export interface GalleryTake {
  item: HistoryItem;
  voiceId: string;
  voiceName: string;
  gender: string | null;
}

/** Saved takes spoken by a Voice Gallery voice, newest first. */
export function useGalleryTakes(): GalleryTake[] {
  const history = useHistory().data;
  const profiles = useProfiles().data;
  return useMemo(() => {
    const voices = new Map(
      (profiles ?? [])
        .filter((profile) => profile.personality?.startsWith(ARCHETYPE))
        .map((profile) => [profile.id, profile]),
    );
    return (history ?? []).flatMap((item) => {
      const profile = item.mode === 'design' && item.profile_id && voices.get(item.profile_id);
      if (!profile) return [];
      const { id, gender } = savedVoiceLook(profile);
      return [{ item, voiceId: id, voiceName: profile.name, gender }];
    });
  }, [history, profiles]);
}

/** The gallery voices those takes used, latest first. */
export function useRecentVoices(enabled: boolean) {
  const takes = useGalleryTakes();
  const history = useHistory();
  const profiles = useProfiles();
  const ids = [...new Set(takes.map((take) => take.voiceId))].slice(0, RECENT_VOICES);
  const queries = useQueries({
    queries: ids.map((id) => ({
      queryKey: ['archetype', id],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        apiJson<Archetype>('/archetypes/' + encodeURIComponent(id), { signal }),
      enabled,
      staleTime: 300000,
    })),
  });
  // The takes come from these two: if either fails, the list is unknown, not empty.
  const sources = [history, profiles, ...queries];
  return {
    voices: queries.flatMap((query) => (query.data ? [query.data] : [])),
    pending: sources.some((query) => query.isLoading),
    error: sources.find((query) => query.isError && !query.data)?.error,
    retry: () =>
      Promise.all(sources.filter((query) => query.isError).map((query) => query.refetch())),
  };
}
