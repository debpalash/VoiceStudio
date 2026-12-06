import { DubNarrationPanel } from './dub-narration-panel';
import type { DubPageModel } from './use-dub-page-model';

/** The merge-into-sentences switch, placed in the setup pane's language section. */
export function DubScriptSlot({ model }: { model: DubPageModel }) {
  const { session, playbackSource, code, busy, setSidebarCollapsed, openCueOptions } = model;
  return (
    <DubNarrationPanel
      key={playbackSource}
      onLocate={openCueOptions}
      onUseCaptions={() => setSidebarCollapsed(false)}
      session={session}
      code={code}
      disabled={busy || Boolean(session.recovery)}
    />
  );
}
