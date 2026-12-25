import { cleanup, render, renderHook, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { DubProgressDetails } from './dub-progress-details';
import { DubSubtitleFields } from './dub-subtitle-fields';
import type { DubSession } from './dub-session';
import { useLanguageName } from '@/lib/use-language-name';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: object) => (values ? `${key} ${JSON.stringify(values)}` : key),
    i18n: { language: 'de' },
  }),
}));
afterEach(cleanup);

it('lists the languages of a dub in the language of the app', () => {
  render(
    <DubProgressDetails
      id="details"
      session={
        {
          event: null,
          batchProgress: {
            current: 1,
            total: 2,
            language: 'Spanish',
            languages: ['Spanish', 'Czech'],
          },
        } as unknown as DubSession
      }
      stage="stage"
      percent={50}
      elapsed={1}
    />,
  );
  expect(screen.getByText('Spanisch')).toBeVisible();
  expect(screen.getByText('Tschechisch')).toBeVisible();
});

it('names the target language in a sentence in the language of the app', () => {
  const { container } = render(
    <DubSubtitleFields target="Spanish" canPair={false} locked={false} />,
  );
  expect(container.textContent).toContain('"language":"Spanisch"');
});

it('follows the app language', () => {
  const { result } = renderHook(() => useLanguageName());
  expect(['French', 'fr'].map(result.current)).toEqual(['Französisch', 'Französisch']);
});
