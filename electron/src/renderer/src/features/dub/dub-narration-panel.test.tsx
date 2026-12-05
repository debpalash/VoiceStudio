import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { DubNarrationPanel } from './dub-narration-panel';
import type { DubSession } from './dub-session';
const toggle = vi.hoisted(() => vi.fn());
const native = vi.hoisted(() => ({ save: vi.fn(), reveal: vi.fn() }));
vi.mock('@/lib/native-save', () => ({ saveNativeData: native.save }));
vi.mock('@/components/bridge', () => ({
  getBridge: () => ({ files: { revealPath: native.reveal } }),
}));
const production = vi.hoisted(() => vi.fn());
vi.mock('./dub-session', () => ({
  setDubNarrationEnabled: toggle,
  setDubProduction: production,
  restoreDubNarrationWindows: vi.fn(),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (k: string) => k }) }));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
const segments = [
  {
    id: 'a',
    start: 0,
    end: 4,
    text: 'Hello world.',
    text_original: 'Hello world.',
    profile_id: 'voice',
  },
];
const session = {
  jobId: 'job',
  filename: 'test.srt',
  phase: 'editing',
  target: 'English',
  sourceLang: 'en',
  segments,
  tracks: [],
  recovery: null,
} as unknown as DubSession;

const narration = {
  enabled: true,
  language: 'en',
  captions: segments,
  blocks: segments,
  sourceKey: '',
};
const Panel = (props: Partial<Parameters<typeof DubNarrationPanel>[0]>) => (
  <DubNarrationPanel session={session} code="en" disabled={false} {...props} />
);

it('is one always-visible row with an on/off switch, not an accordion', () => {
  const { container } = render(<Panel />);
  expect(container.querySelector('details')).toBeNull();
  const merge = screen.getByRole('switch', { name: 'dub.narration_merge_title' });
  fireEvent.click(merge);
  expect(toggle).toHaveBeenCalledWith(true);
  expect(screen.getByRole('button', { name: 'dub.compare_title' })).toBeTruthy();
});

it('locks changes during generation', () => {
  render(<Panel disabled />);
  expect(
    screen.getByRole('switch', { name: 'dub.narration_merge_title' }).hasAttribute('data-disabled'),
  ).toBe(true);
});

it('returns to subtitle segments from the switch and hands back the cue controls', () => {
  toggle.mockReturnValueOnce(true);
  const onUseCaptions = vi.fn();
  render(<Panel session={{ ...session, narration }} onUseCaptions={onUseCaptions} />);
  fireEvent.click(screen.getByRole('switch', { name: 'dub.flow_voice_script' }));
  expect(toggle).toHaveBeenCalledWith(false);
  expect(onUseCaptions).toHaveBeenCalledOnce();
});

it('returns from an empty block script', () => {
  render(<Panel session={{ ...session, segments: [], narration }} />);
  fireEvent.click(screen.getByRole('switch', { name: 'dub.flow_voice_script' }));
  expect(toggle).toHaveBeenCalledWith(false);
});

it('drops a wanted-but-unprepared script with one button', () => {
  const onUseCaptions = vi.fn();
  render(<Panel session={{ ...session, narrationWanted: true }} onUseCaptions={onUseCaptions} />);
  fireEvent.click(screen.getByRole('button', { name: 'dub.narration_use_captions' }));
  expect(production).toHaveBeenCalledWith({ narrationWanted: false });
  expect(onUseCaptions).toHaveBeenCalledOnce();
});

it('shows the confirmed script destination and can reveal its folder', async () => {
  native.save.mockResolvedValue({ canceled: false, path: '/chosen/script.dub.json' });
  native.reveal.mockResolvedValue(undefined);
  render(<Panel session={{ ...session, narration }} />);
  fireEvent.click(screen.getByRole('button', { name: 'dub.narration_save' }));
  expect(await screen.findByText(/\/chosen\/script\.dub\.json/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'dub.export_show_folder' }));
  expect(native.reveal).toHaveBeenCalledWith('/chosen/script.dub.json');
});

it('explains itself and why it is unavailable on hover, focus or tap, not in paragraphs', () => {
  render(<Panel session={{ ...session, target: 'Spanish' } as DubSession} code="es" />);
  expect(screen.getByRole('button', { name: 'dub.narration_intro' })).toBeTruthy();
  expect(screen.queryByText('dub.narration_intro')).toBeNull();
  expect(
    screen.getByRole('switch', { name: 'dub.narration_merge_title' }).hasAttribute('data-disabled'),
  ).toBe(true);
  // The reason stays reachable: the wrapper is focusable and named by it.
  expect(screen.getByLabelText('dub.narration_need_text').getAttribute('tabindex')).toBe('0');
  expect(screen.queryByText('dub.narration_need_text')).toBeNull();
});
