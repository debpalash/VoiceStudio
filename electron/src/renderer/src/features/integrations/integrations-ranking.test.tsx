import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import type { DirectoryEntry } from './directory';
import { IntegrationsPage } from './integrations-page';

const navigate = vi.hoisted(() => vi.fn());
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => navigate }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/components/app-shell/workspace-header', () => ({
  WorkspaceHeader: ({ children }: { children: ReactNode }) => <header>{children}</header>,
}));
const row = (name: string, slug: string, priority?: number, category = 'agents') =>
  ({
    name,
    slug,
    priority,
    category,
    url: `https://${slug}.example`,
    logoUrl: `/${slug}.svg`,
  }) as DirectoryEntry;
vi.mock('./directory', () => ({
  directoryEntries: () => [
    row('Alpha Top', 'alpha-top', 1),
    row('Beta Top', 'beta-top', 2, 'automation'),
    row('Aardvark', 'aardvark'),
    row('Zebra', 'zebra', undefined, 'automation'),
  ],
}));
afterEach(() => {
  cleanup();
  navigate.mockReset();
});

const names = (container: HTMLElement) =>
  [...container.querySelectorAll('.integration-card h3')].map((h) => h.textContent);

it('shows ranked entries under Top integrations, then the rest under All integrations', () => {
  const { container } = render(<IntegrationsPage />);
  const headings = screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent);
  expect(headings).toEqual(['integrationCatalog.topHeading', 'integrationCatalog.allHeading']);
  expect(names(container)).toEqual(['Alpha Top', 'Beta Top', 'Aardvark', 'Zebra']);
  const top = screen.getByRole('region', { name: 'integrationCatalog.topHeading' });
  expect(top.querySelectorAll('.integration-card')).toHaveLength(2);
});

it('drops the headings and keeps rank order when searching or filtering', () => {
  const { container } = render(<IntegrationsPage />);
  fireEvent.change(screen.getByRole('textbox', { name: 'common.search' }), {
    target: { value: 'top' },
  });
  expect(screen.queryAllByRole('heading', { level: 2 })).toHaveLength(0);
  expect(names(container)).toEqual(['Alpha Top', 'Beta Top']);
  fireEvent.change(screen.getByRole('textbox', { name: 'common.search' }), {
    target: { value: '' },
  });
  HTMLElement.prototype.scrollIntoView ??= vi.fn();
  fireEvent.click(screen.getByRole('button', { name: 'integrationCatalog.categoryFilter' }));
  fireEvent.click(screen.getByRole('option', { name: 'integrationCatalog.category.automation' }));

  expect(screen.queryAllByRole('heading', { level: 2 })).toHaveLength(0);
  expect(names(container)).toEqual(['Beta Top', 'Zebra']);
});

it('opens a card by its slug', () => {
  render(<IntegrationsPage />);
  fireEvent.click(screen.getByRole('button', { name: /Zebra/ }));
  expect(navigate).toHaveBeenCalledWith({ to: '/integrations/$slug', params: { slug: 'zebra' } });
});
