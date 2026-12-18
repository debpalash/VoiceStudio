import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
const platform = vi.hoisted(() => ({ mac: true }));
vi.mock('@/components/bridge', () => ({ isMac: () => platform.mac, getBridge: () => undefined }));
vi.mock('./connect-menu', () => ({ ConnectMenu: () => <button>Connect</button> }));
vi.mock('./support-shortcut', () => ({ SupportShortcut: () => <span>Pro</span> }));

import { WorkspaceHeader } from './workspace-header';

vi.stubGlobal(
  'ResizeObserver',
  class {
    observe() {}
    disconnect() {}
  },
);

afterEach(() => {
  cleanup();
  platform.mac = true;
});

const header = () => document.querySelector('[data-slot="workspace-header"]')!;

it('always shows the page title, top left, with no pane-dependent hiding', () => {
  render(
    <WorkspaceHeader>
      <h1>Design</h1>
    </WorkspaceHeader>,
  );
  expect(screen.getByRole('heading', { name: 'Design', level: 1 })).toBeVisible();
  expect(header().firstElementChild?.className ?? '').not.toContain('sr-only');
});

it('keeps every header control on the 28px title bar row', () => {
  render(
    <WorkspaceHeader>
      <h1>Design</h1>
    </WorkspaceHeader>,
  );
  expect(screen.getByRole('button', { name: 'preferences.search' })).toHaveClass('size-7');
});

it('lets a page item pushed right sit beside search instead of mid-bar', () => {
  render(
    <WorkspaceHeader>
      <h1>Home</h1>
      <a href="#/projects" className="ms-auto">
        Projects
      </a>
    </WorkspaceHeader>,
  );
  // Page items share one growing row, so only one auto margin competes for the free space.
  expect(screen.getByRole('link', { name: 'Projects' }).parentElement).toHaveClass('flex-1');
  expect(
    screen.getByRole('button', { name: 'preferences.search' }).parentElement,
  ).not.toHaveClass('ml-auto');
});

it('leaves opening and closing the sidebar to the sidebar itself, on every platform', () => {
  for (const mac of [false, true]) {
    platform.mac = mac;
    render(
      <WorkspaceHeader>
        <h1>Dubbing</h1>
      </WorkspaceHeader>,
    );
    expect(screen.queryByRole('button', { name: 'clone.toggle_sidebar' })).toBeNull();
    // The page title leads the bar.
    expect(header().querySelector('button, h1')?.tagName).toBe('H1');
    cleanup();
  }
});

it('keeps workspace search visible and groups global shortcuts behind More actions', async () => {
  render(<WorkspaceHeader><h1>Design</h1></WorkspaceHeader>);
  expect(screen.queryByText('Connect')).toBeNull();
  expect(screen.queryByText('Pro')).toBeNull();
  expect(screen.getByRole('button', { name: 'preferences.search' })).toBeVisible();
  const trigger = screen.getByRole('button', { name: 'gallery.more_actions' });
  fireEvent.click(trigger);
  expect(await screen.findByText('Connect')).toBeVisible();
  expect(screen.getByText('Pro')).toBeVisible();
  fireEvent.keyDown(screen.getByText('Connect'), { key: 'Escape' });
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
});

it('keeps Home shortcuts inline', () => {
  render(<WorkspaceHeader inlineShortcuts><h1>Home</h1></WorkspaceHeader>);
  expect(screen.getByText('Connect')).toBeVisible();
  expect(screen.getByText('Pro')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'gallery.more_actions' })).toBeNull();
});
