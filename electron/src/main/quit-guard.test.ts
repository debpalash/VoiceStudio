import { expect, it, vi } from 'vitest';
import {
  busyForQuit,
  createQuitGuard,
  DEFAULT_QUIT_GUARD_LABELS,
  parseQuitGuardLabels,
} from './quit-guard';

it('quits without asking when the engine is idle', async () => {
  const confirm = vi.fn(async () => false);
  const guard = createQuitGuard({ readBusy: async () => [], confirm });
  await expect(guard()).resolves.toBe(true);
  expect(confirm).not.toHaveBeenCalled();
});

it('asks before stopping running work and honours the answer', async () => {
  const confirm = vi.fn(async () => false);
  const guard = createQuitGuard({ readBusy: async () => ['jobs'], confirm });
  await expect(guard()).resolves.toBe(false);
  confirm.mockResolvedValueOnce(true);
  await expect(guard()).resolves.toBe(true);
  expect(confirm).toHaveBeenCalledTimes(2);
});

it('never traps the user when the engine cannot say what it is doing', async () => {
  const confirm = vi.fn(async () => false);
  const guard = createQuitGuard({ readBusy: async () => null, confirm });
  await expect(guard()).resolves.toBe(true);
  expect(confirm).not.toHaveBeenCalled();
});

it('shares one question between quits requested while it is open', async () => {
  let answer: (quit: boolean) => void = () => {};
  const confirm = vi.fn(() => new Promise<boolean>((resolve) => (answer = resolve)));
  const guard = createQuitGuard({ readBusy: async () => ['batch'], confirm });
  const first = guard();
  const second = guard();
  await vi.waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
  answer(true);
  await expect(Promise.all([first, second])).resolves.toEqual([true, true]);
});

it('accepts only a complete set of translated labels', () => {
  expect(parseQuitGuardLabels(DEFAULT_QUIT_GUARD_LABELS)).toEqual(DEFAULT_QUIT_GUARD_LABELS);
  expect(parseQuitGuardLabels({ ...DEFAULT_QUIT_GUARD_LABELS, quit: '' })).toBeNull();
  expect(parseQuitGuardLabels({ ...DEFAULT_QUIT_GUARD_LABELS, keep: 7 })).toBeNull();
  expect(parseQuitGuardLabels('Quit')).toBeNull();
});

it('counts a generation or transcription still being answered as running work', () => {
  expect(busyForQuit({ busy: [], work_requests: 1 })).toEqual(['requests']);
  expect(busyForQuit({ busy: ['batch'], work_requests: 0 })).toEqual(['batch']);
  // An engine from before the count reports only its registered work.
  expect(busyForQuit({ busy: [] })).toEqual([]);
});
