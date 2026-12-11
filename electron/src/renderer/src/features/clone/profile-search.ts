import type { Profile } from '@/lib/api/types';

/** Whether a saved voice matches the library search: name, the user's own
 *  description (#4701), Style and transcript, case-insensitively. */
export function profileMatchesQuery(profile: Profile, query: string): boolean {
  const normalized = query.trim().toLocaleLowerCase();
  if (!normalized) return true;
  return [profile.name, profile.description, profile.instruct, profile.ref_text]
    .filter(Boolean)
    .join(' ')
    .toLocaleLowerCase()
    .includes(normalized);
}
