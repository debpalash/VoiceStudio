import { afterEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { panelIds } from '@/components/dock/dock-tree';
import { chooseDubLayout, dubDock, dubLayoutChoice, dubLayoutFor } from './dub-dock';
import { DubLayoutMenu } from './dub-layout-menu';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

afterEach(() => {
  cleanup();
  act(() => chooseDubLayout('auto'));
  localStorage.clear();
});

it('offers every arrangement with a thumbnail, and applies and remembers the one picked', async () => {
  render(<DubLayoutMenu />);
  fireEvent.click(screen.getByRole('button', { name: 'dock.layout' }));
  const auto = await screen.findByRole('menuitemradio', { name: 'dock.layout_auto' });
  expect(auto).toHaveAttribute('aria-checked', 'true');
  for (const name of ['landscape', 'portrait', 'script', 'picture'])
    expect(screen.getByRole('menuitemradio', { name: `dock.layout_${name}` })).toBeTruthy();
  fireEvent.click(screen.getByRole('menuitemradio', { name: 'dock.layout_script' }));
  expect(dubLayoutChoice.state).toBe('script');
  expect(dubDock.store.state.layout).toEqual(
    expect.objectContaining({ kind: 'split', dir: 'row' }),
  );
  expect(panelIds(dubDock.store.state.layout)).toEqual(panelIds(dubLayoutFor('script')));
  expect(localStorage.getItem('voicestudio.dub-dock.preset')).toBe('script');
});

it('marks no arrangement once the panels were dragged into one of the user’s own', async () => {
  act(() => dubDock.update(dubLayoutFor('portrait')));
  render(<DubLayoutMenu />);
  fireEvent.click(screen.getByRole('button', { name: 'dock.layout' }));
  await screen.findByRole('menuitemradio', { name: 'dock.layout_auto' });
  expect(screen.queryByRole('menuitemradio', { checked: true })).toBeNull();
  // Picking one takes the arrangement back from the dragged one.
  fireEvent.click(screen.getByRole('menuitemradio', { name: 'dock.layout_auto' }));
  expect(dubDock.store.state.custom).toBe(false);
});

it('keeps Review off by default and remembers the explicit choice', async () => {
  render(<DubLayoutMenu />);
  fireEvent.click(screen.getByRole('button', { name: 'dock.layout' }));
  const review = await screen.findByRole('menuitemcheckbox', { name: 'dub.review_panel' });
  expect(review).toHaveAttribute('aria-checked', 'false');
  fireEvent.click(review);
  expect(localStorage.getItem('voicestudio.dub-dock.review')).toBe('true');
  fireEvent.click(review);
  expect(localStorage.getItem('voicestudio.dub-dock.review')).toBeNull();
});
