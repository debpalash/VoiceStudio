import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import {
  DubInspector,
  dubInspectorTab,
  openDubInspector,
  type DubInspectorPane,
} from './dub-inspector';
import { FilmIcon, LanguagesIcon, UsersIcon } from 'lucide-react';

afterEach(() => openDubInspector('text'));

const panes: DubInspectorPane[] = [
  {
    id: 'source',
    icon: FilmIcon,
    label: 'Source',
    title: 'Prepare source',
    content: <p>source body</p>,
  },
  { id: 'text', icon: LanguagesIcon, label: 'Text', title: 'Dub into', content: <p>text body</p> },
  {
    id: 'cast',
    icon: UsersIcon,
    label: 'Cast',
    title: 'Cast',
    badge: 3,
    content: <p>cast body</p>,
  },
];

it('shows one pane at a time behind an icon tab bar, never an accordion', () => {
  const { container } = render(<DubInspector label="Project setup" panes={panes} />);
  expect(container.querySelector('details')).toBeNull();
  expect(screen.getByRole('tablist', { name: 'Project setup' })).toBeTruthy();
  expect(screen.getByRole('tab', { name: 'Dub into' }).getAttribute('aria-selected')).toBe('true');
  expect(screen.getByText('text body')).toBeTruthy();
  expect(screen.getByText('source body').closest('[role=tabpanel]')!.hasAttribute('hidden')).toBe(
    true,
  );
  fireEvent.click(screen.getByRole('tab', { name: 'Cast' }));
  expect(dubInspectorTab.state).toBe('cast');
  expect(screen.getByText('cast body').closest('[role=tabpanel]')!.hasAttribute('hidden')).toBe(
    false,
  );
});

it('moves between tabs with the arrow, Home and End keys', () => {
  render(<DubInspector label="Project setup" panes={panes} />);
  const text = screen.getByRole('tab', { name: 'Dub into' });
  fireEvent.keyDown(text, { key: 'ArrowRight' });
  expect(dubInspectorTab.state).toBe('cast');
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Cast' }), { key: 'ArrowRight' });
  expect(dubInspectorTab.state).toBe('source');
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Prepare source' }), { key: 'End' });
  expect(dubInspectorTab.state).toBe('cast');
  expect(document.activeElement).toBe(screen.getByRole('tab', { name: 'Cast' }));
});

it('swaps the arrow keys in a right-to-left layout', () => {
  render(
    <div dir="rtl" style={{ direction: 'rtl' }}>
      <DubInspector label="Project setup" panes={panes} />
    </div>,
  );
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Dub into' }), { key: 'ArrowLeft' });
  expect(dubInspectorTab.state).toBe('cast');
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Cast' }), { key: 'ArrowRight' });
  expect(dubInspectorTab.state).toBe('text');
});

it('falls back to the first pane when the chosen one is not offered', () => {
  act(() => openDubInspector('timing'));
  render(<DubInspector label="Project setup" panes={panes} />);
  expect(screen.getByRole('tab', { name: 'Prepare source' }).getAttribute('aria-selected')).toBe(
    'true',
  );
});

it('follows the guide: a new next step opens its pane', async () => {
  const { useInspectorFollowsGuide } = await import('./dub-inspector');
  const Follow = ({ step }: { step: 'source' | 'text' | 'voice' | 'audio' }) => {
    useInspectorFollowsGuide(step);
    return null;
  };
  const { rerender } = render(<Follow step="source" />);
  expect(dubInspectorTab.state).toBe('source');
  rerender(<Follow step="voice" />);
  expect(dubInspectorTab.state).toBe('cast');
  // Audio is planned above the panes, so the user's pane stays.
  rerender(<Follow step="audio" />);
  expect(dubInspectorTab.state).toBe('cast');
});

it('does not follow a step a running job only borrows', async () => {
  const { useInspectorFollowsGuide } = await import('./dub-inspector');
  const Follow = ({ step, running }: { step: 'source' | 'text'; running?: boolean }) => {
    useInspectorFollowsGuide(step, running);
    return null;
  };
  const { rerender } = render(<Follow step="text" />);
  act(() => openDubInspector('source'));
  // An import runs as "source", then settles back on the same "text" step.
  rerender(<Follow step="source" running />);
  rerender(<Follow step="text" />);
  expect(dubInspectorTab.state).toBe('source');
});
