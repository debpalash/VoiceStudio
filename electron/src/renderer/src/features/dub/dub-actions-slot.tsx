import { DubActionFooter } from './dub-action-footer';
import type { DubPageModel } from './use-dub-page-model';

export function DubActionsSlot({ model }: { model: DubPageModel }) {
  const {
    session,
    code,
    translationAgent,
    setTranslationAgent,
    translationAgentsLoading,
    llmSkills,
    ttsBlocker,
    llmAgentReady,
    availableTranslationAgents,
    selectedTranslationAgent,
    busy,
    incrementalPlan,
    guide,
    batchTargets,
    batchTranslationsReady,
    translationReady,
    batchTranslationBlock,
    stage,
    progressPercent,
    translateTargets,
    generateTargets,
    lastEngineQuality,
  } = model;
  return (
    ((busy || session.segments.length > 0) && (
      <DubActionFooter
        session={session}
        busy={busy}
        code={code}
        stage={stage}
        progressPercent={progressPercent}
        incrementalPlan={incrementalPlan}
        translationReady={translationReady}
        selectedTranslationAgent={selectedTranslationAgent}
        availableTranslationAgents={availableTranslationAgents}
        translationAgent={translationAgent}
        setTranslationAgent={setTranslationAgent}
        translationAgentsLoading={translationAgentsLoading}
        llmSkillsPending={llmSkills.isPending}
        llmAgentReady={llmAgentReady}
        translateTargets={translateTargets}
        generateTargets={generateTargets}
        batchTargetCount={batchTargets.length}
        ttsBlocker={ttsBlocker}
        batchTranslationBlock={batchTranslationBlock}
        batchTranslationsReady={batchTranslationsReady}
        textReady={guide.textReady}
        engineQuality={lastEngineQuality.current}
      />
    )) ||
    null
  );
}
