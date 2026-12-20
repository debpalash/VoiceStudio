import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ navigate: vi.fn(), profiles: vi.fn() }));
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => mocks.navigate }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/hooks/use-profiles', () => ({ useProfiles: mocks.profiles }));
vi.mock('@/lib/store/workspace', () => ({
  setWorkspace: vi.fn(),
  useWorkspace: () => ({ editingProfileId: null }),
}));
vi.mock('./voices-sidebar', () => ({
  SavedVoices: ({ actions }: { actions: ReactNode }) => (
    <>
      <div>voice library</div>
      {actions}
    </>
  ),
}));
vi.mock('./edit-profile', () => ({ EditProfile: () => null }));
vi.mock('@/components/app-shell/workspace-header', () => ({
  WorkspaceHeader: ({ children }: { children: ReactNode }) => <header>{children}</header>,
}));

import { SavedVoicesPage } from './saved-voices-page';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('keeps saved profiles as the page content and exposes both creation paths', () => {
  mocks.profiles.mockReturnValue({ data: [{ id: 'voice' }] });
  render(<SavedVoicesPage />);
  expect(screen.getByText('voice library')).toBeInTheDocument();

  expect(screen.getByRole('banner').querySelector('button')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'cloneFlow.add_voice' }));
  fireEvent.click(screen.getByRole('button', { name: 'clone.title' }));
  expect(mocks.navigate).toHaveBeenCalledWith({ to: '/clone' });

  fireEvent.click(screen.getByRole('button', { name: 'designWorkspace.title' }));
  expect(mocks.navigate).toHaveBeenCalledWith({ to: '/design' });
});

it('leaves creation actions to the empty library', () => {
  mocks.profiles.mockReturnValue({ data: [] });
  render(<SavedVoicesPage />);
  expect(screen.queryByRole('button', { name: 'clone.title' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'designWorkspace.title' })).toBeNull();
});
