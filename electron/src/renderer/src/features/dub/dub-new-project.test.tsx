import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, to, onClick, ...props }: any) => (
    <a
      {...props}
      href={to}
      onClick={(event) => {
        event.preventDefault();
        onClick?.(event);
      }}
    >
      {children}
    </a>
  ),
}));
vi.mock('./dub-input-selection', () => ({ dubInputSelection: { state: {} } }));
vi.mock('./dub-save-project', () => ({ DubSaveProject: () => null }));
vi.mock('./dub-project-switcher', () => ({ DubProjectSwitcher: () => null }));
vi.mock('./dub-layout-menu', () => ({ DubLayoutMenu: () => null }));
vi.mock('../clone/confirm-dialog', () => ({ ConfirmDialog: () => null }));

import { ProjectLauncher } from '../projects/project-launcher';
import { dubNewProjectRequest, requestNewDubProject } from './dub-new-project';
import { DubProjectNavigation, type DubProjectNavigationProps } from './dub-project-navigation';

afterEach(() => {
  cleanup();
  dubNewProjectRequest.setState(() => false);
});

function open(props: Partial<Record<keyof DubProjectNavigationProps, unknown>> = {}) {
  const setNewProjectOpen = vi.fn();
  render(
    <DubProjectNavigation
      {...({
        session: { jobId: 'job' },
        longform: {},
        profiles: {},
        projectSetupToggle: { current: null },
        switchProjectToggle: { current: null },
        newProjectOpen: false,
        projectLocked: false,
        setNewProjectOpen,
        ...props,
      } as unknown as DubProjectNavigationProps)}
    />,
  );
  return setNewProjectOpen;
}

it('asks about a new project when the launcher is used with a dub open', () => {
  render(<ProjectLauncher />);
  fireEvent.click(screen.getByRole('link', { name: /nav\.dub/ }));
  expect(dubNewProjectRequest.state).toBe(true);
  expect(open()).toHaveBeenCalledWith(true);
  expect(dubNewProjectRequest.state).toBe(false);
});

it('asks when the kept dubbing page is already there', () => {
  const setNewProjectOpen = open();
  expect(setNewProjectOpen).not.toHaveBeenCalled(); // the sidebar only returns to the dub
  act(requestNewDubProject);
  expect(setNewProjectOpen).toHaveBeenCalledWith(true);
});

it.each([
  ['nothing is open', { session: { jobId: null } }],
  ['the dub is working', { projectLocked: true }],
])('does not ask while %s', (_, props) => {
  const setNewProjectOpen = open(props);
  act(requestNewDubProject);
  expect(setNewProjectOpen).not.toHaveBeenCalled();
  expect(dubNewProjectRequest.state).toBe(false);
});

it('names the new project button in words', () => {
  open();
  expect(screen.getByRole('button', { name: 'projectActions.new' })).toHaveTextContent(
    'projectActions.new',
  );
});
