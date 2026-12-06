import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import {
  DubInspector,
  DubInspectorSection,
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

// A tall window has room for every pane: they stack beside an icon rail that
// jumps to a section, instead of hiding all but one behind tabs.
it('stacks every pane beside a jump rail on a tall window', () => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query === '(min-height: 60rem)',
    addEventListener() {},
    removeEventListener() {},
  }));
  const scrolled: string[] = [];
  vi.spyOn(HTMLElement.prototype, 'scrollIntoView').mockImplementation(function (
    this: HTMLElement,
  ) {
    scrolled.push(this.dataset.pane ?? '');
  });
  try {
    render(<DubInspector label="Project setup" panes={panes} />);
    expect(screen.queryByRole('tablist')).toBeNull();
    for (const body of ['source body', 'text body', 'cast body'])
      expect(screen.getByText(body)).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Cast' })).toBeTruthy();
    const rail = screen.getByRole('navigation', { name: 'Project setup' });
    fireEvent.click(within(rail).getByRole('button', { name: 'Cast' }));
    expect(scrolled).toEqual(['cast']);
    expect(dubInspectorTab.state).toBe('cast');
    // The guide asking for a pane scrolls to it too.
    act(() => openDubInspector('source'));
    expect(scrolled).toEqual(['cast', 'source']);
  } finally {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

// A stacked pane already names itself, so a section with the same title must
// not say it again; tabs show no pane heading, so there the section keeps it.
it('never repeats a stacked pane title in its first section', () => {
  const titled: DubInspectorPane[] = [
    {
      ...panes[0],
      content: (
        <>
          <DubInspectorSection title="Prepare source">
            <p>rows</p>
          </DubInspectorSection>
          <DubInspectorSection title="Advanced">
            <p>more</p>
          </DubInspectorSection>
        </>
      ),
    },
  ];
  const tall = (matches: boolean) =>
    vi.stubGlobal('matchMedia', () => ({
      matches,
      addEventListener() {},
      removeEventListener() {},
    }));
  try {
    tall(true);
    const { unmount } = render(<DubInspector label="Project setup" panes={titled} />);
    expect(screen.getAllByText('Prepare source')).toHaveLength(1);
    expect(screen.getByText('Advanced')).toBeVisible();
    unmount();
    tall(false);
    render(<DubInspector label="Project setup" panes={titled} />);
    expect(screen.getByRole('heading', { name: 'Prepare source' })).toBeTruthy();
  } finally {
    vi.unstubAllGlobals();
  }
});
