import { CAST_COLORS } from '@shared/utils/storyCast';

type Member = { id: string; name?: string };

/** The narrator carries most of a story, so it stays neutral and the colours mark the characters. */
export const isNarrator = (member: Member) =>
  member.id === 'narrator' || member.name?.trim().toLowerCase() === 'narrator';

/**
 * The colour that identifies a cast member in the script gutter and the cast
 * list, or undefined for the narrator and unknown ids (drawn neutral). It
 * follows the member's position among the characters, so saved stories need no
 * stored colour and every view of the same story agrees.
 */
export function castColor(cast: readonly Member[], id: string | undefined) {
  const characters = cast.filter((member) => !isNarrator(member));
  const index = id ? characters.findIndex((member) => member.id === id) : -1;
  return index < 0 ? undefined : CAST_COLORS[index % CAST_COLORS.length];
}
