import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import i18n from '@/i18n';
import { LongformResultRecovery } from './result-recovery';

it('shows a failed saved-audio check to everyone, not only screen readers', () => {
  render(
    <LongformResultRecovery
      state={{ status: 'legacy', recovering: false, recoveryFailed: true, availabilityOnly: false }}
      disabled={false}
      onRecover={() => {}}
    />,
  );
  const alert = screen.getByRole('alert');
  expect(alert.textContent).toBe(i18n.t('audiobook.result_recovery_failed'));
  expect(alert.className).not.toContain('sr-only');
  screen.getByRole('button', { name: i18n.t('audiobook.result_check_audio') });
});
