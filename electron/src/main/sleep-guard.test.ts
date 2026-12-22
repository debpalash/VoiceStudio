import { describe, expect, it, vi } from 'vitest';
import { createSleepGuard, MAX_UNKNOWN_CHECKS } from './sleep-guard';

function setup(answers: (string[] | null)[]) {
  const blocker = { start: vi.fn(() => 7), stop: vi.fn() };
  const readBusy = vi.fn(async () => (answers.length > 1 ? answers.shift()! : answers[0]));
  return { blocker, guard: createSleepGuard({ readBusy, blocker }) };
}

describe('sleep guard', () => {
  it('holds idle sleep off while work runs and lets go when it ends', async () => {
    const { blocker, guard } = setup([['requests'], ['requests', 'jobs'], []]);
    await guard.check();
    await guard.check();
    expect(blocker.start).toHaveBeenCalledOnce();
    expect(blocker.start).toHaveBeenCalledWith('prevent-app-suspension');
    expect(guard.holding).toBe(true);
    await guard.check();
    expect(blocker.stop).toHaveBeenCalledWith(7);
    expect(guard.holding).toBe(false);
  });

  it('never holds while idle', async () => {
    const { blocker, guard } = setup([[]]);
    await guard.check();
    await guard.check();
    expect(blocker.start).not.toHaveBeenCalled();
    expect(blocker.stop).not.toHaveBeenCalled();
  });

  it('keeps the hold through a busy engine that briefly cannot answer', async () => {
    const { blocker, guard } = setup([['requests'], null, null, ['requests']]);
    for (let i = 0; i < 4; i += 1) await guard.check();
    expect(blocker.start).toHaveBeenCalledOnce();
    expect(blocker.stop).not.toHaveBeenCalled();
  });

  it('lets go when the engine stays silent too long', async () => {
    const { blocker, guard } = setup([['requests'], null]);
    for (let i = 0; i <= MAX_UNKNOWN_CHECKS; i += 1) await guard.check();
    expect(blocker.stop).toHaveBeenCalledOnce();
    expect(guard.holding).toBe(false);
  });

  it('treats a failed read as unknown, not as idle', async () => {
    const blocker = { start: vi.fn(() => 1), stop: vi.fn() };
    let fail = false;
    const guard = createSleepGuard({
      blocker,
      readBusy: async () => {
        if (fail) throw new Error('network');
        return ['requests'];
      },
    });
    await guard.check();
    fail = true;
    await guard.check();
    expect(guard.holding).toBe(true);
  });

  it('release on quit drops the hold once', async () => {
    const { blocker, guard } = setup([['requests']]);
    await guard.check();
    guard.release();
    guard.release();
    expect(blocker.stop).toHaveBeenCalledOnce();
  });
});
