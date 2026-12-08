import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Menu } from '@base-ui/react/menu';
import type { TranslationEngine } from '@/features/settings/translation-settings';
import { DubTranslatorMenu, agentChoice, engineChoice } from './dub-translator-menu';
import { accuracyTier, engineAccuracy } from './dub-translator-rating';
import type { DubSession } from './dub-session';

const session = vi.hoisted(() => ({ quality: vi.fn(), options: vi.fn() }));
vi.mock('./dub-session', () => ({
  setDubQuality: session.quality,
  setDubTranslationOptions: session.options,
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      values ? `${key}(${Object.values(values).join('|')})` : key,
  }),
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const engine = (id: string, extra: Partial<TranslationEngine> = {}): TranslationEngine => ({
  id,
  display_name: `${id} (Local, Fast)`,
  category: 'offline',
  installed: true,
  needs_key: false,
  pip_package: null,
  ...extra,
});

function renderMenu(quality: DubSession['quality'], onChoose = vi.fn()) {
  const argos = engine('argos');
  render(
    <Menu.Root open>
      <Menu.Portal>
        <Menu.Positioner>
          <Menu.Popup>
            <DubTranslatorMenu
              session={{ quality } as DubSession}
              locked={false}
              usingAgent={quality === 'agent'}
              choice={quality === 'agent' ? agentChoice('codex') : engineChoice('argos')}
              onChoose={onChoose}
              agents={[{ id: 'codex', label: 'Codex', version: '1.0' } as never]}
              llmAgentReady
              engines={[argos, engine('nllb', { installed: false })]}
              activeEngine={argos}
              openSettings={vi.fn()}
            />
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>,
  );
  return onChoose;
}

it('names every translator with its accuracy tier and marks the chosen one', () => {
  const onChoose = renderMenu('fast');
  const argos = screen.getByRole('menuitemradio', {
    name: 'dub.translator_option(argos|dub.accuracy_basic|65)',
  });
  expect(argos.getAttribute('aria-checked')).toBe('true');
  const codex = screen.getByRole('menuitemradio', {
    name: 'dub.translator_option(Codex|dub.accuracy_best|95)',
  });
  expect(codex.getAttribute('aria-checked')).toBe('false');
  fireEvent.click(codex);
  expect(onChoose).toHaveBeenCalledWith(agentChoice('codex'));
  // A translator that is not installed stays listed but cannot be chosen.
  expect(
    screen.getByRole('menuitemradio', { name: /^dub\.translator_option\(nllb\|/ }),
  ).toHaveProperty('ariaDisabled', 'true');
});

it('offers the engine style and switches inside the menu', () => {
  renderMenu('fast');
  fireEvent.click(screen.getByRole('menuitemradio', { name: 'settings.translate_cinematic' }));
  expect(session.quality).toHaveBeenCalledWith('cinematic');
  const condense = screen.getByRole('menuitemcheckbox', { name: 'dub.condense_label' });
  expect(condense.getAttribute('aria-checked')).toBe('false');
  fireEvent.click(condense);
  expect(session.options).toHaveBeenCalledWith({ condenseSuggest: true });
});

it('hides engine options while an agent translates', () => {
  renderMenu('agent');
  expect(screen.queryByRole('menuitemradio', { name: 'settings.translate_fast' })).toBeNull();
  expect(screen.queryByRole('menuitemcheckbox')).toBeNull();
});

it('rates every translation engine the backend offers', () => {
  const source = readFileSync(
    resolve(__dirname, '../../../../../../backend/services/translation_engines.py'),
    'utf8',
  );
  const ids = [...source.matchAll(/"id":\s*"([^"]+)"/g)].map((match) => match[1]);
  expect(ids.length).toBeGreaterThan(5);
  expect(ids.filter((id) => engineAccuracy(id) === undefined)).toEqual([]);
  expect([95, 90, 80, 79, 70, 69].map(accuracyTier)).toEqual([
    'best',
    'best',
    'great',
    'good',
    'good',
    'basic',
  ]);
});

it('lets a long engine name wrap, with its detail on a line of its own', () => {
  renderMenu('fast');
  const argos = screen.getByRole('menuitemradio', { name: /^dub\.translator_option\(argos\|/ });
  const name = argos.querySelector('[data-slot="translator-name"]')!;
  expect(name.textContent).toBe('argos');
  expect(name.className).not.toMatch(/\btruncate\b/);
  const detail = argos.querySelector('[data-slot="translator-detail"]')!;
  expect(detail.textContent).toBe('Local, Fast');
  // Not squeezed beside the name in the same line.
  expect(name.parentElement!.contains(detail)).toBe(false);
});

it('puts the accuracy beside the name, using the menu width instead of a line of its own', () => {
  renderMenu('fast');
  const argos = screen.getByRole('menuitemradio', { name: /^dub\.translator_option\(argos\|/ });
  const accuracy = argos.querySelector('[data-slot="translator-accuracy"]')!;
  const text = argos.querySelector('[data-slot="translator-name"]')!.closest('.grid')!;
  // A sibling of the name/detail column inside the row, not stacked under it.
  expect(accuracy.parentElement).toBe(argos);
  expect(text.contains(accuracy)).toBe(false);
});
