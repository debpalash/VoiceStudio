import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import {
  SettingsPageTitleContext,
  SettingsSection,
  SettingsStepTitleContext,
} from './settings-layout';

afterEach(cleanup);

it('does not repeat the page title as a visible section heading', () => {
  render(
    <SettingsPageTitleContext.Provider value="Network">
      <SettingsSection title="Network">
        <p>row</p>
      </SettingsSection>
      <SettingsSection title="Proxy">
        <p>row</p>
      </SettingsSection>
    </SettingsPageTitleContext.Provider>,
  );
  // Still a heading for screen readers, just not drawn under the breadcrumb.
  expect(screen.getByRole('heading', { name: 'Network' })).toHaveClass('sr-only');
  expect(screen.getByRole('heading', { name: 'Proxy' })).not.toHaveClass('sr-only');
});

it('does not repeat a setup step heading as a visible section heading', () => {
  // The setup wizard's Privacy step showed "Privacy" twice, one under the other.
  render(
    <SettingsStepTitleContext.Provider value="Privacy">
      <SettingsSection title="Privacy">
        <p>row</p>
      </SettingsSection>
      <SettingsSection title="Generation history retention">
        <p>row</p>
      </SettingsSection>
    </SettingsStepTitleContext.Provider>,
  );
  expect(screen.getByRole('heading', { name: 'Privacy' })).toHaveClass('sr-only');
  expect(screen.getByRole('heading', { name: 'Generation history retention' })).not.toHaveClass(
    'sr-only',
  );
});

it('does not fold away a section named like its page', () => {
  render(
    <SettingsPageTitleContext.Provider value="Models">
      <SettingsSection title="Models" collapsible>
        <p>row</p>
      </SettingsSection>
    </SettingsPageTitleContext.Provider>,
  );
  expect(document.querySelector('[data-slot="settings-disclosure"]')).toBeNull();
  expect(screen.getByText('row')).toBeVisible();
});
