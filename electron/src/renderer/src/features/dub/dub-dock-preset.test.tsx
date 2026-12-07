import { afterEach, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { panelIds, type DockNode } from '@/components/dock/dock-tree';
import { createDockStore } from '@/components/dock/dock-store';
import {
  dubPresetLayout,
  presetForAspect,
  readLayoutChoice,
  saveLayoutChoice,
  useDubDockPreset,
} from './dub-dock-preset';

afterEach(() => {
  document.body.innerHTML = '';
  localStorage.clear();
});

const shape = (node: DockNode): unknown =>
  node.kind === 'panel' ? node.id : { [node.dir]: node.children.map(shape) };

it('reads wide videos as landscape and tall or square ones as portrait', () => {
  expect(presetForAspect(16 / 9)).toBe('landscape');
  expect(presetForAspect(4 / 3)).toBe('landscape');
  expect(presetForAspect(1)).toBe('portrait');
  expect(presetForAspect(9 / 16)).toBe('portrait');
  // Nothing known yet: most videos are wide.
  expect(presetForAspect(undefined)).toBe('landscape');
  expect(presetForAspect(Number.NaN)).toBe('landscape');
});

it('stacks a wide picture over the script and stands a tall one beside it', () => {
  const ids = ['setup', 'cast', 'preview', 'transcript', 'review'];
  expect(shape(dubPresetLayout('landscape', ids))).toEqual({
    row: [{ column: ['cast', 'setup'] }, { column: ['preview', 'transcript'] }, 'review'],
  });
  expect(shape(dubPresetLayout('portrait', ids))).toEqual({
    row: [{ column: ['cast', 'setup'] }, 'preview', { column: ['transcript', 'review'] }],
  });
  // Every preset holds exactly the workspace's panels, whichever it has.
  for (const panels of [ids, ['setup', 'preview', 'transcript']])
    for (const preset of ['landscape', 'portrait'] as const)
      expect(panelIds(dubPresetLayout(preset, panels)).sort()).toEqual([...panels].sort());
});

it('follows a new default until the user arranges their own layout', () => {
  let preset: 'landscape' | 'portrait' = 'landscape';
  const ids = ['setup', 'preview', 'transcript'];
  const dock = createDockStore('test.dock', ids, () => dubPresetLayout(preset, ids));
  preset = 'portrait';
  dock.refresh();
  expect(shape(dock.store.state.layout)).toEqual({
    row: ['setup', 'preview', 'transcript'],
  });
  const mine = dubPresetLayout('landscape', ids);
  dock.update(mine);
  dock.refresh();
  expect(dock.store.state.layout).toBe(mine);
  dock.reset();
  expect(dock.store.state.custom).toBe(false);
});

const video = (width: number, height: number, inPreview = true) => {
  const host = document.createElement('div');
  if (inPreview) host.dataset.dockPanel = 'preview';
  const element = document.createElement('video');
  Object.defineProperty(element, 'videoWidth', { value: width });
  Object.defineProperty(element, 'videoHeight', { value: height });
  host.append(element);
  document.body.append(host);
  return element;
};

it('reports the preset when a video in the Preview panel loads', () => {
  const onPreset = vi.fn();
  renderHook(() => useDubDockPreset(onPreset));
  video(1080, 1920).dispatchEvent(new Event('loadedmetadata'));
  expect(onPreset).toHaveBeenLastCalledWith('portrait');
  video(1920, 1080).dispatchEvent(new Event('loadedmetadata'));
  expect(onPreset).toHaveBeenLastCalledWith('landscape');
  // Videos elsewhere (a demo, a thumbnail) do not move the panels.
  onPreset.mockClear();
  video(1080, 1920, false).dispatchEvent(new Event('loadedmetadata'));
  expect(onPreset).not.toHaveBeenCalled();
});

it('reads a video that loaded before the dock mounted', () => {
  video(720, 1280);
  const onPreset = vi.fn();
  renderHook(() => useDubDockPreset(onPreset));
  expect(onPreset).toHaveBeenCalledWith('portrait');
});

it('draws every Layout menu arrangement with exactly the workspace panels', () => {
  const ids = ['setup', 'cast', 'preview', 'transcript', 'review'];
  expect(shape(dubPresetLayout('script', ids))).toEqual({
    row: [{ column: ['cast', 'setup'] }, 'transcript', { column: ['preview', 'review'] }],
  });
  expect(shape(dubPresetLayout('picture', ids))).toEqual({
    column: [
      { row: [{ column: ['cast', 'setup'] }, 'preview'] },
      { row: ['transcript', 'review'] },
    ],
  });
});

it('remembers a fixed Layout choice and forgets it for Match the video', () => {
  expect(readLayoutChoice()).toBe('auto');
  saveLayoutChoice('script');
  expect(readLayoutChoice()).toBe('script');
  saveLayoutChoice('auto');
  expect(localStorage.getItem('voicestudio.dub-dock.preset')).toBeNull();
  localStorage.setItem('voicestudio.dub-dock.preset', 'sideways');
  expect(readLayoutChoice()).toBe('auto');
});
