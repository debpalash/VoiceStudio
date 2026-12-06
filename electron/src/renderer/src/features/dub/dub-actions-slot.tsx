import { DubActionFooter } from './dub-action-footer';
import { DubTranslateButton } from './dub-translate-button';
import type { DubPageModel } from './use-dub-page-model';

/** The footer: progress while a job runs, then generation for several languages and partial redos. */
export function DubActionsSlot({ model }: { model: DubPageModel }) {
  const {
    session,
    code,
    ttsBlocker,
    busy,
    incrementalPlan,
    guide,
    batchTargets,
    batchTranslationsReady,
    batchTranslationBlock,
    stage,
    progressPercent,
    generateTargets,
  } = model;
  const hasActions =
    busy ||
    (session.segments.length > 0 &&
      (batchTargets.length > 1 || (session.phase === 'done' && Boolean(incrementalPlan))));
  return hasActions ? (
    <DubActionFooter
      session={session}
      busy={busy}
      code={code}
      stage={stage}
      progressPercent={progressPercent}
      incrementalPlan={incrementalPlan}
      generateTargets={generateTargets}
      batchTargetCount={batchTargets.length}
      ttsBlocker={ttsBlocker}
      batchTranslationBlock={batchTranslationBlock}
      batchTranslationsReady={batchTranslationsReady}
      textReady={guide.textReady}
    />
  ) : null;
}

/** The translator picker and Translate, at the end of the transcript's toolbar. */
export function DubTranslateSlot({ model }: { model: DubPageModel }) {
  const {
    session,
    code,
    translationAgent,
    setTranslationAgent,
    translationAgentsLoading,
    llmSkills,
    llmAgentReady,
    availableTranslationAgents,
    selectedTranslationAgent,
    busy,
    translationReady,
    translateTargets,
    lastEngineQuality,
  } = model;
  if (!session.segments.length || session.narration?.enabled) return null;
  return (
    <DubTranslateButton
      size="sm"
      side="top"
      align="end"
      session={session}
      busy={busy}
      code={code}
      translationReady={translationReady}
      selectedTranslationAgent={selectedTranslationAgent}
      availableTranslationAgents={availableTranslationAgents}
      translationAgent={translationAgent}
      setTranslationAgent={setTranslationAgent}
      translationAgentsLoading={translationAgentsLoading}
      llmSkillsPending={llmSkills.isPending}
      llmAgentReady={llmAgentReady}
      translateTargets={translateTargets}
      engineQuality={lastEngineQuality.current}
    />
  );
}
