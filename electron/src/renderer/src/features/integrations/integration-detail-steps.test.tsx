import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import '@/i18n';
import en from '@/i18n/locales/en.json';
import { IntegrationDetailPage } from './integration-detail-page';

const route = vi.hoisted(() => ({ slug: 'dify' }));
const backend = vi.hoisted(() => ({ baseUrl: 'http://127.0.0.1:3912' }));
vi.mock('@tanstack/react-router', () => ({
  useParams: () => route,
  Link: ({ children }: { children: ReactNode }) => <span>{children}</span>,
}));
vi.mock('@/components/app-shell/workspace-header', () => ({
  WorkspaceHeader: ({ children }: { children: ReactNode }) => <header>{children}</header>,
}));
vi.mock('@/hooks/use-backend-status', () => ({ useBackendStatus: () => backend }));
vi.mock('./directory', () => ({
  directoryEntry: (slug: string) => ({
    name: slug,
    slug,
    url: 'https://connector.example',
    logoUrl: '/logo.svg',
    category: 'agents',
  }),
}));
afterEach(cleanup);

it('shows a settings walkthrough as translated steps above the copyable values', () => {
  route.slug = 'dify';
  backend.baseUrl = 'http://127.0.0.1:3912';
  const { container } = render(<IntegrationDetailPage />);
  const steps = [...container.querySelectorAll('.integration-setup-block ol li')].map(
    (item) => item.textContent,
  );
  expect(steps).toEqual([
    en.integrationCatalog.steps.difyAdd,
    en.integrationCatalog.steps.pasteUrl,
    en.integrationCatalog.steps.difyHeaders,
  ]);
  const code = container.querySelector('.integration-setup-block pre')?.textContent ?? '';
  expect(code).toContain('URL: http://127.0.0.1:3912/mcp/');
  expect(code).not.toMatch(/^\d+\. /m);
});

it('explains instead of offering a config when the client cannot send the remote API key', () => {
  route.slug = 'slack';
  backend.baseUrl = 'https://voice.example.com';
  const { container } = render(<IntegrationDetailPage />);
  expect(screen.getByText(en.integrationCatalog.keylessRemoteHint)).toBeTruthy();
  expect(container.querySelector('.integration-setup-block pre')).toBeNull();
  expect(screen.queryByRole('button', { name: en.transcriptions.copy })).toBeNull();
});
