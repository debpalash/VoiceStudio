import { expect, it } from 'vitest';
import { formatCompactDuration } from './format-duration';

const t = (key: string, { value }: { value: number } = { value: 0 }) => {
  const suffix = key.endsWith('hours') ? 'h' : key.endsWith('minutes') ? 'm' : 's';
  return `${value}${suffix}`;
};

it('formats compact localized duration parts and rounds to the nearest second', () => {
  expect(formatCompactDuration(t, 127.6)).toBe('2m 8s');
  expect(formatCompactDuration(t, 3727)).toBe('1h 2m 7s');
  expect(formatCompactDuration(t, 0)).toBe('0s');
});
