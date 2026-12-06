import type { RefObject } from 'react';
import type { Profile } from '@/lib/api/types';
import { CastingBoard } from './casting-board';
import { assignDubSpeakerProfile, mergeDubSpeakers, type DubSession } from './dub-session';

/**
 * Who speaks in which voice. In the stacked editor it is the setup's Cast
 * pane; on a wide window it is a panel of its own, so the picture and the
 * voices can be watched and changed together.
 */
export function DubCast({
  session,
  profiles,
  locked,
  guideRef,
}: {
  session: Pick<DubSession, 'segments' | 'jobId'>;
  profiles: Profile[];
  locked: boolean;
  /** Where the guide's Voice step scrolls to. */
  guideRef: RefObject<HTMLDivElement | null>;
}) {
  return (
    <div ref={guideRef} data-slot="dub-cast-panel">
      <CastingBoard
        segments={session.segments}
        profiles={profiles}
        disabled={locked}
        onAssign={assignDubSpeakerProfile}
        jobId={session.jobId}
        onMerge={mergeDubSpeakers}
      />
    </div>
  );
}
