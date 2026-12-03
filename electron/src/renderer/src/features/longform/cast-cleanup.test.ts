import { expect, it } from 'vitest';
import { mergePronounCast, pronounCast } from './cast-cleanup';

const cast = [
  { id: 'narrator', name: 'Narrator', profileId: null },
  { id: 'jan', name: 'Jan', profileId: 'p1' },
  { id: 'she', name: 'She', profileId: 'p2' },
  { id: 'i', name: 'I', profileId: 'p3' },
  { id: 'our', name: 'Our', profileId: null },
];

it('finds cast members named by a pronoun, never the narrator', () => {
  expect(pronounCast(cast).map((m) => m.id)).toEqual(['she', 'i', 'our']);
});

it('gives pronoun lines to the last named speaker, first person to the narrator', () => {
  const line = (id: string, character?: string, profileId: string | null = null) => ({
    id,
    text: id,
    character,
    profileId,
  });
  const fixed = mergePronounCast({
    cast,
    lines: [
      line('a', 'she'),
      line('b', 'jan'),
      line('c', 'narrator'),
      line('d', 'she', 'p9'),
      line('e', 'i'),
      line('f', 'our'),
    ],
  });
  expect(fixed?.cast.map((m) => m.id)).toEqual(['narrator', 'jan']);
  expect(fixed?.lines.map((l) => [l.id, l.character, l.profileId])).toEqual([
    ['a', 'narrator', null],
    ['b', 'jan', null],
    ['c', 'narrator', null],
    ['d', 'jan', 'p9'],
    ['e', 'narrator', null],
    ['f', 'narrator', null],
  ]);
  expect(mergePronounCast({ cast: fixed!.cast, lines: fixed!.lines })).toBeNull();
});

it('reassigns a chapter marker that names a pronoun member, without it counting as a speaker', () => {
  const fixed = mergePronounCast({
    cast,
    lines: [
      { id: 'a', text: 'Hello.', character: 'jan', profileId: null },
      { id: 'b', text: '# Chapter 1', character: 'she', profileId: null },
      { id: 'c', text: 'Hi.', character: 'she', profileId: null },
    ],
  });
  expect(fixed?.lines.map((l) => l.character)).toEqual(['jan', 'jan', 'jan']);
});
