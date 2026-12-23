import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { DubTimingPanel } from './dub-timing-panel';
import type { DubSession } from './dub-session';

const store = vi.hoisted(() => ({ production: vi.fn(), fit: vi.fn() }));
vi.mock('./dub-session', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./dub-session')>()),
  setDubProduction: store.production,
  setDubFitOptions: store.fit,
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const session = (extra: Partial<DubSession> = {}) => ({ ...extra }) as DubSession;

it('keeps the modes in view, defaults to Lip sync and folds the rest under Advanced', () => {
  const { container } = render(<DubTimingPanel session={session()} locked={false} />);
  const more = container.querySelector('details');
  expect(more?.open).toBe(false);
  const mode = screen.getByRole('button', { name: 'dub.timing_lip_sync' });
  expect(mode.getAttribute('aria-pressed')).toBe('true');
  expect(more?.contains(mode)).toBe(false);
  expect(more?.contains(screen.getByRole('switch', { name: 'dub.auto_fit_overflow' }))).toBe(true);
  const check = screen.getByRole('switch', { name: 'audiobook.retry_mismatch' });
  expect(more?.contains(check)).toBe(true);
  fireEvent.click(check);
  expect(store.production).toHaveBeenCalledWith({ verifySpeech: true });
});

it('opens Advanced when one of its options is already in use', () => {
  const { container } = render(
    <DubTimingPanel session={session({ autoFitOverflow: true })} locked={false} />,
  );
  expect(container.querySelector('details')?.open).toBe(true);
  cleanup();
  const again = render(
    <DubTimingPanel session={session({ voiceMatch: 'consistent' })} locked={false} />,
  );
  expect(again.container.querySelector('details')?.open).toBe(true);
});

it('decides Advanced again when another project opens in the same mounted pane', () => {
  const { container, rerender } = render(
    <DubTimingPanel session={session({ jobId: 'a', playbackDraftId: 1 })} locked={false} />,
  );
  expect(container.querySelector('details')?.open).toBe(false);
  // The same job reopened (a new draft id) with auto-fit on shows the option.
  rerender(
    <DubTimingPanel
      session={session({ jobId: 'a', playbackDraftId: 2, autoFitOverflow: true })}
      locked={false}
    />,
  );
  expect(container.querySelector('details')?.open).toBe(true);
});

it('is a toolbox: every mode and option is a control, explained by its tooltip', () => {
  render(<DubTimingPanel session={session({ timingStrategy: 'smart_fit' })} locked={false} />);
  for (const hint of [
    'dub.timing_lip_sync_hint',
    'dub.timing_concise_hint',
    'dub.timing_smart_fit_title',
    'dub.timing_stretch_video_hint',
    'dub.auto_fit_overflow_hint',
    'dub.voice_match_title',
  ])
    expect(screen.queryByText(hint)).toBeNull();
  expect(screen.getByRole('button', { name: 'dub.auto_fit_overflow_hint' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'dub.voice_match_title' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'dub.timing_concise' }));
  expect(store.production).toHaveBeenCalledWith({ timingStrategy: 'concise' });
  fireEvent.click(screen.getByRole('switch', { name: 'dub.auto_fit_overflow' }));
  expect(store.production).toHaveBeenCalledWith({ autoFitOverflow: true });
  fireEvent.click(screen.getByRole('button', { name: 'dub.voice_match_consistent' }));
  expect(store.production).toHaveBeenCalledWith({ voiceMatch: 'consistent' });
});

it('shows the speed limits only for Smart Fit and locks every control while busy', () => {
  const { rerender } = render(<DubTimingPanel session={session()} locked={false} />);
  expect(screen.queryByRole('slider', { name: 'dub.fit_max_speed' })).toBeNull();
  rerender(<DubTimingPanel session={session({ timingStrategy: 'smart_fit' })} locked />);
  expect(screen.getByRole('slider', { name: 'dub.fit_max_speed' }).hasAttribute('disabled')).toBe(
    true,
  );
  expect(screen.getByRole('button', { name: 'dub.timing_concise' }).hasAttribute('disabled')).toBe(
    true,
  );
});


it('chooses exact source slices without editing assignments', () => {
  render(<DubTimingPanel session={session({ voiceMatch: 'consistent' })} locked={false} />);
  fireEvent.click(screen.getByRole('button', { name: 'dub.voice_match_source_slice' }));
  expect(store.production).toHaveBeenCalledWith({ voiceMatch: 'source_slice' });
});
