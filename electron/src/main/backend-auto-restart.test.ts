import { expect, it } from 'vitest';
import {
  AUTO_RESTART_DELAYS_MS,
  AUTO_RESTART_WINDOW_MS,
  AutoRestartBudget,
} from './backend-auto-restart';

it('backs off through the schedule, then stops at the crash-loop limit', () => {
  const budget = new AutoRestartBudget();
  const waits = AUTO_RESTART_DELAYS_MS.map((_, index) => budget.next(index * 1000));
  expect(waits).toEqual([...AUTO_RESTART_DELAYS_MS]);
  expect(budget.next(10_000)).toBeNull();
});

it('forgets restarts once they leave the crash window', () => {
  const budget = new AutoRestartBudget();
  for (let i = 0; i < AUTO_RESTART_DELAYS_MS.length; i++) budget.next(0);
  expect(budget.next(AUTO_RESTART_WINDOW_MS)).toBe(AUTO_RESTART_DELAYS_MS[0]);
});
