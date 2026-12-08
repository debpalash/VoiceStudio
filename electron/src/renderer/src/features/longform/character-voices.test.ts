import { expect, it } from 'vitest';
import {
  batchPassages,
  castBatches,
  castToStory,
  clipForAgent,
  mergeFound,
  splitDialogue,
  suggestVoices,
  voiceFit,
  type FoundCharacter,
} from './character-voices';

const STORY = `# One

Mara closed the door. “We should go,” she said, “before dark.”

“And miss this?” Tobias laughed.

They called the dog “the Beast” and it slept on.`;

it('splits a story into chapter titles, narration and one span per quote', () => {
  const spans = splitDialogue(STORY);
  expect(spans.map((span) => [span.kind, span.text])).toEqual([
    ['heading', '# One'],
    ['narration', 'Mara closed the door.'],
    ['quote', '“We should go,”'],
    ['narration', 'she said,'],
    ['quote', '“before dark.”'],
    ['quote', '“And miss this?”'],
    ['narration', 'Tobias laughed.'],
    // A few quoted words inside a sentence are not speech.
    ['narration', 'They called the dog “the Beast” and it slept on.'],
  ]);
  expect(spans.map((span) => span.paragraph)).toEqual([0, 1, 1, 1, 1, 2, 2, 3]);
  // Nothing is reworded: the spans put back together are the text.
  expect(spans.map((span) => span.text).join(' ')).toBe(STORY.replace(/\s+/g, ' '));
});

it('reads other quotation styles, dash dialogue and hard-wrapped lines', () => {
  expect(splitDialogue('«Hola», dijo Ana.').map((s) => s.kind)).toEqual(['quote', 'narration']);
  expect(splitDialogue('„Guten Tag“, sagte er.').map((s) => s.kind)).toEqual([
    'quote',
    'narration',
  ]);
  expect(splitDialogue('「行こう」と彼は言った。')[0]).toMatchObject({
    kind: 'quote',
    text: '「行こう」',
  });
  expect(splitDialogue('"Go on," she said.')[0]).toMatchObject({ kind: 'quote' });
  expect(splitDialogue('— Vamos, dijo Ana.')).toMatchObject([{ kind: 'quote' }]);
  // A quote left open carries on in the next paragraph.
  expect(splitDialogue('He began: “It was late.\n\n“And cold.”').map((s) => s.kind)).toEqual([
    'narration',
    'quote',
    'quote',
  ]);
  // Blank-line paragraphs join their wrapped lines; text without them keeps a line each.
  expect(splitDialogue('one\ntwo\n\nthree')).toHaveLength(2);
  expect(splitDialogue('one\r\ntwo\rthree')).toHaveLength(3);
});

it('batches by quotes and size, and never sends a run with no dialogue', () => {
  const spans = splitDialogue(
    [...Array(10)].map((_, i) => `“Line ${i}.” said someone.`).join('\n\n') +
      '\n\n' +
      'Only narration here.',
  );
  const batches = castBatches(spans, 4);
  expect(batches.map((batch) => batch.quotes)).toEqual([4, 4, 2]);
  expect(batches[0].from).toBe(0);
  expect(batches.at(-1)!.to).toBe(spans.length);
  expect(castBatches(splitDialogue('No dialogue at all.\n\nNone.'))).toEqual([]);
  // A size limit closes a batch early too.
  expect(castBatches(spans, 40, 60).length).toBeGreaterThan(3);
});

it('sends the agent the words around a quote, not a whole long description', () => {
  const long = `Start ${'x'.repeat(2000)} end.`;
  const clipped = clipForAgent({ kind: 'narration', text: long });
  expect(clipped.length).toBeLessThan(500);
  expect(clipped.startsWith('Start')).toBe(true);
  expect(clipped.endsWith('end.')).toBe(true);
  expect(clipForAgent({ kind: 'quote', text: `“${'y'.repeat(900)}”` })).toHaveLength(600);
});

it('gives each batch the lines before it, with their speakers already named', () => {
  const spans = splitDialogue('“One.” said Ana.\n\n“Two.” said Ben.\n\n“Three.”');
  const [, second] = castBatches(spans, 2);
  const passages = batchPassages(spans, second, { s0: 'Ana', s2: 'Ben' });
  expect(passages.map((p) => [p.kind, p.text])).toEqual([
    ['narration', '[Ana] “One.”'],
    ['narration', 'said Ana.'],
    ['narration', '[Ben] “Two.”'],
    ['narration', 'said Ben.'],
    ['quote', '“Three.”'],
  ]);
});

it('keeps one name and the first known traits for a character across batches', () => {
  const spans = splitDialogue('“One.”\n\n“Two.”\n\n“Three.”');
  const first = mergeFound([], spans, {
    speakers: [
      { id: 's0', name: 'Mara' },
      { id: 's1', name: 'narrator' },
    ],
    characters: [{ name: 'Mara', gender: 'female', about: 'warm' }],
  });
  expect(first.speakers).toEqual({ s0: 'Mara', s1: 'Narrator' });
  const second = mergeFound(first.characters, spans, {
    speakers: [{ id: 's2', name: 'MARA' }],
    characters: [{ name: 'mara', gender: 'male', age: 'young', about: 'cold' }],
  });
  expect(second.speakers).toEqual({ s2: 'Mara' });
  expect(second.characters).toEqual([
    { name: 'Mara', lines: 2, sample: '“One.”', gender: 'female', age: 'young', about: 'warm' },
  ]);
});

