import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { DubProgressDetails } from './dub-progress-details';
import type { DubSession } from './dub-session';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: object) => (values ? `${key} ${JSON.stringify(values)}` : key),
  }),
}));
afterEach(cleanup);

const show = (session: Partial<DubSession>) =>
  render(
    <DubProgressDetails
      id="details"
      session={session as DubSession}
      stage="stage"
      percent={50}
      elapsed={75}
    />,
  );

it('shows the segment being spoken, elapsed time and each language of a batch', () => {
  show({
    event: { type: 'progress', current: 1, total: 4, text: 'Ahoj světe' },
    batchProgress: {
      current: 2,
      total: 3,
      language: 'Czech',
      languages: ['Spanish', 'Czech', 'Thai'],
    },
  });
  expect(screen.getByText('dubActivity.segment {"current":2,"total":4}')).toBeVisible();
  expect(screen.getByText('Ahoj světe')).toBeVisible();
  expect(screen.getByText('dubActivity.elapsed {"time":"1:15"}')).toBeVisible();
  expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
    'SpanishdubActivity.state_done',
    'CzechdubActivity.state_active',
    'ThaidubActivity.state_pending',
  ]);
});

it('names the stage when no segment count has arrived', () => {
  show({ event: null });
  expect(screen.getByText('stage')).toBeVisible();
  expect(screen.queryByRole('list')).toBeNull();
});

it('marks a language that failed earlier in the run as failed, not done', () => {
  show({
    event: null,
    batchProgress: {
      current: 2,
      total: 2,
      language: 'Czech',
      languages: ['Spanish', 'Czech'],
      skipped: ['Spanish'],
    },
  });
  const failed = screen.getAllByRole('listitem')[0];
  expect(failed.textContent).toBe('Spanishcommon.error');
  expect(failed).toHaveAttribute('aria-atomic', 'true');
  expect(screen.getByRole('list')).toHaveAttribute('aria-live', 'polite');
});
