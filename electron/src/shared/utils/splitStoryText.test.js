import { describe, it, expect } from 'vitest';
import { sentenceEnd } from './sentenceEnd';
import {
  DEFAULT_SPLIT_MAX,
  DEFAULT_SPLIT_MODE,
  SPLIT_MODES,
  splitStoryText,
} from './splitStoryText';

describe('splitStoryText', () => {
  it('exposes the preset table', () => {
    expect(SPLIT_MODES).toEqual(['sentences', 'paragraphs', 'chapters']);
    expect(DEFAULT_SPLIT_MODE).toBe('paragraphs');
    expect(DEFAULT_SPLIT_MAX).toEqual({ sentences: 180, paragraphs: 500, chapters: 500 });
  });

  it('treats a bare "#" or "##" line as body text', () => {
    expect(splitStoryText('#\n## Sub\n\nafter', 'paragraphs')).toEqual(['#\n## Sub', 'after']);
  });

  it('handles lone CR line ends and unknown modes like sentences', () => {
    expect(splitStoryText('# T\rBody.', 'chapters')).toEqual(['# T', 'Body.']);
    expect(splitStoryText('One. Two.', 'whatever')).toEqual(['One. Two.']);
  });
});

describe('sentence preset', () => {
  const opening = 'The rain kept falling on the old roof all night long.';
  const ending = 'and nobody in the whole house said another word about it';
  const split = (text, max) => splitStoryText(text, 'sentences', max);

  // `tail` holds a mark that looks like the end of a sentence; the cap falls just after it.
  it.each([
    ['a decimal', 'They moved to version 2.', `5 ${ending}`],
    ['a price', 'Each of them paid 12.', `50 ${ending}`],
    ['a file name', 'She only forgot report.', `pdf ${ending}`],
    ['a file name in capitals', 'She only forgot REPORT.', `PDF ${ending}`],
    ['a web address', 'It was on www.', `example.com ${ending}`],
    ['an English title', 'Then came Dr.', ` Smith ${ending}`],
    ['a title in capitals', 'THEN CAME MR.', ` SMITH ${ending}`],
    ['a Spanish title', 'Entonces vino la Sra.', ` García ${ending}`],
    ['a French title', 'Puis vint Mme.', ` Dupont ${ending}`],
    ['initials', 'Then came J.', ` K. Rowling ${ending}`],
    ['the last initial', 'Then came J. K.', ` Rowling ${ending}`],
    ['a dotted abbreviation', 'They had fruit, e.g.', ` apples ${ending}`],
    ['a spaced ellipsis', 'She stopped and wondered . . .', ` what he meant ${ending}`],
    ['a French quote before a comma', '« Non !', ` », cria-t-il ${ending}`],
    ['a French quote', '« Nous partirons demain.', ` » ${ending}`],
    ['a French quote at the very end', '« Nous partirons demain.', ' »'],
    ['quoted initials', 'Then came "J. K.', ` Rowling" ${ending}`],
    ['a line of dialogue with a dash', '— Уходи!', ` — крикнул он ${ending}`],
    ['a quoted question', '“Where were you?”', ` she asked, ${ending}`],
  ])('does not cut inside %s', (_, tail, rest) => {
    const text = `${opening} ${tail}${rest}`;
    const lines = split(text, opening.length + 1 + tail.length);
    expect(lines[0]).toBe(opening);
    expect(lines[1].startsWith(tail)).toBe(true);
    expect(lines.join(' ')).toBe(text);
  });

  it.each([
    ['straight quotes', '"We should have left."'],
    ['curly quotes', '“We should have left.”'],
    ['German quotes', '„Wir hätten gehen sollen.“'],
    ['French quotes', '« Nous aurions dû partir. »'],
    ['a bracket', '(We should have left.)'],
    ['a run of marks', 'We should have left?!'],
    ['an ellipsis', 'We should have left...'],
  ])('keeps the closing marks of %s with their sentence', (_, sentence) => {
    const text = `${opening} ${sentence} She did not answer him at all that night.`;
    expect(split(text, opening.length + sentence.length + 9)).toEqual([
      `${opening} ${sentence}`,
      'She did not answer him at all that night.',
    ]);
  });

  it('cuts after a title rather than inside the only word after it', () => {
    const first = 'Oberstaatsanwalt-Dr.';
    const name = 'x'.repeat(39);
    expect(split(`${first} ${name}`, 40)).toEqual([first, name]);
  });

  it('keeps Chinese and Japanese closing quotes, and opens the next line with a new quote', () => {
    const first = '\u96e8'.repeat(30);
    expect(split(`${first}\u3002\u300d${first}`, 40)).toEqual([`${first}\u3002\u300d`, first]);
    expect(split(`${first}\u3002"${first}"`, 40)).toEqual([`${first}\u3002`, `"${first}"`]);
  });

  it('still cuts where only a doubtful end is left', () => {
    const lower = 'i went home in the rain and sat down.';
    expect(split(`${lower} ${lower}`, 60)).toEqual([lower, lower]);
    // The last one in reach wins, so lines stay as long as the cap allows.
    expect(split('it was late. we ate. we slept. and then the morning came', 40)[0]).toBe(
      'it was late. we ate. we slept.',
    );
    const glued = '\u96e8'.repeat(30);
    expect(split(`${glued}.${glued}`, 40)).toEqual([`${glued}.`, glued]);
    const meAndYou = 'We stayed in the garden, Anna and I.';
    expect(split(`${meAndYou} Then it began to rain.`, 50)[0]).toBe(meAndYou);
  });

  it('does not leave a title alone at the end when a sentence has no better place', () => {
    const text = `${'word '.repeat(7)}for Dr. Smith ${ending}`;
    expect(split(text, 43)[0]).toBe(`${'word '.repeat(7)}for`);
  });

  it('never goes over the cap to reach a closing mark', () => {
    const text = `${'a'.repeat(39)}."" ${'b'.repeat(39)}`;
    for (const line of split(text, 40)) expect(line.length).toBeLessThanOrEqual(40);
  });
});

