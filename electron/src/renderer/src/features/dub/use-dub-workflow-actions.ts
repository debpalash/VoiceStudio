import { useLanguageName } from '@/lib/use-language-name';
import { argosInstall } from '@/lib/install-activity';
import type { Dispatch, SetStateAction, RefObject } from 'react';
import type { TFunction } from 'i18next';
import type { QueryClient } from '@tanstack/react-query';
import type { ArgosPackRequest } from './argos-packs';
import type { DubGenerationOptions } from './dub-generation-request';
import type { DubSegment, DubSession } from './dub-session';
import type { MultiLanguageTarget } from '@shared/utils/multiLang';
import type { RepairAgentInfo } from '../../../../preload/index.d';
import type { TranslationEngine } from '@/features/settings/translation-settings';
import {
  translateDubWithAgent,
  translateDubBatchWithAgent,
  setDubQuality,
  translateDub,
  translateDubBatch,
  generateDub,
  generateDubBatch,
} from './dub-session';
import { toast } from 'sonner';
import { argosPackInstall } from './argos-packs';
import { type DubGuideStep } from './dub-project-guide';
import { useLayoutEffect } from 'react';

import { guidePane, openDubInspector } from './dub-inspector';
import { setDubExportOpen } from './dub-export-popover';

export interface DubWorkflowActionsInput {
  session: DubSession;
  selectedTranslationAgent: RepairAgentInfo | undefined;
  code: string | undefined;
  batchTargets: MultiLanguageTarget[];
  target: string;
  t: TFunction<'translation', undefined>;
  provider: TranslationEngine | undefined;
  translationReady: boolean;
  llmAgentReady: boolean;
  missingArgosPacks: { source_lang: string; target_lang: string; installed: boolean }[];
  argosPackRequest: ArgosPackRequest;
  queryClient: QueryClient;
  ttsBlocker: 'engine' | 'loading' | null;
  batchTranslationBlock: string | undefined;
  busy: boolean;
  setGenerationReview: Dispatch<
    SetStateAction<{
      options: DubGenerationOptions;
      segments?: DubSegment[];
      effectiveTts?: string;
    } | null>
  >;
  effectiveTts: string;
  setSidebarCollapsed: (collapsed: boolean) => void;
  setGuideDestination: Dispatch<SetStateAction<DubGuideStep | null>>;
  guideDestination: DubGuideStep | null;
  guide: {
    completed: boolean[];
    textReady: boolean;
    voiceReady: boolean;
    scriptReady: boolean;
    audioReady: boolean;
    allComplete: boolean;
    next: number;
    nextStep: DubGuideStep;
    running: boolean;
  };
  voiceGuide: RefObject<HTMLDivElement | null>;
  sourceGuide: RefObject<HTMLDivElement | null>;
  languageGuide: RefObject<HTMLDivElement | null>;
  exportGuide: RefObject<HTMLDivElement | null>;
  /** With a preview monitor, export opens from its Export button; without one, from a sidebar pane. */
  hasMonitor: boolean;
  mainScroll: RefObject<HTMLDivElement | null>;
  sidebarCollapsed: boolean;
}

