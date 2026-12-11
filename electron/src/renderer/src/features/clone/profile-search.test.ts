import { expect, it } from 'vitest';
import type { Profile } from '@/lib/api/types';
import { profileMatchesQuery } from './profile-search';

const profile = {
  name: 'Scarlet',
  description: 'Warm narrator, French, studio mic',
  instruct: 'female',
  ref_text: 'hello there',
} as Profile;

it('finds a saved voice by its description (#4701)', () => {
  expect(profileMatchesQuery(profile, '  studio MIC ')).toBe(true);
});

it('still searches name, style and transcript, and matches everything when empty', () => {
  expect(profileMatchesQuery(profile, 'scar')).toBe(true);
  expect(profileMatchesQuery(profile, 'female')).toBe(true);
  expect(profileMatchesQuery(profile, 'hello')).toBe(true);
  expect(profileMatchesQuery(profile, '')).toBe(true);
  expect(profileMatchesQuery({ ...profile, description: null }, 'narrator')).toBe(false);
});
