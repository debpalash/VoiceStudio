import { describe, it, expect } from 'vitest';
import {
  parseScript,
  normalizeSpeaker,
  parseTaggedScript,
  hasSpeakerTags,
  pronounReference,
} from './parseScript';

const L = '“'; // “
const R = '”'; // ”

describe('normalizeSpeaker', () => {
  it('drops a leading "the", trims punctuation, title-cases', () => {
    expect(normalizeSpeaker('the fox')).toBe('Fox');
    expect(normalizeSpeaker('OWL,')).toBe('Owl');
    expect(normalizeSpeaker('  red riding hood ')).toBe('Red Riding Hood');
    expect(normalizeSpeaker('')).toBe('Narrator');
  });
});

describe('parseScript — screenplay', () => {
  it('parses NAME: dialogue lines', () => {
    const r = parseScript('FOX: Where are we going?\nOWL: Somewhere safe.');
    expect(r).toEqual([
      { speaker: 'Fox', text: 'Where are we going?' },
      { speaker: 'Owl', text: 'Somewhere safe.' },
    ]);
  });
  it('does not treat a URL as a speaker', () => {
    const r = parseScript('See https://example.com for details.');
    expect(r).toEqual([{ speaker: 'Narrator', text: 'See https://example.com for details.' }]);
  });
});

it('auto-casts tagged and screenplay dialogue with lone CR line endings', () => {
  const expected = [
    { speaker: 'Alice', text: 'Hello.' },
    { speaker: 'Bob', text: 'Hi!' },
  ];
  const tagged = '[Alice] Hello.\r[Bob] Hi!';
  expect(hasSpeakerTags(tagged)).toBe(true);
  expect(parseTaggedScript(tagged)).toEqual(expected);
  expect(parseScript(tagged)).toEqual(expected);
  expect(parseScript('ALICE: Hello.\rBOB: Hi!')).toEqual(expected);
});

describe('parseScript — prose', () => {
  it('attributes a quote from a leading dialogue tag', () => {
    const r = parseScript('The fox asked, "Where are we going?"');
    expect(r.some((s) => s.speaker === 'Fox' && s.text === 'Where are we going?')).toBe(true);
  });
  it('attributes a quote from a trailing dialogue tag', () => {
    const r = parseScript('"Run!" shouted Milo.');
    expect(r.some((s) => s.speaker === 'Milo' && s.text === 'Run!')).toBe(true);
  });
  it('handles curly quotes + "said the owl"', () => {
    const r = parseScript(`${L}Somewhere safe,${R} said the owl.`);
    expect(r.some((s) => s.speaker === 'Owl' && s.text.startsWith('Somewhere safe'))).toBe(true);
  });
  it('pure narration → Narrator', () => {
    const r = parseScript('It was a dark and stormy night.');
    expect(r).toEqual([{ speaker: 'Narrator', text: 'It was a dark and stormy night.' }]);
  });
  it('unattributed quote falls back to Narrator', () => {
    const r = parseScript('A sign read "Keep Out".');
    expect(r.some((s) => s.text === 'Keep Out')).toBe(true);
    // no name nearby → narrator
    expect(r.find((s) => s.text === 'Keep Out').speaker).toBe('Narrator');
  });
  it('returns [] for empty input', () => {
    expect(parseScript('')).toEqual([]);
    expect(parseScript('   ')).toEqual([]);
  });
});

