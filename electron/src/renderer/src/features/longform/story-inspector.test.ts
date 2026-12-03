import { expect, it } from 'vitest';
import { formatClipLength } from './story-inspector';

it('writes a clip length the way the app language does', () => {
  expect(formatClipLength(1.5, 'en')).toBe('1.5s');
  // German writes a decimal comma and its own unit.
  expect(formatClipLength(1.5, 'de')).toMatch(/^1,5\D/);
});
