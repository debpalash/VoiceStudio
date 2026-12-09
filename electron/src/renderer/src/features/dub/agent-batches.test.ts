import { expect, it } from 'vitest';
import { agentBatches, secondsLeft } from './agent-batches';

const lines = (count: number) => Array.from({ length: count }, (_, index) => index);

it('sends a short script whole and a long one in batches', () => {
  expect(agentBatches(lines(20)).map((batch) => batch.length)).toEqual([20]);
  expect(agentBatches(lines(90)).map((batch) => batch.length)).toEqual([20, 20, 20, 20, 10]);
  expect(agentBatches(lines(0))).toEqual([]);
});

it('folds a short tail into the batch before it and keeps every line in order', () => {
  const batches = agentBatches(lines(83));
  expect(batches.map((batch) => batch.length)).toEqual([20, 20, 20, 23]);
  expect(batches.flat()).toEqual(lines(83));
});

it('estimates the time left only once some lines are back', () => {
  expect(secondsLeft(0, 90, 30)).toBeNull();
  expect(secondsLeft(20, 90, 40)).toBe(140);
  expect(secondsLeft(90, 90, 200)).toBeNull();
});