describe('sentenceEnd', () => {
  const at = (text, mark = '.') => sentenceEnd(text, text.indexOf(mark));

  it.each([
    'Done. Next',
    'Done.',
    'Anna and I. Next',
    "It's Anna's. Next",
    'In 1999. Next',
    'Done. »Next',
  ])('finds a clear end: %s', (text) =>
    expect(at(text)).toEqual({ end: text.indexOf('.') + 1, clear: true }),
  );

  it.each([
    'Done. next',
    'Done. . . Next',
    'Done. — next',
    'Done. -next',
    'Done. », next',
    'Done. ». Next',
    '"J. Next',
    '(J. Next',
    'A-J. Next',
    'Done.Next',
    'README.MD',
    'the earth.2 And',
    'Plan B. Next',
    'He met J. Next',
    'Baker St. She',
    'El Sr. García',
    'قال د. أحمد',
  ])('finds a doubtful end: %s', (text) => {
    expect(at(text)).toEqual({ end: text.indexOf('.') + 1, clear: false });
  });

  it.each(['2.5', 'report.pdf', 'www.example', 'Dr. Smith', 'MR. SMITH', 'Prof. Lee', 'Capt. Lee'])(
    'finds no end: %s',
    (text) => expect(at(text)).toBeNull(),
  );

  it.each(['Mt', 'Gen', 'Rev', 'Gov', 'Sra', 'Dott', 'Mme', 'Mlles', 'Cmdr', 'vs'])(
    'knows the title %s',
    (title) => expect(at(`then ${title}. Lee`)).toBeNull(),
  );

  it.each([...'"\')]}\u00ab\u00bb\u2019\u201c\u201d\u300b\u300d\u300f\u3011\uff09'])(
    'takes the closing mark %s along',
    (closer) => {
      expect(at(`Done.${closer} Next`)).toEqual({ end: 6, clear: true });
      expect(at(`\u96e8\u3002${closer}`, '\u3002')).toEqual({ end: 3, clear: true });
    },
  );

  it('finds one end for a run of marks', () => {
    expect(sentenceEnd('What?! No', 4)).toBeNull();
    expect(sentenceEnd('What?! No', 5)).toEqual({ end: 6, clear: true });
    expect(sentenceEnd('Hi there', 2)).toBeNull();
    expect(sentenceEnd('Yes.)\u0301 No', 3)).toBeNull();
  });

  it('leaves a quote that opens the next Chinese sentence where it is', () => {
    expect(sentenceEnd('\u96e8\u3002"\u96e8"', 1)).toEqual({ end: 2, clear: true });
  });

  it('doubts an end whose closing mark lies past the limit', () => {
    expect(sentenceEnd('\u96e8\u3002\u300d\u96e8', 1, 2)).toEqual({ end: 2, clear: false });
    expect(sentenceEnd('\u96e8\uff01\uff01\u96e8', 1, 2)).toEqual({ end: 2, clear: false });
    expect(sentenceEnd('Done." Next', 4, 5)).toEqual({ end: 5, clear: false });
    expect(sentenceEnd('Done. \u00bb Next', 4, 6)).toEqual({ end: 5, clear: false });
  });
});