describe('parseTaggedScript — [Name] tagged scripts (#487)', () => {
  it('parses [Name] dialogue lines', () => {
    const r = parseTaggedScript('[Alice] Hello there.\n[Bob] Hi, Alice!');
    expect(r).toEqual([
      { speaker: 'Alice', text: 'Hello there.' },
      { speaker: 'Bob', text: 'Hi, Alice!' },
    ]);
  });

  it('joins multi-line dialogue under one tag until the next tag', () => {
    const r = parseTaggedScript('[Alice] First line.\nStill Alice.\n[Bob] Now Bob.');
    expect(r).toEqual([
      { speaker: 'Alice', text: 'First line.\nStill Alice.' },
      { speaker: 'Bob', text: 'Now Bob.' },
    ]);
  });

  it('attributes prose before the first tag to the Narrator', () => {
    const r = parseTaggedScript('Intro narration.\n[Alice] My line.');
    expect(r).toEqual([
      { speaker: 'Narrator', text: 'Intro narration.' },
      { speaker: 'Alice', text: 'My line.' },
    ]);
  });

  it('normalizes tag names and supports a tag on its own line', () => {
    const r = parseTaggedScript('[the FOX]\nWhere are we going?');
    expect(r).toEqual([{ speaker: 'Fox', text: 'Where are we going?' }]);
  });

  it('does NOT treat inline markers as speakers', () => {
    // [pause]/[voice:…]/[fast] are synthesis markers, not character tags — they
    // stay inside the (Narrator) text, never become a cast member.
    const r = parseTaggedScript('[Alice] Wait [pause 500ms] for it [voice:default].');
    expect(r).toEqual([{ speaker: 'Alice', text: 'Wait [pause 500ms] for it [voice:default].' }]);
    expect(hasSpeakerTags('Just narration [pause] here.\n[voice:x] more')).toBe(false);
  });

  it('hasSpeakerTags detects only real speaker tags', () => {
    expect(hasSpeakerTags('[Alice] hi')).toBe(true);
    expect(hasSpeakerTags('FOX: hi')).toBe(false);
    expect(hasSpeakerTags('plain prose')).toBe(false);
    expect(hasSpeakerTags('[fast] zoom [/fast]')).toBe(false);
  });

  it('parseScript auto-routes tagged scripts so autoCast just works', () => {
    const r = parseScript('[Alice] Hello.\n[Bob] Hi!');
    expect(r).toEqual([
      { speaker: 'Alice', text: 'Hello.' },
      { speaker: 'Bob', text: 'Hi!' },
    ]);
  });
});

describe('parseScript — labels that are not speakers', () => {
  it('keeps one-off "Phrase: text" notes with the Narrator', () => {
    const r = parseScript(
      [
        'Smaller install: removed unused leftover images.',
        'Idle polling is relaxed: the backend health probe slows when steady.',
        'Projects grid view stays smooth with thousands of items.',
      ].join('\n'),
    );
    expect(new Set(r.map((s) => s.speaker))).toEqual(new Set(['Narrator']));
    expect(r[0].text).toBe('Smaller install: removed unused leftover images.');
  });
  it('still casts recurring and name-like labels', () => {
    expect(parseScript('Note: one.\nNote: two.').map((s) => s.speaker)).toEqual(['Note', 'Note']);
    expect(parseScript('Alice: Hello.\nBob: Hi!').map((s) => s.speaker)).toEqual(['Alice', 'Bob']);
  });
});

