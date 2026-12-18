import {
  createRootRoute,
  createRoute,
  createRouter,
  createMemoryHistory,
  RouterProvider,
} from '@tanstack/react-router';
import { fireEvent, render, screen } from '@testing-library/react';
import { it, expect, vi } from 'vitest';
import i18n from '@/i18n';
import { ToolsPage } from './tools-page';
vi.mock('@/components/app-shell/workspace-header', () => ({
  WorkspaceHeader: ({ children }: { children: React.ReactNode }) => <header>{children}</header>,
}));
vi.mock('./compare-voices', () => ({
  CompareVoices: () => null,
  compareSession: { useBusy: () => false },
}));
vi.mock('./convert-voice', () => ({
  ConvertVoice: () => null,
  convertSession: { useBusy: () => false },
}));
vi.mock('./sound-effects', () => ({
  SoundEffects: () => <div data-testid="effects" />,
  effectsSession: { useBusy: () => false },
}));
it('opens on nine tool cards and returns to the picker', async () => {
  const root = createRootRoute();
  const tools = createRoute({
    getParentRoute: () => root,
    path: '/tools',
    component: ToolsPage,
    validateSearch: (search) => search,
  });
  const router = createRouter({
    routeTree: root.addChildren([tools]),
    history: createMemoryHistory({ initialEntries: ['/tools'] }),
  });
  render(<RouterProvider router={router} />);
  const effects = await screen.findByRole('button', { name: /sound effects/i });
  expect(effects).toHaveAccessibleDescription(i18n.t('tools.effects_desc'));
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(screen.getAllByRole('button')).toHaveLength(9);
  fireEvent.click(effects);
  expect(await screen.findByTestId('effects')).toBeTruthy();
  expect(router.state.location.search).toEqual({ tool: 'effects' });
  fireEvent.click(screen.getByRole('button', { name: 'Tools' }));
  await screen.findByRole('button', { name: /sound effects/i });
  expect(router.state.location.search).toEqual({});
  expect(screen.getAllByRole('button')).toHaveLength(9);
});
