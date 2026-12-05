import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { DubNarrationPanel, useDubNarrationDisclosure } from './dub-narration-panel';
import type { DubSession } from './dub-session';
const toggle = vi.hoisted(() => vi.fn());
const native = vi.hoisted(() => ({ save: vi.fn(), reveal: vi.fn() }));
vi.mock('@/lib/native-save', () => ({ saveNativeData: native.save }));
vi.mock('@/components/bridge', () => ({
  getBridge: () => ({ files: { revealPath: native.reveal } }),
}));
vi.mock('./dub-session', () => ({ setDubNarrationEnabled: toggle }));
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

function PanelHarness({
  inSetup,
  ...props
}: Omit<ComponentProps<typeof DubNarrationPanel>, 'disclosure'> & { inSetup?: boolean }) {
  const disclosure = useDubNarrationDisclosure(props.session.project?.id || props.session.jobId);
  const panel = <DubNarrationPanel {...props} disclosure={disclosure} />;
  return inSetup ? <aside>{panel}</aside> : <section>{panel}</section>;
}

it('offers consolidation as an explicit step without generating audio', () => {
  render(<PanelHarness session={session} code="en" disabled={false} />);
  fireEvent.click(screen.getByRole('button', { name: 'dub.narration_prepare' }));
  expect(toggle).toHaveBeenCalledWith(true);
});
it('locks changes during generation and permits returning from an empty block script', () => {
  const { rerender } = render(<PanelHarness session={session} code="en" disabled />);
  expect(
    screen.getByRole('button', { name: 'dub.narration_prepare' }).hasAttribute('disabled'),
  ).toBe(true);
  rerender(
    <PanelHarness
      session={{
        ...session,
        segments: [],
        narration: {
          enabled: true,
          language: 'en',
          captions: segments,
          blocks: segments,
          sourceKey: '',
        },
      }}
      code="en"
      disabled={false}
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'dub.narration_use_captions' }));
  expect(toggle).toHaveBeenCalledWith(false);
});

it.each([false, true])(
  'keeps narration open after returning to subtitles, setup pane %s',
  (inSetup) => {
    toggle.mockReturnValueOnce(true);
    const narration = {
      enabled: true,
      language: 'en',
      captions: segments,
      blocks: segments,
      sourceKey: '',
    };
    const onUseCaptions = vi.fn();
    const { container, rerender } = render(
      <PanelHarness
        session={{ ...session, narration }}
        code="en"
        disabled={false}
        onUseCaptions={onUseCaptions}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'dub.narration_use_captions' }));
    expect(onUseCaptions).toHaveBeenCalledOnce();
    rerender(<PanelHarness session={session} code="en" disabled={false} inSetup={inSetup} />);
    expect(container.querySelector('details')?.open).toBe(true);
    rerender(
      <PanelHarness
        session={{ ...session, jobId: 'another-job' }}
        code="en"
        disabled={false}
        inSetup={inSetup}
      />,
    );
    expect(container.querySelector('details')?.open).toBe(false);
    rerender(<PanelHarness session={session} code="en" disabled={false} inSetup={inSetup} />);
    expect(container.querySelector('details')?.open).toBe(false);
  },
);

it('shows the confirmed script destination and can reveal its folder', async () => {
  native.save.mockResolvedValue({ canceled: false, path: '/chosen/script.dub.json' });
  native.reveal.mockResolvedValue(undefined);
  render(
    <PanelHarness
      session={{
        ...session,
        narration: {
          enabled: true,
          language: 'en',
          captions: segments,
          blocks: segments,
          sourceKey: '',
        },
      }}
      code="en"
      disabled={false}
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'dub.narration_save' }));
  expect(await screen.findByText('/chosen/script.dub.json')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'dub.export_show_folder' }));
  expect(native.reveal).toHaveBeenCalledWith('/chosen/script.dub.json');
});

it('explains itself and its unavailable action on hover or focus, not in paragraphs', () => {
  const untranslated = { ...session, target: 'Spanish' } as DubSession;
  render(<PanelHarness session={untranslated} code="es" disabled={false} />);
  expect(screen.getByRole('button', { name: 'dub.narration_intro' })).toBeTruthy();
  expect(screen.queryByText('dub.narration_intro')).toBeNull();
  expect(
    screen.getByRole('button', { name: 'dub.narration_prepare' }).hasAttribute('disabled'),
  ).toBe(true);
  // The reason stays reachable: the wrapper is focusable and named by it.
  expect(screen.getByLabelText('dub.narration_need_text').getAttribute('tabindex')).toBe('0');
  expect(screen.queryByText('dub.narration_need_text')).toBeNull();
});
