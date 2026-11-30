import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { DubBulkEditBar } from './dub-bulk-edit-bar';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('@/features/clone/engine-language-picker', () => ({ EngineLanguagePicker: () => null }));

afterEach(cleanup);

it('shows a retryable error beside Clear voice when voices fail to load', async () => {
  const refetch = vi.fn();
  render(
    <DubBulkEditBar
      busy={false}
      profiles={{ isError: true, data: undefined, refetch } as never}
      selectedSegmentIds={new Set(['a'])}
      session={{ segments: [], recovery: null } as never}
      setSelectedSegmentIds={vi.fn()}
      speakers={[]}
    />,
  );
  fireEvent.click(screen.getByText('dub.set_voice'));
  expect((await screen.findByRole('alert')).textContent).toContain('pronunciation.voices_error');
  expect(screen.getByText('dub.clear_voice')).toBeTruthy();
  fireEvent.click(screen.getByText('backend.retry'));
  expect(refetch).toHaveBeenCalled();
});
