import { expect, it, vi } from 'vitest';
import {
  defaultMix,
  lanesReplacePreview,
  followPlayer,
  laneAudible,
  renderedClips,
  retimed,
  toggleLane,
  type LaneClip,
  type LaneStatus,
} from './dub-lanes';

const ready: Record<'original' | 'dubbed' | 'background', LaneStatus> = {
  original: 'ready',
  dubbed: 'ready',
  background: 'ready',
};

it('routes mute and solo, and ignores a solo with nothing to play', () => {
  const soloed = toggleLane({ muted: [], solo: [] }, 'solo', 'dubbed');
  expect(laneAudible(soloed, 'dubbed', ready)).toBe(true);
  expect(laneAudible(soloed, 'original', ready)).toBe(false);
  expect(laneAudible(soloed, 'original', { ...ready, dubbed: 'missing' })).toBe(true);
  const muted = toggleLane(soloed, 'muted', 'dubbed');
  expect(laneAudible(muted, 'dubbed', ready)).toBe(false);
  expect(toggleLane(muted, 'muted', 'dubbed').muted).toEqual([]);
});

it('treats only a different length as a different timeline', () => {
  expect(retimed(60.2, 60)).toBe(false);
  expect(retimed(72, 60)).toBe(true);
  expect(retimed(0, 60)).toBe(false);
});

function player(patch: Partial<Record<string, unknown>> = {}) {
  const media = {
    currentTime: 0,
    duration: 100,
    paused: true,
    ended: false,
    seeking: false,
    volume: 1,
    muted: false,
    playbackRate: 1,
    play: vi.fn(() => {
      media.paused = false;
      return Promise.resolve();
    }),
    pause: vi.fn(() => {
      media.paused = true;
    }),
    ...patch,
  };
  return media as typeof media & HTMLMediaElement;
}

it('follows the preview through play, seek, rate, volume and pause', () => {
  const master = player({ currentTime: 12, paused: false, playbackRate: 1.5, volume: 0.4 });
  const lane = player();
  followPlayer(master, lane, { playable: true, audible: true });
  expect([lane.currentTime, lane.playbackRate, lane.volume, lane.paused]).toEqual([
    12,
    1.5,
    0.4,
    false,
  ]);
  lane.currentTime = 12.05; // ordinary drift is left alone
  followPlayer(master, lane, { playable: true, audible: true });
  expect(lane.currentTime).toBe(12.05);
  followPlayer(master, lane, { playable: true, audible: true, seek: true });
  expect(lane.currentTime).toBe(12);
  Object.assign(master, { paused: true, currentTime: 40 });
  followPlayer(master, lane, { playable: true, audible: false });
  expect([lane.currentTime, lane.muted, lane.paused]).toEqual([40, true, true]);
});

it('stops at the end of a shorter lane and never plays an unusable one', () => {
  const master = player({ currentTime: 80, paused: false });
  const short = player({ duration: 50 });
  followPlayer(master, short, { playable: true, audible: true });
  expect([short.currentTime, short.play.mock.calls.length]).toEqual([50, 0]);
  const unusable = player({ paused: false });
  followPlayer(master, unusable, { playable: false, audible: false });
  expect([unusable.paused, unusable.currentTime]).toEqual([true, 0]);
});

it('gives elements only to usable clips on screen in a long project', () => {
  const clips: LaneClip[] = Array.from({ length: 900 }, (_, i) => ({
    id: `c${i}`,
    index: i,
    start: i * 4,
    end: i * 4 + 3,
  }));
  // Whole hour on 1000 px: every clip is under 6 px, so only the kept one.
  expect(
    renderedClips(clips, { from: 0, to: 3600, secondsPerPixel: 3.6 }, ['c5']).map((c) => c.id),
  ).toEqual(['c5']);
  const zoomed = renderedClips(clips, { from: 400, to: 480, secondsPerPixel: 0.08 }, ['c5']);
  expect(zoomed.length).toBeLessThan(30);
  expect(zoomed[0].id).toBe('c5');
});

it('starts from what the preview contains', () => {
  expect(defaultMix(false, true).muted).toEqual(['dubbed']);
  expect(defaultMix(true, true).muted).toEqual(['original']);
  expect(defaultMix(true, false).muted).toEqual(['original', 'background']);
});

it('replaces the preview only when every wanted lane is there', () => {
  const mix = defaultMix(true, true);
  expect(lanesReplacePreview(mix, { ...ready, background: 'loading' })).toBe('loading');
  expect(lanesReplacePreview(mix, ready)).toBe('replace');
  expect(lanesReplacePreview(mix, { ...ready, original: 'missing' })).toBe('replace');
  expect(lanesReplacePreview(mix, { ...ready, background: 'missing' })).toBe('keep');
  expect(
    lanesReplacePreview(toggleLane(mix, 'solo', 'dubbed'), { ...ready, background: 'missing' }),
  ).toBe('replace');
});

it('lets the preview mute and volume rule the lanes', () => {
  const master = player({ muted: true, volume: 0.5 });
  const lane = player();
  followPlayer(master, lane, { playable: true, audible: true, gain: 0.5 });
  expect([lane.muted, lane.volume, master.muted]).toEqual([true, 0.25, true]);
});
