import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ api: vi.fn(), ready: true }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: { label?: string }) => [key, values?.label].filter(Boolean).join(' '),
  }),
}));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, params, ...props }: any) => (
    <a {...props} href={'/settings/models/' + params.family}>
      {children}
    </a>
  ),
}));
vi.mock('@/components/pipeline-failure', () => ({
  PipelineFailure: ({ fallback, action }: any) => (
    <div>
      <p role="alert">{fallback}</p>
      {action}
    </div>
  ),
}));
vi.mock('@/lib/api/client', () => ({
  apiJson: mocks.api,
  describeError: (error: { detail: string }) => error.detail,
}));
vi.mock('@/features/settings/translation-settings', () => ({
  useTranslationEngines: () => ({
    data: { active: 'argos', engines: [{ id: 'nllb', installed: true, ready: mocks.ready }] },
  }),
}));
vi.mock('@/features/settings/model-list/use-engine-select', () => ({
  useSelection: () => ({ busy: false, failed: null, run: (request: () => unknown) => request() }),
}));

import { DubArgosFailure } from './dub-argos-failure';

afterEach(() => {
  cleanup();
  mocks.api.mockReset();
  mocks.ready = true;
});

const show = (status: number) => {
  const retry = vi.fn();
  render(<DubArgosFailure error={{ status, detail: 'why' }} locked={false} retry={retry} />);
  return retry;
};

it('switches to NLLB when Argos has no model for the language', () => {
  show(422);
  expect(screen.getByRole('alert')).toHaveTextContent('why');
  expect(screen.queryByRole('button', { name: 'backend.retry' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'asr_missing.use NLLB' }));
  expect(mocks.api).toHaveBeenCalledWith(
    '/engines/translation/select',
    expect.objectContaining({ body: JSON.stringify({ engine_id: 'nllb' }) }),
  );
});

it('leads to the translation engines while NLLB is not installed', () => {
  mocks.ready = false;
  show(422);
  expect(screen.getByText(/NLLB/).closest('a')).toHaveAttribute(
    'href',
    '/settings/models/translation',
  );
});

it('keeps the retry for a failure that can pass', () => {
  const retry = show(503);
  fireEvent.click(screen.getByRole('button', { name: 'backend.retry' }));
  expect(retry).toHaveBeenCalledOnce();
});
