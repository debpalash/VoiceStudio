import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { DubTranslationToggles } from './dub-translation-toggles';
import type { DubSession } from './dub-session';

const options = vi.hoisted(() => vi.fn());
vi.mock('./dub-session', () => ({ setDubTranslationOptions: options }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('names each switch by its label and toggles it from the label, with help beside it', () => {
  render(<DubTranslationToggles session={{} as DubSession} locked={false} />);
  const toggle = screen.getByRole('switch', { name: 'dub.condense_label' });
  expect(toggle).toBeTruthy();
  fireEvent.click(screen.getByText('dub.condense_label'));
  expect(options).toHaveBeenCalledWith({ condenseSuggest: true });
  expect(screen.getByRole('button', { name: 'dub.condense_title' })).toBeTruthy();
});
