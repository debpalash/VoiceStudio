import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { DubSegment, DubSession } from './dub-session';
import { dubReview, reviewScope, reviewToken } from './dub-review';
import { DubReviewPanel, reviewItems } from './dub-review-panel';
import { formatTimestamp } from '@shared/utils/timeFormat';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, args?: Record<string, unknown>) =>
      args ? key + ' ' + JSON.stringify(args) : key,
  }),
}));

afterEach(() => {
  cleanup();
  dubReview.setState((state) => ({ ...state, reviewed: {} }));
});

const line = (id: string, start: number, extra: Partial<DubSegment> = {}) =>
  ({
    id,
    start,
    end: start + 2,
    text: `Line ${id}`,
    text_original: `Line ${id}`,
    ...extra,
  }) as DubSegment;

const session = (segments: DubSegment[], extra: Partial<DubSession> = {}) =>
  ({
    jobId: 'job',
    segments,
    sourceLanguage: '',
    sourceLang: 'en',
    target: 'es',
    ...extra,
  }) as unknown as DubSession;

const dub = session([
  line('a', 0, { translations: { es: 'Línea a' } }),
  line('b', 3, { fit_status: { status: 'overflows', overflow_s: 1 } as DubSegment['fit_status'] }),
  line('c', 6),
  line('silent', 9, { text: ' ' }),
]);

it('lists problems, untranslated lines and unchecked lines', () => {
  dubReview.setState((state) => ({
    ...state,
    reviewed: { [reviewScope('job', 'es')]: [reviewToken(dub.segments[0])] },
  }));
  const lists = reviewItems(dub, 'es', dubReview.state.reviewed);
  expect(lists.issues.map((item) => [item.segment.id, item.kind])).toEqual([['b', 'timing']]);
  expect(lists.untranslated.map((item) => item.segment.id)).toEqual(['b', 'c']);
  // A checked line drops off; a line with no words is never asked for.
  expect(lists.unchecked.map((item) => item.segment.id)).toEqual(['b', 'c']);
});

it('lists a line the translator copied instead of translating', () => {
  // What Argos really returned for this sentence.
  const source =
    'Good evening. Topping our broadcast tonight, scientists at the Coastal Observatory have confirmed the signal is in fact repeating.';
  const copied =
    'Buenas noches. Topping our broadcast tonight, scientific at the Coastal Observatory have confirmed the signal is in fact repeating.';
  const translated = (id: string, original: string, es: string) =>
    line(id, 0, { text: es, text_original: original, translations: { es } });
  const lists = reviewItems(
    session([
      translated('copied', source, copied),
      translated(
        'good',
        source,
        'Buenas noches. Los científicos han confirmado que la señal se repite.',
      ),
      translated(
        'long title',
        'I read The Lion, the Witch and the Wardrobe.',
        'Leí The Lion, the Witch and the Wardrobe.',
      ),
      translated(
        'title',
        'I read The Lord of the Rings twice.',
        'Leí The Lord of the Rings dos veces.',
      ),
    ]),
    'es',
    {},
  );
  expect(lists.untranslated.map((item) => item.segment.id)).toEqual(['copied']);
});

it.each([
  ['ar', 'أغلقت المكتبة أبوابها مبكرا هذا المساء'],
  ['he', 'הספרייה נסגרה מוקדם מאוד הערב הזה'],
  ['hi', 'पुस्तकालय आज शाम बहुत जल्दी बंद हो गया'],
])('lists a copied line in %s, which has no capital letters', (from, text) => {
  const row = line('a', 0, { text, text_original: text, translations: { es: text } });
  const lists = reviewItems(session([row], { sourceLang: from } as Partial<DubSession>), 'es', {});
  expect(lists.untranslated).toHaveLength(1);
});

it('does not take a copied sentence that ends in a name for a title', () => {
  const text = 'We are flying to London.';
  const row = line('a', 0, { text, text_original: text, translations: { es: text } });
  expect(reviewItems(session([row]), 'es', {}).untranslated).toHaveLength(1);
});

