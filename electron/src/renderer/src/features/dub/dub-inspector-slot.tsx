import { DubCueInspector } from './dub-cue-inspector';
import type { DubPageModel } from './use-dub-page-model';

export function DubInspectorSlot({ model }: { model: DubPageModel }) {
  const {
    session,
    code,
    previewingSegmentId,
    compact,
    setExpandedSegmentId,
    profiles,
    ttsBlocker,
    busy,
    segmentVirtualizer,
    publishedPlayback,
    speakers,
    readySpeechIds,
    previewDubSegment,
    inspectorIndex,
    inspectedCue,
  } = model;
  return (
    (inspectedCue && (
      <DubCueInspector
        session={session}
        index={inspectorIndex}
        compact={compact}
        speakers={speakers}
        sourceVoices={publishedPlayback.data?.sourceVoices}
        profiles={profiles.data || []}
        disabled={busy || Boolean(session.recovery)}
        onAudition={
          !busy &&
          !session.recovery &&
          inspectedCue.text.trim() &&
          (readySpeechIds.has(inspectedCue.id) || (code && ttsBlocker === null))
            ? () => void previewDubSegment(inspectedCue)
            : undefined
        }
        previewLoading={Boolean(previewingSegmentId)}
        onClose={() => {
          setExpandedSegmentId(null);
          if (compact) {
            // A distant row can leave the virtual window while the modal holds focus.
            requestAnimationFrame(() => {
              segmentVirtualizer.scrollToIndex(inspectorIndex, {
                align: 'center',
                behavior: 'instant',
              });
              requestAnimationFrame(() =>
                document
                  .getElementById(`dub-cue-trigger-${inspectorIndex}`)
                  ?.focus({ preventScroll: true }),
              );
            });
          }
        }}
      />
    )) ||
    null
  );
}
