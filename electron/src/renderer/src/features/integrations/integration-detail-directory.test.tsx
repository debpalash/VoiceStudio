import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import '@/i18n';
import { IntegrationDetailPage } from './integration-detail-page';

const route = vi.hoisted(() => ({ slug: 'claude-code' }));
vi.mock('@tanstack/react-router', () => ({
  useParams: () => route,
  Link: ({ children }: { children: ReactNode }) => <span>{children}</span>,
}));
vi.mock('@/components/app-shell/workspace-header', () => ({
  WorkspaceHeader: ({ children }: { children: ReactNode }) => <header>{children}</header>,
}));
vi.mock('@/hooks/use-backend-status', () => ({
  useBackendStatus: () => ({ baseUrl: 'http://127.0.0.1:3912' }),
}));
vi.mock('./directory', () => ({
  directoryEntry: (slug: string) =>
    slug === 'claude-code'
      ? {
          name: 'Directory Name',
          slug,
          url: 'https://connector.example/docs',
          logoUrl: '/connector-logo.svg',
          category: 'agents',
        }
      : undefined,
}));
afterEach(cleanup);

it('takes the name, url and logo from the directory entry', () => {
  const { container } = render(<IntegrationDetailPage />);
  expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Directory Name');
  expect(container.querySelector('.integration-detail-logo img')?.getAttribute('src')).toBe(
    '/connector-logo.svg',
  );
  expect(container.textContent).toContain('https://connector.example/docs');
});

it('shows the not-found state for a slug the directory does not list', () => {
  route.slug = 'nope';
  render(<IntegrationDetailPage />);
  expect(screen.getByText('No matches')).toBeTruthy();
});