it.each([
  ['I watched Friday the 13th Part 2 yesterday.', 'Vi Friday the 13th Part 2 ayer.'],
  ['Count: 10, 20, 30, 40, 50.', 'Cuenta: 10, 20, 30, 40, 50.'],
])('accepts numbers that stay the same: %s', (source, es) => {
  const row = line('a', 0, { text: es, text_original: source, translations: { es } });
  expect(reviewItems(session([row]), 'es', {}).untranslated).toEqual([]);
});

it.each([
  ['de', 'Bitte schicken Sie die Unterlagen bis Donnerstag an unser Büro in Hamburg.'],
  ['de', 'Der Hund und die Katze schlafen.'],
  ['en', 'I bought 2 cars, 3 bikes.'],
])('lists a copied %s line that is half capitals or numbers: %s', (from, text) => {
  const row = line('a', 0, { text, text_original: text, translations: { es: text } });
  const lists = reviewItems(session([row], { sourceLang: from } as Partial<DubSession>), 'es', {});
  expect(lists.untranslated).toHaveLength(1);
});

it('finds a copied stretch that starts inside a shorter match', () => {
  const text = 'The train is coming very soon.';
  const row = line('a', 0, {
    text,
    text_original: 'I missed the train. Another train is coming very soon.',
    translations: { es: text },
  });
  expect(reviewItems(session([row]), 'es', {}).untranslated).toHaveLength(1);
});

it('does not doubt languages that really share phrases', () => {
  const same = 'on je danas došao kući rano';
  const row = line('a', 0, { text: same, text_original: same, translations: { sr: same } });
  // Chosen by hand after a subtitle import, so nothing was detected.
  const croatian = { sourceLanguage: 'hr', sourceLang: '' } as Partial<DubSession>;
  expect(reviewItems(session([row], croatian), 'sr', {}).untranslated).toEqual([]);
});

it('asks for no translation when the lines are already in the target language', () => {
  expect(reviewItems(dub, 'en', {}).untranslated).toEqual([]);
  const imported = session(dub.segments, { subtitleTargetLang: 'es' } as Partial<DubSession>);
  expect(reviewItems(imported, 'es', {}).untranslated).toEqual([]);
});

it('opens the first list with something in it and jumps to a chosen line', () => {
  const onOpen = vi.fn();
  render(<DubReviewPanel session={dub} code="es" selectedId={null} onOpen={onOpen} />);
  const issues = screen.getByRole('radio', { name: 'dub.review_issues · 1' });
  expect(issues).toHaveAttribute('aria-checked', 'true');
  const entry = screen.getByRole('button', { name: /dub\.issue_timing/ });
  // Its name keeps the start time the row shows, so a listener can place it.
  expect(
    entry.getAttribute('aria-label')?.endsWith(` · ${formatTimestamp(3, { decimals: 1 })}`),
  ).toBe(true);
  fireEvent.click(entry);
  expect(onOpen).toHaveBeenCalledWith('b');
  fireEvent.click(screen.getByRole('radio', { name: 'dub.review_untranslated · 2' }));
  expect(document.querySelectorAll('[data-review-line]')).toHaveLength(2);
  // Progress counts checked lines among the spoken ones.
  expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '0');
  expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuemax', '3');
});

it('shows an all-clear when the chosen list is empty', () => {
  const done = session([line('a', 0, { translations: { es: 'Línea a' } })]);
  dubReview.setState((state) => ({
    ...state,
    reviewed: { [reviewScope('job', 'es')]: [reviewToken(done.segments[0])] },
  }));
  render(<DubReviewPanel session={done} code="es" selectedId={null} onOpen={() => {}} />);
  expect(screen.getByText('dub.review_clear')).toBeVisible();
  expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '1');
});

it('cycles through review filters with a single tab stop', () => {
  render(<DubReviewPanel session={dub} code="es" selectedId={null} onOpen={vi.fn()} />);
  const [issues, untranslated, unchecked] = screen.getAllByRole('radio');
  expect(untranslated.tabIndex).toBe(-1);
  fireEvent.keyDown(issues, { key: 'ArrowUp' });
  expect(unchecked).toHaveFocus();
  expect(unchecked).toHaveAttribute('aria-checked', 'true');
  fireEvent.keyDown(unchecked, { key: 'ArrowRight' });
  expect(issues).toHaveFocus();
  expect(issues.tabIndex).toBe(0);
});
