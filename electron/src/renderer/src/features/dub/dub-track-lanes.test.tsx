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

const gain = { value: 1 };
class FakeAudioContext {
  state = 'running';
  destination = {};
  resume = () => Promise.resolve();
  createGain = () => ({ gain, connect: () => {} });
  createMediaElementSource = () => ({ connect: () => {} });
}

beforeEach(() => {
  gain.value = 1;
  vi.stubGlobal('AudioContext', FakeAudioContext);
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
async function load(name: string, duration = 10) {
  Object.defineProperty(audio(name), 'duration', { configurable: true, value: duration });
  await act(async () => void fireEvent.loadedMetadata(audio(name)));
}
async function loadAll(duration = 10) {
  for (const name of ['original', 'dubbed', 'background']) {
    if (audio(name)) await load(name, name === 'dubbed' ? duration : 10);
  }
}
const fail = async (name: string) => {
  await act(async () => void fireEvent.error(audio(name)));
};
const heard = () =>
  ['original', 'dubbed', 'background'].filter((name) => audio(name) && !audio(name).muted);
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

it('remembers Tracks, takes over listening and gives it back', async () => {
  const { master, unmount, model } = setup();
  fireEvent.click(tracks());
  expect(audio('dubbed').getAttribute('src')).toContain(
    '/dub/download-audio/job?lang=es&preserve_bg=false&publication=r1',
  );
  await loadAll();
  expect(gain.value).toBe(0);
  expect(master.muted).toBe(false); // the control keeps showing the user's state
  await act(async () => fireEvent.click(tracks()));
  expect(gain.value).toBe(1);
  expect(document.querySelector('audio')).toBeNull();
  fireEvent.click(tracks());
  unmount();
  render(<DubSegmentTimeline model={model} />);
  expect(tracks().getAttribute('aria-pressed')).toBe('true');
});

it('starts sounding like the preview did, and follows a preview switch', async () => {
  const { model, rerender } = setup();
  fireEvent.click(tracks());
  await loadAll();
  expect(heard()).toEqual(['original', 'background']);
  const dub = { ...model, preview: 'es' } as DubPageModel;
  await act(async () => rerender(<DubSegmentTimeline model={dub} />));
  expect(heard()).toEqual(['dubbed', 'background']);
  await act(async () => fireEvent.click(mute('background')));
  await act(async () => rerender(<DubSegmentTimeline model={model} />));
  expect(heard()).toEqual(['dubbed']); // the user's mix stays theirs
});

it('leaves the background out for a dub previewed without it', async () => {
  const base = setup();
  const session = { ...base.model.session, exportOptions: { preserveBg: false } };
  cleanup();
  setup({ preview: 'es', session });
  fireEvent.click(tracks());
  await loadAll();
  expect(heard()).toEqual(['dubbed']);
});

it('keeps a background boosted over 100% as loud as the preview had it', async () => {
  const gains = new Map<HTMLMediaElement, { value: number }>();
  let last = { value: 1 };
  vi.stubGlobal(
    'AudioContext',
    class extends FakeAudioContext {
      createGain = () => ({ gain: (last = { value: 1 }), connect: () => {} });
      createMediaElementSource = (media?: HTMLMediaElement) => {
        gains.set(media!, last);
        return { connect: () => {} };
      };
    },
  );
  vi.resetModules();
  const { DubSegmentTimeline: Fresh } = await import('./dub-segment-timeline');
  const base = setup();
  cleanup();
  const at = (bedLevel: number) =>
    ({
      ...base.model,
      preview: 'es',
      session: { ...base.model.session, exportOptions: { preserveBg: true, bedLevel } },
    }) as DubPageModel;
  const view = render(<Fresh model={at(250)} />);
  fireEvent.click(tracks());
  await loadAll();
  const player = audio('background');
  await vi.waitFor(() => expect(gains.get(player)?.value).toBe(2.5));
  expect(player.volume).toBe(1);
  await act(async () => view.rerender(<Fresh model={at(50)} />));
  expect([gains.get(player)!.value, player.volume]).toEqual([1, 0.5]);
});

it('silences every lane with the preview mute, and never changes that mute', async () => {
  const { master } = setup();
  master.muted = true; // muted before Tracks
  fireEvent.click(tracks());
  await loadAll();
  expect(heard()).toEqual([]);
  expect(master.muted).toBe(true);
  master.muted = false;
  await act(async () => void fireEvent(master, new Event('volumechange')));
  expect(master.muted).toBe(false);
  expect(heard()).toEqual(['original', 'background']);
  master.muted = true;
  await act(async () => void fireEvent(master, new Event('volumechange')));
  expect([master.muted, heard().length]).toEqual([true, 0]);
  await act(async () => fireEvent.click(tracks()));
  expect([master.muted, gain.value]).toEqual([true, 1]);
});

it('waits for every lane before taking over', async () => {
  const play = vi.mocked(HTMLMediaElement.prototype.play);
  const { master } = setup();
  Object.defineProperty(master, 'paused', { configurable: true, value: false });
  fireEvent.click(tracks());
  await load('original');
  await load('dubbed');
  expect(gain.value).toBe(1);
  expect(play).not.toHaveBeenCalled();
  await load('background');
  expect(gain.value).toBe(0);
  expect(play).toHaveBeenCalled();
});

it('keeps the preview when a lane it needs fails, and says so', async () => {
  setup();
  fireEvent.click(tracks());
  await load('original');
  await load('dubbed');
  await fail('background');
  expect(gain.value).toBe(1);
  expect(screen.getByText('dubTracks.preview_plays')).toBeTruthy();
  expect(lane('background').textContent).toContain('dubTracks.no_background');
  expect((mute('original') as HTMLButtonElement).disabled).toBe(true); // part of the preview
  expect((mute('dubbed') as HTMLButtonElement).disabled).toBe(false);
  await act(async () => fireEvent.click(mute('dubbed')));
  expect(audio('dubbed').muted).toBe(false); // added over the preview
  expect(gain.value).toBe(1);
});

it('mutes and solos for listening, and keeps lanes on the preview clock', async () => {
  const { master } = setup();
  fireEvent.click(tracks());
  await loadAll();
  await act(async () => fireEvent.click(mute('dubbed')));
  expect(heard()).toEqual(['original', 'dubbed', 'background']);
  await act(async () => fireEvent.click(solo('background')));
  expect(heard()).toEqual(['background']);
  master.currentTime = 6;
  await act(async () => void fireEvent(master, new Event('seeked')));
  expect(audio('dubbed').currentTime).toBe(6);
  master.playbackRate = 2;
  await act(async () => void fireEvent(master, new Event('ratechange')));
  expect(audio('original').playbackRate).toBe(2);
  expect(screen.getByText('dubTracks.listen_only')).toBeTruthy();
});

it('shows a lane without audio as empty, with its reason', async () => {
  setup({ previewTracks: [] });
  fireEvent.click(tracks());
  expect(audio('dubbed')).toBeNull();
  expect(lane('dubbed').textContent).toContain('dubTracks.no_dub');
  await fail('original');
  expect(lane('original').textContent).toContain('dubTracks.no_voice');
  expect((mute('original') as HTMLButtonElement).disabled).toBe(true);
});

it('does not overlay a retimed dub on the source timeline', async () => {
  setup();
  fireEvent.click(tracks());
  await loadAll(14);
  expect(lane('dubbed').dataset.status).toBe('timing');
  expect(lane('original').dataset.status).toBe('ready');
  cleanup();
  setup({ preview: 'es' });
  await loadAll(14); // Tracks was remembered
  expect(lane('dubbed').dataset.status).toBe('ready');
  expect(lane('original').dataset.status).toBe('timing');
});

it('selects the line of a clip and plays it with the existing range action', async () => {
  const { select } = setup();
  fireEvent.click(tracks());
  await load('dubbed');
  const list = screen.getByRole('listbox', { name: 'dubTracks.dubbed' });
  const clips = () => [...list.querySelectorAll<HTMLElement>('[data-lane-clip]')];
  fireEvent.click(clips()[1]);
  expect(select).toHaveBeenLastCalledWith('s1');
  fireEvent.keyDown(clips()[1], { key: 'ArrowLeft' });
  expect(select).toHaveBeenLastCalledWith('s0');
  fireEvent.keyDown(clips()[0], { key: 'Enter' });
  expect(requestPlaybackRange).toHaveBeenCalledWith('dub-job', 0, 4, 'original', '/dub/media/job');
});

it('stays light with hundreds of lines', async () => {
  setup({}, 900);
  fireEvent.click(tracks());
  await load('dubbed');
  const list = screen.getByRole('listbox', { name: 'dubTracks.dubbed' });
  expect(list.querySelectorAll('[data-lane-clip]').length).toBeLessThan(3);
  expect(list.querySelector('path')!.getAttribute('d')!.split('M').length - 1).toBe(900);
});

it('never routes a preview it could leave silent', async () => {
  const route = vi.fn(() => ({ connect: () => {} }));
  vi.stubGlobal(
    'AudioContext',
    class extends FakeAudioContext {
      createMediaElementSource = route;
    },
  );
  const media = document.createElement('video');
  media.setAttribute('src', 'https://elsewhere.example/dub/media/job');
  vi.resetModules();
  const { silencePreview } = await import('./preview-silencer');
  expect(await silencePreview(media)).toBeNull();
  vi.stubGlobal(
    'AudioContext',
    class extends FakeAudioContext {
      state = 'suspended';
      createMediaElementSource = route;
    },
  );
  vi.resetModules();
  const fresh = await import('./preview-silencer');
  media.setAttribute('src', '/dub/media/job');
  expect(await fresh.silencePreview(media)).toBeNull();
  expect(route).not.toHaveBeenCalled();
});

it('stays silent until the last one holding the preview lets go', async () => {
  vi.resetModules();
  const { silencePreview } = await import('./preview-silencer');
  const media = document.createElement('video');
  const first = await silencePreview(media);
  const second = await silencePreview(media);
  first!(); // a cancelled request released late
  first!();
  expect(gain.value).toBe(0);
  second!();
  expect(gain.value).toBe(1);
});

it('still plays the other voice over a preview it cannot silence', async () => {
  vi.stubGlobal('AudioContext', undefined);
  vi.resetModules();
  const { DubSegmentTimeline: Fresh } = await import('./dub-segment-timeline');
  const base = setup();
  cleanup();
  const master = base.master;
  Object.defineProperty(master, 'paused', { configurable: true, value: false });
  render(<Fresh model={base.model} />);
  fireEvent.click(tracks());
  await loadAll();
  const played = vi.mocked(HTMLMediaElement.prototype.play).mock.contexts;
  expect(audio('dubbed').muted).toBe(true); // the preview is the sound
  await act(async () => fireEvent.click(mute('dubbed')));
  expect(new Set(played)).toEqual(new Set([audio('dubbed')])); // never what the preview has
  expect(audio('dubbed').muted).toBe(false);
});

it('keeps the newest background level when it changes during setup', async () => {
  const waiting: (() => void)[] = [];
  vi.stubGlobal(
    'AudioContext',
    class extends FakeAudioContext {
      resume = () => new Promise<void>((resolve) => waiting.push(resolve));
    },
  );
  vi.resetModules();
  const { boostMedia } = await import('./preview-silencer');
  const media = document.createElement('audio');
  const settle = async () => {
    waiting.splice(0).forEach((resume) => resume());
    await new Promise((resolve) => setTimeout(resolve));
  };
  boostMedia(media, 3);
  await settle(); // the graph exists, but its second resume is still pending
  expect(waiting.length).toBe(1);
  boostMedia(media, 2);
  await settle();
  expect(gain.value).toBe(2);
  boostMedia(media, 1);
  expect(gain.value).toBe(1);
});