it('keeps a short quote that opens a sentence as speech, not a scare quote', () => {
  expect(splitDialogue('“Help me” he whispered.').map((s) => [s.kind, s.text])).toEqual([
    ['quote', '“Help me”'],
    ['narration', 'he whispered.'],
  ]);
  expect(splitDialogue('She froze. “Run” he said.').map((s) => s.kind)).toEqual([
    'narration',
    'quote',
    'narration',
  ]);
  expect(splitDialogue('He wrote: “come home” and left.').map((s) => s.kind)).toEqual([
    'narration',
    'quote',
    'narration',
  ]);
  // Quoted words that a sentence runs through are still narration.
  expect(splitDialogue('They called it “the Beast” and laughed.').map((s) => s.kind)).toEqual([
    'narration',
  ]);
});

it('gives every dash-led reply its own quote, even in text with blank lines', () => {
  const spans = splitDialogue('— Bonjour.\n— Salut, dit-elle en\nsouriant.\n\nIls partirent.');
  expect(spans.map((s) => [s.kind, s.text])).toEqual([
    ['quote', '— Bonjour.'],
    // A wrapped dash line still joins its continuation.
    ['quote', '— Salut, dit-elle en souriant.'],
    ['narration', 'Ils partirent.'],
  ]);
});

it('closes a batch on passage count, so many short paragraphs stay under the limit', () => {
  const spans = splitDialogue(
    [...Array(700)].map(() => 'Rain.').join('\n\n') + '\n\n“Who is there?” Ana asked.',
  );
  const batches = castBatches(spans);
  expect(batches).toHaveLength(1);
  for (const batch of castBatches(spans, 40, 8_000, 50))
    expect(batchPassages(spans, batch, {}).length).toBeLessThanOrEqual(50);
  expect(batchPassages(spans, batches[0], {}).length).toBeLessThanOrEqual(200);
  expect(batches[0].to).toBe(spans.length);
});

const found = (
  name: string,
  lines: number,
  extra: Partial<FoundCharacter> = {},
): FoundCharacter => ({
  name,
  lines,
  sample: '',
  ...extra,
});

it('matches saved voices to characters by what the voices say about themselves', () => {
  const profiles = [
    { id: 'm', name: 'Deep Male Narrator' },
    { id: 'f', name: 'Aria', instruct: 'young woman, bright' },
    { id: 'x', name: 'Studio take 3' },
  ];
  expect(voiceFit({ name: 'A', gender: 'female', age: 'young' }, profiles[1])).toBe(3);
  expect(voiceFit({ name: 'A', gender: 'female' }, profiles[0])).toBe(-3);
  const picks = suggestVoices(
    [
      found('Tobias', 2, { gender: 'male' }),
      found('Mara', 9, { gender: 'female' }),
      found('Clerk', 1),
      found('Extra', 1, { gender: 'female' }),
    ],
    profiles,
  );
  // No voice is given twice; a character nothing fits keeps the story's default voice.
  expect(picks).toEqual({ Mara: 'f', Tobias: 'm', Clerk: 'x', Extra: null });
  // A voice the story already uses is not handed out again.
  expect(suggestVoices([found('Mara', 1, { gender: 'female' })], profiles, ['f'])).toEqual({
    Mara: 'x',
  });
});

it('turns a detection into story lines, rejoining what one voice reads', () => {
  const spans = splitDialogue(STORY);
  let n = 0;
  const { cast, lines } = castToStory(
    spans,
    { s2: 'Mara', s4: 'Mara', s5: 'Tobias' },
    [found('Mara', 2, { gender: 'female', about: 'warm' }), found('Tobias', 1)],
    [{ id: 'mara', name: 'mara', profileId: 'kept' }],
    [{ id: 'v1', name: 'Voice' }],
    () => `l${n++}`,
  );
  expect(cast).toEqual([
    { id: 'narrator', name: 'Narrator', profileId: null },
    { id: 'mara', name: 'mara', profileId: 'kept', about: 'warm', gender: 'female' },
    { id: 'tobias', name: 'Tobias', profileId: 'v1' },
  ]);
  expect(lines.map((line) => [line.character, line.text])).toEqual([
    [undefined, '# One'],
    ['narrator', 'Mara closed the door.'],
    ['mara', '“We should go,”'],
    ['narrator', 'she said,'],
    ['mara', '“before dark.”'],
    ['tobias', '“And miss this?”'],
    ['narrator', 'Tobias laughed.'],
    ['narrator', 'They called the dog “the Beast” and it slept on.'],
  ]);
  // A quote nobody claimed is the narrator's, and joins the narration around it.
  const plain = castToStory(
    splitDialogue('He said “no thank you, sir.” and left.'),
    {},
    [],
    [],
    [],
  );
  expect(plain.lines.map((line) => line.text)).toEqual(['He said “no thank you, sir.” and left.']);
  // Names in other scripts still get distinct ids.
  const other = castToStory(
    splitDialogue('「一」\n\n「二」'),
    { s0: '太郎', s1: '花子' },
    [found('太郎', 1), found('花子', 1)],
    [],
    [],
  );
  expect(other.cast.map((c) => c.id)).toEqual(['char', 'char-2']);
});
