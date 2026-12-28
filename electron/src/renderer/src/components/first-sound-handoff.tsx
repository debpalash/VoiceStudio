import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useEngines } from '@/hooks/use-engines';
import { useGenerateClone } from '@/hooks/use-generate';
import { isPresetOnly } from '@/hooks/use-tts-readiness';
import { cloneSettingsStore, setCloneSetting } from '@/lib/store/clone-settings';
import { router } from '@/router';
import { readDraft, replaceRecipe, writeDraft } from '@/features/design/design-draft';
import defaults from '@shared/utils/firstSound.json';
import { instructToVdStates, mergeDescribedAttrs } from '@shared/utils/voiceInstruct';
import { pickDesignSeed } from '@shared/utils/seed';
import { FIRST_SOUND_EVENT } from '@/lib/first-sound';

/**
 * Finish onboarding by doing the product's core job through the normal shared
 * controller. The Design workspace therefore owns progress, cancellation,
 * recovery and Vidstack playback exactly like a user-started generation.
 */
export function FirstSoundHandoff() {
  const { t } = useTranslation();
  const { generateDesign, designBlocker, generate, cloneBlocker } = useGenerateClone();
  const { activeTts } = useEngines();
  const presetOnly = isPresetOnly(activeTts);
  const presetPending = useRef(false);
  const running = useRef(false);
  const pending = useRef(false);

  useEffect(() => {
    const run = async () => {
      if (running.current || !pending.current) return;
      if (designBlocker === 'design') {
        // Waiting would never end: show the workspace that explains why.
        pending.current = false;
        if (presetOnly) {
          // A built-in voice speaks from the main workspace instead.
          if (!cloneSettingsStore.state.text.trim()) {
            setCloneSetting('text', defaults.presetText);
            presetPending.current = true;
          }
          await router.navigate({ to: '/clone' });
          return;
        }
        await router.navigate({ to: '/design' });
        return;
      }
      if (designBlocker) return;
      pending.current = false;
      running.current = true;
      // A designed voice: nobody has given a clip yet.
      const text = t('demo.first_sound');
      const seed = pickDesignSeed(false, null);
      writeDraft(
        replaceRecipe(readDraft(), {
          text,
          attrs: mergeDescribedAttrs(instructToVdStates(defaults.instruct)),
          seed,
          profileId: null,
        }),
      );
      await router.navigate({ to: '/design' });
      try {
        await generateDesign({
          text,
          instruct: defaults.instruct,
          seed,
          language: 'Auto',
        });
      } finally {
        running.current = false;
      }
    };
    const listener = () => {
      pending.current = true;
      void run().catch(() => {
        // The normal generation controller owns actionable failures. Navigation
        // teardown must not leak a rejected onboarding promise into Chromium.
      });
    };
    window.addEventListener(FIRST_SOUND_EVENT, listener);
    if (pending.current) void run().catch(() => {});
    return () => window.removeEventListener(FIRST_SOUND_EVENT, listener);
  }, [designBlocker, generateDesign, presetOnly, t]);

  useEffect(() => {
    // The text above reaches the readiness check one render later.
    if (!presetPending.current || cloneBlocker === 'text' || cloneBlocker === 'loading') return;
    presetPending.current = false;
    // Someone already typed something else: theirs is not ours to start.
    if (!cloneBlocker && cloneSettingsStore.state.text === defaults.presetText) void generate();
  }, [cloneBlocker, generate]);

  return null;
}
