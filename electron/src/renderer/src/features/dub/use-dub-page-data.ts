import type { TFunction } from 'i18next';
import type { DubSession } from './dub-session';
import type { RepairAgentId, RepairAgentInfo } from '../../../../preload/index.d';
import { useTranslationEngines } from '@/features/settings/translation-settings';
import { useLlmSkills, agentFitSkillsReady } from '@/features/settings/llm-skills';
import { useModelCatalogue } from '@/features/settings/model-catalogue-query';
import { useProfiles } from '@/hooks/use-profiles';
import { useNavigate } from '@tanstack/react-router';
import { useLongformSession } from '../longform/longform-session';
import { useState } from 'react';
import { canCreateStoryFromDub, storiesDraftOccupied, loadDubIntoStories } from './dub-to-story';
import { runRendererTask } from '@/lib/global-error-recovery';
import { useTtsReadiness } from '@/hooks/use-tts-readiness';

export interface DubPageDataInput {
  session: NoInfer<DubSession>;
  t: TFunction<'translation', undefined>;
  translationAgents: RepairAgentInfo[];
  translationAgent: RepairAgentId;
}

/** Engines, profiles, readiness and the story handoff. */
export function useDubPageData({
  session,
  t,
  translationAgents,
  translationAgent,
}: DubPageDataInput) {
  const engines = useTranslationEngines();
  const llmSkills = useLlmSkills();
  const modelCatalogue = useModelCatalogue();
  const profiles = useProfiles();
  const navigate = useNavigate();
  const longform = useLongformSession();
  const [storyOpen, setStoryOpen] = useState(false);
  // A dub already knows who says what: diarisation grouped the segments and the
  // Cast strip gave each speaker a voice. Rebuilding that as a Story by hand
  // means retyping every line, so offer it once there are segments to carry.
  const storyFromDub = canCreateStoryFromDub(session);
  // Loading replaces whatever is in Stories, so ask first — but only when there
  // is something to lose.
  const storyOccupied = storiesDraftOccupied(longform.drafts.stories);
  const createStoryFromDub = () => {
    if (!profiles.isSuccess) return;
    const loaded = loadDubIntoStories(session.segments, {
      profiles: profiles.data,
      unknownSpeakerLabel: t('dubWorkspace.storySpeaker'),
    });
    // Nothing was loaded — a render started while the confirm was open, say.
    // Navigating would show the old script and look like the action worked.
    if (loaded) runRendererTask('Create Story from dub', () => navigate({ to: '/stories' }));
  };
  // The current remote Dubbing producer still prepares a local fallback
  // before dispatch, so do not promise remote-only readiness yet.
  const ttsBlocker = useTtsReadiness('dub');
  const readinessMessage = ttsBlocker
    ? t(ttsBlocker === 'engine' ? 'engines.none_ready_title' : 'capture.model_loading')
    : undefined;
  const llmAgentReady = agentFitSkillsReady(llmSkills.data);
  const availableTranslationAgents = translationAgents.filter((agent) => agent.available);
  const selectedTranslationAgent = availableTranslationAgents.find(
    (agent) => agent.id === translationAgent,
  );
  const busy = !['idle', 'editing', 'done'].includes(session.phase);
  return {
    engines,
    llmSkills,
    modelCatalogue,
    profiles,
    navigate,
    longform,
    storyOpen,
    setStoryOpen,
    storyFromDub,
    storyOccupied,
    createStoryFromDub,
    ttsBlocker,
    readinessMessage,
    llmAgentReady,
    availableTranslationAgents,
    selectedTranslationAgent,
    busy,
  };
}
