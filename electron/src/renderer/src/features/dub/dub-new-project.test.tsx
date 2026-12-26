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
vi.mock('./dub-save-project', () => ({ DubSaveProject: () => null }));
vi.mock('./dub-project-switcher', () => ({ DubProjectSwitcher: () => null }));
vi.mock('./dub-layout-menu', () => ({ DubLayoutMenu: () => null }));
vi.mock('../clone/confirm-dialog', () => ({ ConfirmDialog: () => null }));

import { useStore } from '@tanstack/react-store';
import { ProjectLauncher } from '../projects/project-launcher';
import { dubNewProjectOpen, setDubNewProjectOpen } from './dub-new-project';
import { DubProjectNavigation, type DubProjectNavigationProps } from './dub-project-navigation';

afterEach(() => {
  cleanup();
  setDubNewProjectOpen(false);
});

type Props = Partial<Record<keyof DubProjectNavigationProps, unknown>>;

/** The title bar as the page wires it: the question lives outside the page. */
function Page(props: Props) {
  const open = useStore(dubNewProjectOpen);
  return (
    <DubProjectNavigation
      {...({
        session: { jobId: 'job' },
        longform: {},
        profiles: {},
        projectSetupToggle: { current: null },
        switchProjectToggle: { current: null },
        projectLocked: false,
        savingBeforeNew: false,
        newProjectOpen: open,
        setNewProjectOpen: setDubNewProjectOpen,
        ...props,
      } as unknown as DubProjectNavigationProps)}
    />
  );
}

const question = () => screen.queryByText('projectActions.new_confirm');

it('asks about a new project when the launcher is used with a dub open', async () => {
  const launcher = render(<ProjectLauncher />);
  fireEvent.click(screen.getByRole('link', { name: /nav\.dub/ }));
  launcher.unmount();
  const page = render(<Page />);
  expect(await screen.findByText('projectActions.new_confirm')).toBeInTheDocument();
  // A page rebuilt because its project was deleted keeps the question.
  page.unmount();
  render(<Page />);
  expect(await screen.findByText('projectActions.new_confirm')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'common.cancel' }));
  expect(dubNewProjectOpen.state).toBe(false);
});

it('leaves this window alone when the click opens another one', () => {
  render(<ProjectLauncher />);
  for (const key of ['ctrlKey', 'metaKey', 'shiftKey'])
    fireEvent.click(screen.getByRole('link', { name: /nav\.dub/ }), { [key]: true });
  fireEvent.click(screen.getByRole('link', { name: /nav\.stories/ }));
  expect(dubNewProjectOpen.state).toBe(false);
});

it.each<[string, Props]>([
  ['nothing is open', { session: { jobId: null } }],
  ['the dub is working', { projectLocked: true }],
])('drops the question while %s', (_, props) => {
  render(<Page {...props} />);
  expect(question()).toBeNull(); // the sidebar only returns to the dub
  act(() => setDubNewProjectOpen(true));
  expect(question()).toBeNull();
  expect(dubNewProjectOpen.state).toBe(false);
});

it('names the new project button in words', () => {
  render(<Page />);
  expect(screen.getByRole('button', { name: 'projectActions.new' })).toHaveTextContent(
    'projectActions.new',
  );
});
