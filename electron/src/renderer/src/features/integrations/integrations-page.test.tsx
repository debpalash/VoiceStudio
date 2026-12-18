import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { directoryEntries } from './directory';
import { afterEach, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import { IntegrationsPage } from './integrations-page';
const navigate = vi.hoisted(() => vi.fn());
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => navigate }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/components/app-shell/workspace-header', () => ({
  WorkspaceHeader: ({ children }: { children: ReactNode }) => <header>{children}</header>,
}));
vi.mock('@shared/config/integration-catalog', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@shared/config/integration-catalog')>();
  return {
    ...actual,
    INTEGRATION_CATALOG: actual.INTEGRATION_CATALOG.map((entry) => ({
      ...entry,
      featured: entry.name === 'Twilio',
    })),
  };
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
it('only lists integrations with completed wiring pages', () => {
  const { container } = render(<IntegrationsPage />);
  const names = [...container.querySelectorAll('.integration-card h3')].map(
    (heading) => heading.textContent,
  );
  // Every card is a wired directory entry, and every wired entry has a card.
  expect(names.sort()).toEqual(directoryEntries().map((entry) => entry.name).sort());
  for (const handWritten of ['Claude Code', 'Cursor', 'Docker', 'OpenAI Agents', 'n8n'])
    expect(names).toContain(handWritten);
  expect(container.textContent).not.toContain('IFTTT');
  expect(container.textContent).not.toContain('integrationCatalog.externalLink');
  expect(container.querySelector('.integrations-featured')).toBeNull();
});

it('keeps wired integrations distinct while filtering', async () => {
  const errors = vi.spyOn(console, 'error').mockImplementation(() => {});
  const { container } = render(<IntegrationsPage />);
  const originalCount = container.querySelectorAll('.integration-card').length;
  fireEvent.change(screen.getByRole('textbox', { name: 'common.search' }), {
    target: { value: 'mcp' },
  });
  const cards = [...container.querySelectorAll<HTMLButtonElement>('.integration-card')];
  expect(cards.length).toBeGreaterThan(1);
  for (const card of cards) {
    fireEvent.click(card);
    await waitFor(() => expect(navigate).toHaveBeenCalled());
  }
  const slugs = navigate.mock.calls.map(([arg]) => arg.params.slug);
  expect(new Set(slugs).size).toBe(cards.length);
  fireEvent.change(screen.getByRole('textbox', { name: 'common.search' }), {
    target: { value: '' },
  });
  expect(container.querySelectorAll('.integration-card')).toHaveLength(originalCount);
  expect(errors).not.toHaveBeenCalled();
});

it('badges every listed integration as working with VoiceStudio', () => {
  const { container } = render(<IntegrationsPage />);
  const card = (name: string) =>
    [...container.querySelectorAll('.integration-card')].find(
      (element) => element.querySelector('h3')?.textContent === name,
    )!;
  expect(card('Codex CLI')).toHaveTextContent('integrationCatalog.worksWith');
  expect(card('Codex CLI')).toHaveTextContent('integrationCatalog.capability.mcp');
  expect(card('Twilio')).toHaveTextContent('integrationCatalog.worksWith');
  expect(card('Twilio')).toHaveTextContent('integrationCatalog.capability.phoneCalls');
  expect(container.textContent).not.toContain('directoryExamples.example');
});

it('badges only featured (sponsored) integrations', () => {
  const { container } = render(<IntegrationsPage />);
  const card = (name: string) =>
    [...container.querySelectorAll('.integration-card')].find(
      (element) => element.querySelector('h3')?.textContent === name,
    )!;
  expect(card('Twilio').querySelector('.integration-badge--featured')).not.toBeNull();
  expect(card('Codex CLI').querySelector('.integration-badge--featured')).toBeNull();
});

it('names every card button itself, so off-screen cards keep a name', () => {
  // content-visibility: auto lets Chromium skip off-screen card contents, which
  // leaves a name computed from the <h3> empty (accessibility-smoke failure).
  const { container } = render(<IntegrationsPage />);
  const cards = [...container.querySelectorAll<HTMLButtonElement>('.integration-card')];
  expect(cards.length).toBeGreaterThan(0);
  for (const card of cards) {
    expect(card.getAttribute('aria-label')).toBe(card.querySelector('h3')?.textContent);
  }
});

it('clears a failed integration search and returns focus to the search field', async () => {
  const { container } = render(<IntegrationsPage />);
  const search = screen.getByRole('textbox', { name: 'common.search' });
  fireEvent.change(search, { target: { value: 'no-results-xyz' } });
  await screen.findByText('common.no_matches');
  fireEvent.click(screen.getByRole('button', { name: 'languagePicker.clearSearch' }));
  expect(search).toHaveFocus();
  expect(search).toHaveValue('');
  await waitFor(() => expect(container.querySelector('.integration-card')).toBeTruthy());
});
