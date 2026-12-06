import { expect, it } from 'vitest';
import { cueFit } from './cue-fit';

it('reads a measured fit first, then the estimate', () => {
  expect(cueFit({})).toBeNull();
  expect(
    cueFit({ plan: { status: 'impossible', est_dur_s: 3, available_s: 2, est_overrun_s: 1 } }),
  ).toEqual({ tone: 'over', overrun: 1 });
  expect(
    cueFit({ plan: { status: 'tight', est_dur_s: 2, available_s: 2, est_overrun_s: 0 } })?.tone,
  ).toBe('tight');
  expect(
    cueFit({
      fit_status: { status: 'fits' },
      plan: { status: 'impossible', est_dur_s: 3, available_s: 2, est_overrun_s: 1 },
    })?.tone,
  ).toBe('fits');
  expect(cueFit({ fit_status: { status: 'overflows', overflow_s: 0.4 } })).toEqual({
    tone: 'over',
    overrun: 0.4,
  });
  expect(cueFit({ fit_status: { status: 'video_stretched' } })?.tone).toBe('tight');
});
