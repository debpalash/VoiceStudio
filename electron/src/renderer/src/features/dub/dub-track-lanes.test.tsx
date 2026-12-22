import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { DubSegmentTimeline } from './dub-segment-timeline';
import type { DubPageModel } from './use-dub-page-model';
import { requestPlaybackRange } from '@/lib/audio/playback-clock';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('./dub-session', () => ({ deleteDubSegment: vi.fn(), moveResizeDubSegment: vi.fn() }));
vi.mock('./use-dub-onsets', () => ({
  useDubOnsets: () => ({ onsets: [], peaks: [0.5], source: 'vocals' }),
}));
vi.mock('@/lib/audio/playback-clock', () => ({
  usePlaybackClock: () => ({ duration: 10, time: 0 }),
  requestPlaybackRange: vi.fn(),
  requestPlaybackSeek: vi.fn(),
}));

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function setup(patch: Record<string, unknown> = {}, lines = 2) {
  const master = document.createElement('video');
  const select = vi.fn();
  const segments = Array.from({ length: lines }, (_, i) => ({
    id: `s${i}`,
    start: (i * 10) / lines,
    end: (i * 10 + 8) / lines,
    text: 'Line',
    text_original: 'Line',
  }));
  const model = {
    session: { jobId: 'job', segments, duration: 10, subtitleOnly: false, phase: 'done' },
    busy: false,
    playbackSource: 'dub-job',
    preview: 'original',
    source: '/dub/media/job',
    code: 'es',
    previewTracks: ['es'],
    publishedMixes: { es: { revision: 'r1', cues: {} } },
    publicationLookupUnavailable: false,
    job: 'job',
    canSeekPreview: true,
    previewPlayer: { current: master },
    previewingSegmentId: null,
    selectedSegmentId: null,
    selectTranscriptSegment: select,
    cueRangeForTrack: (_: string, cue: { start: number; end: number }) => cue,
    readySpeechIds: new Set<string>(),
    previewDubSegment: vi.fn(),
    ...patch,
  } as unknown as DubPageModel;
  const view = render(<DubSegmentTimeline model={model} />);
  return { ...view, master, select, model };
}

const audio = (lane: string) =>
  document.querySelector<HTMLAudioElement>(`audio[data-lane-audio="${lane}"]`)!;
const lane = (name: string) => document.querySelector<HTMLElement>(`[data-lane="${name}"]`)!;
const tracks = () => screen.getByRole('button', { name: 'exportModal.tracks' });
function load(name: string, duration = 10) {
  Object.defineProperty(audio(name), 'duration', { configurable: true, value: duration });
  act(() => void fireEvent.loadedMetadata(audio(name)));
}
const mute = (name: string) =>
  screen.getByRole('button', { name: `player.mute · dubTracks.${name}` });
const solo = (name: string) =>
  screen.getByRole('button', { name: `dubTracks.solo · dubTracks.${name}` });

it('is off by default: no lanes, no audio, and the preview is left alone', () => {
  const { master, container } = setup();
  expect(tracks().getAttribute('aria-pressed')).toBe('false');
  expect(container.querySelector('[data-slot="dub-track-lanes"]')).toBeNull();
  expect(container.querySelector('audio')).toBeNull();
  expect(master.muted).toBe(false);
});

it('remembers Tracks, takes over listening and gives it back', () => {
  const { master, unmount, model } = setup();
  fireEvent.click(tracks());
  expect(audio('dubbed').getAttribute('src')).toContain(
    '/dub/download-audio/job?lang=es&preserve_bg=false&publication=r1',
  );
  expect(master.muted).toBe(false); // nothing can play yet
  load('original');
  load('dubbed');
  load('background');
  expect(master.muted).toBe(true);
  fireEvent.click(tracks());
  expect(master.muted).toBe(false);
  expect(document.querySelector('audio')).toBeNull();
  fireEvent.click(tracks());
  unmount();
  render(<DubSegmentTimeline model={model} />);
  expect(tracks().getAttribute('aria-pressed')).toBe('true');
});

it('mutes and solos for listening, and keeps lanes on the preview clock', () => {
  const { master } = setup();
  fireEvent.click(tracks());
  ['original', 'dubbed', 'background'].forEach((name) => load(name));
  const heard = () => ['original', 'dubbed', 'background'].filter((name) => !audio(name).muted);
  expect(heard()).toEqual(['original', 'dubbed', 'background']);
  fireEvent.click(mute('original'));
  expect(heard()).toEqual(['dubbed', 'background']);
  fireEvent.click(solo('background'));
  expect(heard()).toEqual(['background']);
  master.currentTime = 6;
  act(() => void fireEvent(master, new Event('seeked')));
  expect(audio('dubbed').currentTime).toBe(6);
  master.playbackRate = 2;
  act(() => void fireEvent(master, new Event('ratechange')));
  expect(audio('original').playbackRate).toBe(2);
  expect(screen.getByText('dubTracks.listen_only')).toBeTruthy();
});

it('shows a lane without audio as empty, with its reason', () => {
  setup({ previewTracks: [] });
  fireEvent.click(tracks());
  expect(audio('dubbed')).toBeNull();
  expect(lane('dubbed').textContent).toContain('dubTracks.no_dub');
  act(() => void fireEvent.error(audio('original')));
  expect(lane('original').textContent).toContain('dubTracks.no_voice');
  expect((mute('original') as HTMLButtonElement).disabled).toBe(true);
});

it('does not overlay a retimed dub on the source timeline', () => {
  setup();
  fireEvent.click(tracks());
  load('original');
  load('dubbed', 14);
  expect(lane('dubbed').dataset.status).toBe('timing');
  expect(lane('original').dataset.status).toBe('ready');
  cleanup();
  setup({ preview: 'es' });
  load('original'); // Tracks was remembered
  load('dubbed', 14);
  expect(lane('dubbed').dataset.status).toBe('ready');
  expect(lane('original').dataset.status).toBe('timing');
});

it('selects the line of a clip and plays it with the existing range action', () => {
  const { select } = setup();
  fireEvent.click(tracks());
  load('dubbed');
  const list = screen.getByRole('listbox', { name: 'dubTracks.dubbed' });
  const clips = () => [...list.querySelectorAll<HTMLElement>('[data-lane-clip]')];
  fireEvent.click(clips()[1]);
  expect(select).toHaveBeenLastCalledWith('s1');
  fireEvent.keyDown(clips()[1], { key: 'ArrowLeft' });
  expect(select).toHaveBeenLastCalledWith('s0');
  fireEvent.keyDown(clips()[0], { key: 'Enter' });
  expect(requestPlaybackRange).toHaveBeenCalledWith('dub-job', 0, 4, 'original', '/dub/media/job');
});

it('stays light with hundreds of lines', () => {
  setup({}, 900);
  fireEvent.click(tracks());
  load('dubbed');
  const list = screen.getByRole('listbox', { name: 'dubTracks.dubbed' });
  expect(list.querySelectorAll('[data-lane-clip]').length).toBeLessThan(3);
  expect(list.querySelector('path')!.getAttribute('d')!.split('M').length - 1).toBe(900);
});
