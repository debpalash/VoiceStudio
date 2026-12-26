import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => {
  class ApiError extends Error {
    constructor(
      readonly status: number,
      readonly payload: unknown,
    ) {
      super('why');
    }
  }
  return { api: vi.fn(), quality: vi.fn(), ready: true, ApiError };
});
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
  ApiError: mocks.ApiError,
  apiJson: mocks.api,
  describeError: (error: Error) => error.message,
}));
vi.mock('./dub-session', () => ({ setDubQuality: mocks.quality }));
vi.mock('@/features/settings/translation-settings', () => ({
  useTranslationEngines: () => ({
    data: { active: 'argos', engines: [{ id: 'nllb', installed: true, ready: mocks.ready }] },
  }),
}));
vi.mock('@/features/settings/model-list/use-engine-select', () => ({
  useSelection: () => ({
    busy: false,
    failed: null,
    run: async (request: () => Promise<unknown>) => {
      try {
        await request();
      } catch {
        // The real hook shows the reason.
      }
    },
  }),
}));

import { DubArgosFailure } from './dub-argos-failure';

afterEach(() => {
  cleanup();
  mocks.api.mockReset();
  mocks.quality.mockReset();
  mocks.ready = true;
});

const show = (status: number, detail: unknown = 'why', quality: 'fast' | 'agent' = 'fast') => {
  const retry = vi.fn();
  const error = new mocks.ApiError(status, { detail });
  render(<DubArgosFailure error={error} locked={false} quality={quality} retry={retry} />);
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
  expect(mocks.quality).not.toHaveBeenCalled();
});

it('leaves the agent once NLLB is accepted, and keeps it when it is not', async () => {
  mocks.api.mockRejectedValueOnce(new Error('refused')).mockResolvedValueOnce({});
  show(422, 'why', 'agent');
  const use = screen.getByRole('button', { name: 'asr_missing.use NLLB' });
  fireEvent.click(use);
  await waitFor(() => expect(mocks.api).toHaveBeenCalledTimes(1));
  await act(async () => {});
  expect(mocks.quality).not.toHaveBeenCalled();
  fireEvent.click(use);
  await waitFor(() => expect(mocks.quality).toHaveBeenCalledWith('fast'));
});

it('does not offer NLLB while the source language is unknown', () => {
  show(422, { code: 'source_language_required', message: 'why' });
  expect(screen.queryByText(/NLLB/)).toBeNull();
  expect(screen.getByRole('button', { name: 'backend.retry' })).toBeEnabled();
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
