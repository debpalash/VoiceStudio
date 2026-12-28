import { act, render, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { FirstSoundHandoff } from './first-sound-handoff';
import { FIRST_SOUND_EVENT } from '@/lib/first-sound';

const mocks = vi.hoisted(() => ({
  blocker: null as string | null,
  generate: vi.fn(async () => {}),
  navigate: vi.fn(async () => {}),
}));
vi.mock('react-i18next', () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t }) };
});
vi.mock('@/hooks/use-generate', () => ({
  useGenerateClone: () => ({ generateDesign: mocks.generate, designBlocker: mocks.blocker }),
}));
vi.mock('@/router', () => ({ router: { navigate: mocks.navigate } }));

beforeEach(() => {
  vi.clearAllMocks();
  mocks.blocker = null;
});

it('speaks a welcome that does not claim the designed voice is a clone', async () => {
  render(<FirstSoundHandoff />);
  act(() => void window.dispatchEvent(new Event(FIRST_SOUND_EVENT)));
  await waitFor(() => expect(mocks.generate).toHaveBeenCalledOnce());
  expect(mocks.generate).toHaveBeenCalledWith(
    expect.objectContaining({ text: 'demo.first_sound' }),
  );
});

it('waits for a loading engine, then speaks once', async () => {
  mocks.blocker = 'loading';
  const view = render(<FirstSoundHandoff />);
  act(() => void window.dispatchEvent(new Event(FIRST_SOUND_EVENT)));
  expect(mocks.generate).not.toHaveBeenCalled();
  mocks.blocker = null;
  view.rerender(<FirstSoundHandoff />);
  await waitFor(() => expect(mocks.generate).toHaveBeenCalledOnce());
});
