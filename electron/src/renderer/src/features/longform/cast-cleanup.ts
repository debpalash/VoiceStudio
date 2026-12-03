import { pronounReference } from '@shared/utils/parseScript';
import { isChapterLine } from '@shared/utils/storyExport';
import { isNarrator } from './cast-color';
import type { Draft } from './longform-session';

/** Cast members named by a pronoun ("She", "I", "Our"): left by auto-casts before they were resolved. */
export function pronounCast(cast: Draft['cast']) {
  return cast.filter((member) => !isNarrator(member) && pronounReference(member.name) !== null);
}

/**
 * Remove pronoun cast members and give their lines to who they refer to, the
 * way auto-cast now attributes them: first person (I, we, our) to the
 * narrator, anyone else (she, he, they) to the most recent named speaker
 * before the line, or the narrator when nobody has been named yet. Lines keep
 * any voice override of their own. Returns null when there is nothing to fix.
 */
export function mergePronounCast(
  draft: Pick<Draft, 'lines' | 'cast'>,
): Pick<Draft, 'lines' | 'cast'> | null {
  const references = new Map(
    pronounCast(draft.cast).map((member) => [member.id, pronounReference(member.name)]),
  );
  if (!references.size) return null;
  const narrator = draft.cast.find(isNarrator)?.id;
  const named = new Set(
    draft.cast.filter((m) => !references.has(m.id) && m.id !== narrator).map((m) => m.id),
  );
  let lastNamed: string | undefined;
  const lines = draft.lines.map((line) => {
    if (!line.character) return line;
    const reference = references.get(line.character);
    if (!reference) {
      // A chapter marker names no speaker, so it never becomes "the last one named".
      if (named.has(line.character) && !isChapterLine(line.text)) lastNamed = line.character;
      return line;
    }
    const character = reference === 'first' ? narrator : (lastNamed ?? narrator);
    return { ...line, character };
  });
  return { lines, cast: draft.cast.filter((member) => !references.has(member.id)) };
}