/** Translate, generate, export and guide-step handlers. */
export function useDubWorkflowActions({
  session,
  selectedTranslationAgent,
  code,
  batchTargets,
  target,
  t,
  provider,
  translationReady,
  llmAgentReady,
  missingArgosPacks,
  argosPackRequest,
  queryClient,
  ttsBlocker,
  batchTranslationBlock,
  busy,
  setGenerationReview,
  effectiveTts,
  setSidebarCollapsed,
  setGuideDestination,
  guideDestination,
  guide,
  voiceGuide,
  sourceGuide,
  languageGuide,
  exportGuide,
  hasMonitor,
  mainScroll,
  sidebarCollapsed,
}: DubWorkflowActionsInput) {
  const languageName = useLanguageName();
  const translateTargets = async (forceAgent = false) => {
    const agentMode = forceAgent || session.quality === 'agent';
    if (agentMode && selectedTranslationAgent && code) {
      const outcome = { completed: true };
      const skipped =
        batchTargets.length <= 1
          ? (await translateDubWithAgent(code, selectedTranslationAgent.id, target))
            ? []
            : [target]
          : await translateDubBatchWithAgent(batchTargets, selectedTranslationAgent.id, outcome);
      if (!outcome.completed) return;
      if (skipped.length)
        toast.error(t('dub.multi_lang_skipped', { langs: skipped.map(languageName).join(', ') }));
      else
        toast.success(
          t('dub.agent_translation_complete', {
            agent: selectedTranslationAgent.label,
          }),
        );
      return;
    }
    if (!provider || !translationReady || !code) return;
    if (agentMode && !llmAgentReady) return;
    if (forceAgent) setDubQuality('agent');
    if (batchTargets.length <= 1) {
      await translateDub(code, provider.id);
      return;
    }
    const skipped = await translateDubBatch(batchTargets, provider.id);
    if (skipped.length)
      toast.error(t('dub.multi_lang_skipped', { langs: skipped.map(languageName).join(', ') }));
  };
  const installArgosLanguagePacks = async () => {
    if (!missingArgosPacks.length || argosInstall.state) return;
    argosInstall.setState(() =>
      missingArgosPacks.map((pair) => pair.source_lang + ' → ' + pair.target_lang).join(', '),
    );
    try {
      await argosPackInstall(argosPackRequest);
      await queryClient.invalidateQueries({ queryKey: ['argos-language-packs'] });
    } catch (error) {
      console.warn('Could not install Argos language packs:', error);
      toast.error(t('dub.argos_install_failed'));
    } finally {
      argosInstall.setState(() => '');
    }
  };
  /** Why a dub cannot be generated right now, for a click that would otherwise do nothing. */
  const generationBlock = () => {
    if (!code) return t('disabledReason.language_required');
    if (ttsBlocker !== null)
      return t(ttsBlocker === 'engine' ? 'engines.none_ready_title' : 'capture.model_loading');
    return undefined;
  };
  const executeGeneration = async (regenOnly?: string[]) => {
    const blocked = generationBlock();
    if (!code || blocked) {
      toast.error(blocked);
      return;
    }
    if (batchTargets.length <= 1 || regenOnly?.length) {
      await generateDub(target, code, { regenOnly });
      return;
    }
    if (batchTranslationBlock) {
      toast.error(batchTranslationBlock);
      return;
    }
    const skipped = await generateDubBatch(batchTargets, provider?.id);
    if (skipped.length)
      toast.error(t('dub.multi_lang_skipped', { langs: skipped.map(languageName).join(', ') }));
  };

  const generateTargets = (regenOnly?: string[]) => {
    const blocked =
      generationBlock() ??
      (session.recovery
        ? t('disabledReason.recovery_pending')
        : busy
          ? t('disabledReason.generating')
          : undefined);
    if (blocked) {
      toast.error(blocked);
      return;
    }
    setGenerationReview({
      options: { regenOnly },
      segments: regenOnly?.length ? session.segments : undefined,
      effectiveTts: regenOnly?.length ? effectiveTts : undefined,
    });
  };
  const openExport = () => {
    if (hasMonitor) {
      setDubExportOpen(true);
      return;
    }
    openDubInspector('export');
    setSidebarCollapsed(false);
    setGuideDestination('export');
  };
  const selectGuideStep = (step: DubGuideStep) => {
    // "Next: Generate audio" opens the generation review, like "Skip to audio".
    // Once audio exists, one language still opens the step's pane instead.
    if (step === 'audio' && (batchTargets.length > 1 || guide.nextStep === 'audio')) {
      generateTargets();
      return;
    }
    if (step === 'export') {
      openExport();
      return;
    }
    setSidebarCollapsed(false);
    // Open the step's inspector pane in the same render, so the scroll below finds it visible.
    // With voices ready but no script yet, Voice points at the narration switch,
    // which lives in the Text pane.
    const pane = guidePane(step, guide);
    if (pane) openDubInspector(pane);
    setGuideDestination(step);
  };
  useLayoutEffect(() => {
    if (!guideDestination) return;
    const destination =
      guideDestination === 'voice' && guide.voiceReady && !guide.scriptReady
        ? 'narration'
        : guideDestination;
    const locations = {
      audio:
        document.querySelector<HTMLElement>('[data-slot="dub-generation-plan"]') ||
        voiceGuide.current,
      source: sourceGuide.current,
      voice: voiceGuide.current,
      text: languageGuide.current,
      export: exportGuide.current,
      narration: document.querySelector<HTMLElement>('[data-slot="dub-narration"]'),
    };
    const element = locations[destination];
    unfoldTo(element);
    if (destination === 'text') mainScroll.current?.scrollTo({ top: 0, behavior: 'smooth' });
    element?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    setGuideDestination(null);
  }, [guideDestination, guide.voiceReady, guide.scriptReady, sidebarCollapsed]);
  return {
    translateTargets,
    installArgosLanguagePacks,
    executeGeneration,
    generateTargets,
    openExport,
    selectGuideStep,
  };
}

/** Opens every folded group (Advanced) around a guide target, so the scroll lands on it. */
export function unfoldTo(element: Element | null | undefined) {
  for (
    let group = element?.closest('details');
    group;
    group = group.parentElement?.closest('details')
  )
    group.open = true;
}