describe('parseScript — names beyond ASCII letters', () => {
  const cast = (text) =>
    parseScript(text)
      .map((s) => s.speaker)
      .filter((name) => name !== 'Narrator');

  it.each([
    ['Ren\u00e9e said, "Come in."', 'Ren\u00e9e'],
    ['The guard asked Zo\u00eb, "Who is it?"', 'Zo\u00eb'],
    ['"Come in," said Zoe\u0308.', 'Zoe\u0308'],
    ['"Come in," \u00c9lodie said.', '\u00c9lodie'],
    ['"Come in," said O\u2019Brien.', 'O\u2019brien'],
  ])('keeps the whole name in %s', (text, name) => {
    expect(cast(text)).toEqual([name]);
  });
  it('casts screenplay labels with accents, curly apostrophes and other scripts', () => {
    expect(parseScript('JOS\u00c9: Hello.\nMRS. O\u2019BRIEN: Hi.')).toEqual([
      { speaker: 'Jos\u00e9', text: 'Hello.' },
      { speaker: 'Mrs. O\u2019brien', text: 'Hi.' },
    ]);
    // Cyrillic, then Chinese, which has no capitals.
    expect(cast('\u0418\u0432\u0430\u043d: a\n\u0410\u043d\u043d\u0430: b')).toEqual([
      '\u0418\u0432\u0430\u043d',
      '\u0410\u043d\u043d\u0430',
    ]);
    expect(cast('\u674e\u96f7: a\n\u97e9\u6885: b')).toEqual(['\u674e\u96f7', '\u97e9\u6885']);
  });
  it('keeps a one-off accented note with the Narrator', () => {
    expect(cast('\u00dcbrigens: eins.\nNur Text.\nNoch mehr Text.')).toEqual([]);
  });
  it.each([`'Alice' said, "Hello."`, `-Alice said, "Hello."`, `\u2019Alice said , "Hello."`])(
    'finds a name after opening punctuation in %s',
    (text) => {
      expect(cast(text)).toEqual(['Alice']);
    },
  );
  it.each([
    ['unspaced letters', '\u674e'.repeat(50_000)],
    ['hyphenated letters', '\u674e-'.repeat(25_000)],
    ['repeated dashes', '\u674e--'.repeat(20_000)],
    ['dashes and apostrophes', `${"a-'\u2019".repeat(15_000)}${'-'.repeat(80_000)}`],
    ['spaces after a verb', `\u674e said ${' '.repeat(50_000)}x y`],
    ['spaces after a name', `said \u674e${' '.repeat(50_000)}x y`],
  ])('scans a long run of %s before a quote in linear time', (_, before) => {
    const started = performance.now();
    expect(cast(`${before} "Hi."`)).toEqual([]);
    expect(performance.now() - started).toBeLessThan(2_000);
  });
});

describe('parseScript — pronoun attributions', () => {
  it('gives "she said" to the last named speaker, never a cast member called She', () => {
    const r = parseScript(
      [
        '"Sit down," Jan said.',
        '"Very good, thank you," she continued.',
        '"Dude," said Donny.',
        '"Really?" he asked.',
        '"Fine," I said.',
      ].join('\n'),
    );
    const quotes = r.filter((s) => s.speaker !== 'Narrator' || s.text === 'Fine,');
    expect(quotes.map((s) => [s.speaker, s.text])).toEqual([
      ['Jan', 'Sit down,'],
      ['Jan', 'Very good, thank you,'],
      ['Donny', 'Dude,'],
      ['Donny', 'Really?'],
      ['Narrator', 'Fine,'],
    ]);
  });
  it('leaves a pronoun quote with the Narrator before anyone is named', () => {
    expect(parseScript('"Hello," she said.')[0]).toEqual({ speaker: 'Narrator', text: 'Hello,' });
  });
});

describe('parseScript — mixed screenplay and prose', () => {
  it('lets a pronoun refer to the last screenplay speaker', () => {
    const r = parseScript('"Hello," Alice said.\nBOB: Hi.\n"Goodbye," he said.');
    expect(r.filter((s) => s.speaker !== 'Narrator').map((s) => s.speaker)).toEqual([
      'Alice',
      'Bob',
      'Bob',
    ]);
  });

  it('never lets an explicit NARRATOR line take the pronoun referent', () => {
    const r = parseScript(
      ['"Hello," Alice said.', 'NARRATOR: The door creaked.', '"Who is it?" she asked.'].join('\n'),
    );
    expect(r.some((s) => s.speaker === 'Narrator' && s.text === 'The door creaked.')).toBe(true);
    expect(r.filter((s) => s.speaker !== 'Narrator').map((s) => s.speaker)).toEqual([
      'Alice',
      'Alice',
    ]);
  });
});

describe('parseScript — determiners and possessives', () => {
  it('names the noun after "our" / "her" instead of casting the determiner', () => {
    const r = parseScript('"Welcome," said our host.\n"Thanks," her mother replied.');
    expect(r.filter((s) => s.speaker !== 'Narrator').map((s) => s.speaker)).toEqual([
      'Host',
      'Mother',
    ]);
  });
  it('classifies pronoun speaker names', () => {
    expect(['I', 'Our', 'she', 'Their', 'Jan'].map(pronounReference)).toEqual([
      'first',
      'first',
      'other',
      'other',
      null,
    ]);
  });
});
