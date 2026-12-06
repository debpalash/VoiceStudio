import { resetPlaybackClock } from '@/lib/audio/playback-clock';
import type { useDubPageModel } from './use-dub-page-model';

/**
 * A saved project replaced the open one: drop everything that belonged to the
 * previous project (downloads, drafts, previews, positions) and give focus back
 * to the project switcher.
 */
export function resetForOpenedProject(model: ReturnType<typeof useDubPageModel>) {
  model.sampleDownloadAbort.current?.abort();
  model.cancelVerification();
  model.clearCueSelection();
  model.clearAuditions();
  model.setPasteTranslationOpen(false);
  model.setGlossaryOpen(false);
  model.setGlossaryCount(0);
  model.setGenerationReview(null);
  model.previewHandoff.current = null;
  model.pendingCueRange.current = null;
  model.previewPosition.current = null;
  resetPlaybackClock(model.playbackSource);
  model.setLocalSource(null);
  model.setPreviewChoice(undefined);
  model.setAudioOnlyPreview(false);
  model.setPaneChoice(undefined);
  requestAnimationFrame(() => model.switchProjectToggle.current?.focus());
}
