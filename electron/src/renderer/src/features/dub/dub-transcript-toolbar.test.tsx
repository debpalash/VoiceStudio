import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { DubTranscriptToolbar } from './dub-transcript-toolbar';

vi.mock('react-i18next', async (original) => ({
  ...(await original<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(cleanup);

const retry = (props: { recovery?: string; retryTranslationReady?: boolean }) => {
  const { recovery = null, retryTranslationReady = true } = props;
  render(
    <DubTranscriptToolbar
      {...({
        activeTranslationProgress: { ready: 0, total: 1 },
        batchTargets: [],
        busy: false,
        code: 'es',
        editHistory: { undoDepth: 0, redoDepth: 0 },
        failedTranslationCount: 1,
        retryTranslationReady,
        selectedSegmentIds: new Set(),
        session: { recovery, segments: [{ id: 'a', start: 0, end: 1, text: 'Hi' }], tracks: [] },
        target: 'Spanish',
      } as never as Parameters<typeof DubTranscriptToolbar>[0])}
    />,
  );
  return screen.getByRole('button', { name: 'dub.retry_failed' });
};

it.each([
  [{ recovery: 'translating' }, 'disabledReason.recovery_pending'],
  [{ retryTranslationReady: false }, 'disabledReason.translation_not_ready'],
])('says why failed translations cannot be retried: %o', (props, reason) => {
  const button = retry(props);
  expect(button).toBeDisabled();
  expect(button).toHaveAccessibleDescription(reason);
});

it('leaves the retry usable when a translator is ready', () => {
  expect(retry({})).toBeEnabled();
});
