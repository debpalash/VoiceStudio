import { storyToSpans } from '@shared/utils/storyToSpans';
import { isChapterLine } from '@shared/utils/storyExport';
import { castVoice } from './cast-map';
import type { Draft } from './longform-session';
/** The parts of a story that are spoken: pause and voice tags alone are not. */
function spokenSpans(draft: Draft) {
  return storyToSpans(draft.lines, draft.cast, draft.globalSpeed)
    .flatMap((chapter) => chapter.spans)
    .filter((span) => span.text.trim());
}

export function storyHasSpeech(draft: Draft) {
  return spokenSpans(draft).length > 0;
}

export function storyVoicesReady(draft: Draft, profiles: { id: string }[]) {
  if (
    draft.lines.some((line) => {
      // A `# Title` chapter marker is never spoken, and its row hides the voice chip.
      if (isChapterLine(line.text)) return false;
      const id = line.profileId || draft.cast.find((c) => c.id === line.character)?.profileId;
      return id && !profiles.some((p) => p.id === id);
    })
  )
    return false;
  const spans = spokenSpans(draft);
  return (
    spans.length > 0 &&
    spans.every((span) => {
      const id = resolveStoryVoice(draft, span.voice_id, profiles);
      return profiles.some((profile) => profile.id === id);
    })
  );
}

export function resolveStoryVoice(draft: Draft, voice: string | null, profiles: { id: string }[]) {
  return voice
    ? castVoice(draft.voiceCast, voice) ||
        (profiles.some((profile) => profile.id === voice) ? voice : draft.voice)
    : draft.voice;
}
