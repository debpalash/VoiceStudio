type CastMember = { id: string; profileId?: string | null; color?: string };
type Track = { character?: string; profileId?: string | null; speed?: number | null };

export const CAST_COLORS: readonly string[];
export function nextCastColor(cast?: readonly { color?: string }[]): string;
export function effectiveProfile(
  track: Track | null | undefined,
  cast?: readonly CastMember[],
): string | null;
export function effectiveSpeed(
  track: Track | null | undefined,
  globalSpeed?: number | null,
): number | null;
export function castMember<T extends { id: string }>(
  cast: readonly T[] | null | undefined,
  id: string,
): T | null;
