import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { BatchJob } from '@shared/api/batch-types';
import { BatchJobCard } from './batch-page';

vi.mock('react-i18next', async (original) => ({
  ...(await original<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string) => key, i18n: { resolvedLanguage: 'en' } }),
}));

afterEach(cleanup);

const job: BatchJob = {
  id: 'a',
  status: 'done',
  filename: 'talk.mp4',
  langs: ['es'],
  preserve_bg: false,
  created_at: 1,
  outputs: { es: 'dubbed_es.mp4' },
};
const show = (changes: Partial<BatchJob>) =>
  render(
    <BatchJobCard
      job={{ ...job, ...changes }}
      acting={null}
      deleting={null}
      setDeleting={vi.fn()}
      act={vi.fn()}
      recover={vi.fn()}
      download={vi.fn()}
      exporting={new Set()}
    />,
  );

it('says which lines of a finished video were left silent', () => {
  show({ warnings: ['Segment 3 of the es track failed and was left silent: boom'] });
  expect(screen.getByText(/dub\.review_issues/)).toHaveTextContent('1');
  expect(screen.getByText(/Segment 3 of the es track/)).toBeInTheDocument();
});

it('adds nothing to a video that is whole, or from an older backend', () => {
  show({ warnings: [] });
  show({});
  expect(screen.queryByText(/dub\.review_issues/)).toBeNull();
});
