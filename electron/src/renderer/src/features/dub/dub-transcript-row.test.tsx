import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { DubTranscriptRow } from './dub-transcript-row';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

afterEach(cleanup);

const segment = { id: 'a', start: 0, end: 2, text: 'Hola', text_original: 'Hello' };

function row(overrides: Record<string, unknown> = {}) {
  const props = {
    busy: false,
    code: 'es',
    compact: false,
    cursors: { current: new Map() },
    editingSegmentId: null,
    expandedSegmentId: null,
    find: { query: '', activeRange: () => ({}), holdsActive: () => false },
    inspector: null,
    issueSeverities: new Map(),
    livePreview: { liveSegmentId: null, onEdit: vi.fn(), onToggle: vi.fn(), stop: vi.fn() },
    livePreviewEnabled: false,
    previewDubSegment: vi.fn(),
    previewingSegmentId: null,
    profiles: { data: [] },
    readySpeechIds: new Set<string>(),
    regenerationBlock: undefined,
    seekToSegment: vi.fn(),
    segmentVirtualizer: { measure: vi.fn() },
    selectTranscriptSegment: vi.fn(),
    selectedSegmentId: null,
    selectedSegmentIds: new Set<string>(),
    session: { segments: [segment], tracks: ['es'], recovery: null, jobId: 'job' },
    setClipCue: vi.fn(),
    setEditingSegmentId: vi.fn(),
    setExpandedSegmentId: vi.fn(),
    setSelectedSegmentId: vi.fn(),
    setSelectedSegmentIds: vi.fn(),
    splitAtCursor: vi.fn(),
    generateTargets: vi.fn(),
    index: 0,
    segment,
    ...overrides,
  } as unknown as Parameters<typeof DubTranscriptRow>[0];
  render(<DubTranscriptRow {...props} />);
  return props;
}

const regenerate = () => screen.queryByRole('button', { name: 'dub.regen_one' });

// #4617: a line without a saved take had no way to render and keep just that line.
it('renders just this line into the existing track', () => {
  const props = row();
  fireEvent.click(regenerate()!);
  expect(props.generateTargets).toHaveBeenCalledWith(['a']);
  expect(props.previewDubSegment).not.toHaveBeenCalled();
});

it('offers nothing until the language has a track', () => {
  row({ session: { segments: [segment], tracks: [], recovery: null, jobId: 'job' } });
  expect(regenerate()).toBeNull();
});

it('stays disabled while generation is blocked', () => {
  row({ regenerationBlock: 'No engine' });
  expect(regenerate()).toBeDisabled();
});

it('keeps the button for a very short cue that the timing mode can still speak', () => {
  const short = { ...segment, end: 0.04 };
  const session = { segments: [short], tracks: ['es'], recovery: null, jobId: 'job' };
  row({ segment: short, session });
  expect(regenerate()).toBeNull();
  cleanup();
  row({ segment: short, session: { ...session, subtitleOnly: true, autoFitOverflow: true } });
  expect(regenerate()).not.toBeNull();
});

it('keeps the clip picker available after editing a line on a rendered track', async () => {
  const props = row();
  fireEvent.keyDown(screen.getByRole('button', { name: 'segmentEditing.more' }), {
    key: 'ArrowDown',
  });
  fireEvent.click(await screen.findByRole('menuitem', { name: 'dub.clip_takes' }));
  expect(props.setClipCue).toHaveBeenCalledWith({ job: 'job', language: 'es', id: 'a' });
});
