import { isPresetOnly } from '@/hooks/use-tts-readiness';
import { engineFamilyState, useEngines } from '@/hooks/use-engines';
import { DubProjectGuide } from './dub-project-guide';
import { DubGenerationReview } from './dub-generation-review';
import type { DubPageModel } from './use-dub-page-model';

export function DubWorkflowSlot({ model }: { model: DubPageModel }) {
  const {
    session,
    target,
    code,
    readinessMessage,
    busy,
    incrementalPlan,
    guide,
    batchTargets,
    openCueOptions,
    executeGeneration,
    selectGuideStep,
    generateTargets,
    landing,
  } = model;
  const { data, activeTts } = useEngines();
  const tts = engineFamilyState(data, 'tts');
  const requiresVoice =
    (tts?.active === 'qwen3-tts' && !isPresetOnly(activeTts)) ||
    (tts?.active === 'mlx-audio' && /qwen3-tts.*base/i.test(tts.active_model ?? ''));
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
          onSkipToAudio={requiresVoice ? undefined : () => generateTargets()}
        />
      )}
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
