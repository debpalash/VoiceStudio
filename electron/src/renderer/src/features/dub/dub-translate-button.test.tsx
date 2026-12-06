import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { DubSession } from './dub-session';

const selection = vi.hoisted(() => ({ busy: false, failed: false, run: vi.fn() }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => vi.fn() }));
vi.mock('@/features/settings/translation-settings', () => ({
  useTranslationEngines: () => ({
    data: { active: 'argos', engines: [{ id: 'argos', display_name: 'Argos' }] },
  }),
}));
vi.mock('@/features/settings/model-list/use-engine-select', () => ({
  useSelection: () => selection,
}));
vi.mock('./dub-session', () => ({ setDubQuality: vi.fn() }));

import { DubTranslateButton } from './dub-translate-button';

afterEach(() => {
  cleanup();
  selection.busy = false;
});

const session = (quality: string) =>
  ({
    quality,
    recovery: null,
    segments: [{ id: '1', start: 0, end: 1, text: 'Hello' }],
  }) as unknown as DubSession;

function translate(props: Record<string, unknown> = {}) {
  render(
    <DubTranslateButton
      session={session('fast')}
      busy={false}
      code="es"
      translationReady
      selectedTranslationAgent={undefined}
      availableTranslationAgents={[]}
      translationAgent={'codex' as never}
      setTranslationAgent={vi.fn()}
      translationAgentsLoading={false}
      llmSkillsPending={false}
      llmAgentReady={false}
      translateTargets={vi.fn()}
      engineQuality="fast"
      {...props}
    />,
  );
  return screen.getByRole('button', { name: /^dub\.translate, / });
}

it('translates once the chosen engine is ready', () => {
  expect(translate()).toBeEnabled();
});

it('waits while a translator switch is still being applied', () => {
  selection.busy = true;
  expect(translate()).toBeDisabled();
});

it('keeps the LLM fallback disabled until its translation engine is ready', () => {
  // No local CLI agent: the configured LLM runs through the translation engine.
  expect(
    translate({ session: session('agent'), llmAgentReady: true, translationReady: false }),
  ).toBeDisabled();
  cleanup();
  expect(translate({ session: session('agent'), llmAgentReady: true })).toBeEnabled();
});
