import { DubNarrationPanel } from './dub-narration-panel';
import { DubProjectGuide } from './dub-project-guide';
import { DubGenerationReview } from './dub-generation-review';
import type { DubPageModel } from './use-dub-page-model';

export function DubWorkflowSlot({ model }: { model: DubPageModel }) {
  const {
    session,
    playbackSource,
    setSidebarView,
    narrationDisclosure,
    target,
    code,
    readinessMessage,
    busy,
    incrementalPlan,
    guide,
    setSidebarCollapsed,
    batchTargets,
    openCueOptions,
    executeGeneration,
    selectGuideStep,
    landing,
  } = model;
  return (
    <>
      {!landing && (
        <DubProjectGuide
          session={session}
          code={code}
          disabled={busy || Boolean(session.recovery)}
          audioBlocked={readinessMessage}
          audioActionBlocked={batchTargets.length > 1 && Boolean(readinessMessage)}
          staleIds={session.phase === 'done' ? incrementalPlan?.stale : undefined}
          onSelect={selectGuideStep}
        />
      )}
      <DubNarrationPanel
        key={playbackSource}
        onLocate={openCueOptions}
        onUseCaptions={() => {
          setSidebarView('controls');
          setSidebarCollapsed(false);
        }}
        session={session}
        code={code}
        disabled={busy || Boolean(session.recovery)}
        disclosure={narrationDisclosure}
      />
      {guide.nextStep === 'audio' &&
        code &&
        !busy &&
        !session.recovery &&
        batchTargets.length <= 1 && (
          <DubGenerationReview
            inline
            open
            session={session}
            targets={[{ lang: target, code }]}
            options={{}}
            readinessMessage={readinessMessage}
            onClose={() => {}}
            onFix={openCueOptions}
            onConfirm={() => void executeGeneration()}
          />
        )}
    </>
  );
}
