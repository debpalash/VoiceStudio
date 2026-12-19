import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
const projects = vi.hoisted(() => ({
  saved: [] as unknown[],
  takes: [] as unknown[],
  dubs: [] as unknown[],
  navigate: vi.fn(),
}));
const browser = vi.hoisted(() => ({ open: vi.fn(async () => {}) }));
const files = vi.hoisted(() => ({ openExternal: vi.fn(async () => {}) }));
vi.mock('@/components/bridge', () => ({
  getBridge: () => ({ browser, files, app: { version: '0.0.0-test', isDev: false } }),
  appVersion: () => '0.0.0-test',
}));

vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children, ...props }: { to: string; children: ReactNode }) => (
    <a href={to} {...props}>
      {children}
    </a>
  ),
  useNavigate: () => projects.navigate,
}));
vi.mock('@tanstack/react-query', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@tanstack/react-query')>()),
  useQuery: (options: { queryKey?: readonly unknown[] }) => ({
    data:
      options.queryKey?.[0] === 'longform-projects'
        ? projects.saved
        : options.queryKey?.[0] === 'projects'
          ? projects.dubs
          : [],
  }),
}));
vi.mock('@/hooks/use-history', () => ({ useHistory: () => ({ data: projects.takes }) }));
vi.mock('@/hooks/use-profiles', () => ({ useProfiles: () => ({ data: [] }) }));
vi.mock('@/components/app-shell/workspace-header', () => ({
  WorkspaceHeader: ({ children }: { children: ReactNode }) => <header>{children}</header>,
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
import { HomePage } from './home-page';
import { SPONSORS } from '@shared/config/sponsors';
import { DISCORD_URL, EMAIL, REPO_URL } from '@shared/utils/contactLinks';
import { homeContributors } from './home-contributors-data';
import { HOME_CONTRIBUTOR_SLOTS } from './home-contributors';
import en from '@/i18n/locales/en.json';
import { blankLongformDraft, longformSession } from '@/features/longform/longform-session';
import {
  clearDubInputFiles,
  dubInputSelection,
  setDubInputSelection,
} from '@/features/dub/dub-input-selection';

afterEach(() => {
  cleanup();
  localStorage.clear();
  projects.saved = [];
  projects.takes = [];
  projects.dubs = [];
  projects.navigate.mockClear();
  clearDubInputFiles();
  longformSession.setState((state) => ({ ...state, active: null }));
  vi.useRealTimers();
});

it('opens the running version’s notes from the home banner', async () => {
  render(<HomePage />);
  const trigger = screen.getByRole('button', { name: /update\.whats_new/ });
  expect(trigger).toHaveTextContent('app.version');
  fireEvent.click(trigger);
  expect(await screen.findByRole('dialog', { name: 'updates.notes_for' })).toBeInTheDocument();
  const releases = await screen.findByRole('link', { name: 'updates.open_releases' });
  expect(releases).toHaveAttribute('href', 'https://github.com/debpalash/VoiceStudio/releases');
  expect(files.openExternal).not.toHaveBeenCalled();
});

it('links the Home community panel to Support, each current sponsor and the project contacts', () => {
  render(<HomePage />);
  for (const [name, url] of [
    ['donate.hero_title', '/settings/support'],
    ['support.sourceCode', REPO_URL],
    ['support.join_discord', DISCORD_URL],
    ['contact.email', 'mailto:' + EMAIL],
    ...SPONSORS.map(({ name, url }) => [name, url]),
  ]) {
    expect(screen.getByRole('link', { name })).toHaveAttribute('href', url);
  }
});

it('marks each project contact with its own icon', () => {
  render(<HomePage />);
  for (const name of ['support.sourceCode', 'support.join_discord', 'contact.email']) {
    const link = screen.getByRole('link', { name });
    // The brand or mail mark says where it goes; no generic external arrow beside it.
    expect(link.querySelectorAll('svg')).toHaveLength(1);
    expect(link.querySelector('svg')).toHaveAttribute('data-slot', 'contact-icon');
  }
});

it('offers to hide the hero after three different profiles, until the next version', () => {
  const { unmount } = render(<HomePage />);
  const others = homeContributors.filter(
    ({ login }) => login !== 'debpalash' && login !== 'velixio',
  );
  const open = (login: string) =>
    fireEvent.click(screen.getByRole('link', { name: `GitHub · @${login}` }));
  open(others[0].login);
  open(others[0].login);
  open(others[1].login);
  fireEvent.click(screen.getByRole('link', { name: 'homeUi.allContributors' }));
  expect(screen.queryByRole('button', { name: /homeUi\.hideUntilUpdate/ })).toBeNull();
  open(others[2].login);
  fireEvent.click(screen.getByRole('button', { name: /homeUi\.hideUntilUpdate/ }));
  expect(screen.queryByText('homeUi.subtitle')).toBeNull();
  expect(screen.getByRole('heading', { name: 'homeUi.title' })).toHaveClass('sr-only');
  unmount();

  render(<HomePage />);
  expect(screen.queryByText('homeUi.subtitle')).toBeNull();
  cleanup();
  localStorage.setItem('voicestudio.home.heroHiddenFor', '0.0.0-older');
  render(<HomePage />);
  expect(screen.getByText('homeUi.subtitle')).toBeVisible();
  expect(screen.queryByRole('button', { name: /homeUi\.hideUntilUpdate/ })).toBeNull();
});

it('adds snow in winter and Santa only in Christmas week', () => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(2027, 0, 10));
  const { unmount } = render(<HomePage />);
  expect(screen.getByTestId('home-snow')).toBeInTheDocument();
  expect(screen.queryByTestId('home-christmas')).toBeNull();
  unmount();
  vi.setSystemTime(new Date(2026, 11, 24));
  render(<HomePage />);
  expect(screen.getByTestId('home-christmas')).toHaveTextContent('homeUi.hoHoHo');
  cleanup();
  vi.setSystemTime(new Date(2026, 6, 1));
  render(<HomePage />);
  expect(screen.queryByTestId('home-snow')).toBeNull();
});

it('keeps the heading and description together beside the contributor artwork', () => {
  render(<HomePage />);
  const heading = screen.getByRole('heading', { name: 'homeUi.title' });
  const description = screen.getByText('homeUi.subtitle');
  const copy = heading.parentElement!;
  expect(copy).toContainElement(description);
  expect(copy.querySelector('.home-contributors')).toBeNull();
  expect(copy.nextElementSibling).toHaveClass('home-contributors');
});

it('previews the official website only when the title is clicked', () => {
  browser.open.mockClear();
  render(<HomePage />);
  const title = screen.getByRole('link', { name: 'homeUi.title' });
  expect(en.homeUi.title).toBe('VoiceStudio.sh Open Source');
  expect(title).toHaveAttribute('href', 'https://voicestudio.sh');
  fireEvent.mouseEnter(title);
  expect(browser.open).not.toHaveBeenCalled();
  fireEvent.click(title);
  expect(browser.open).toHaveBeenCalledWith('https://voicestudio.sh');
});

it('names the feature Dubbing consistently while preserving the existing route', () => {
  expect(en.dubWorkspace.title).toBe('Dubbing');
  expect(en.nav.dub).toBe('Dubbing');
  render(<HomePage />);
  expect(screen.getByRole('link', { name: /dubWorkspace.title/ })).toHaveAttribute('href', '/dub');
});

it('credits qualifying contributors and opens their GitHub profiles externally', () => {
  render(<HomePage />);
  const credits = screen.getAllByRole('listitem');
  expect(
    Array.from(document.querySelectorAll('[data-core-maintainer]'), (badge) =>
      badge.getAttribute('data-core-maintainer'),
    ),
  ).toEqual(['debpalash', 'velixio']);
  const shown = homeContributors.slice(0, 2 + HOME_CONTRIBUTOR_SLOTS - 1);
  expect(credits).toHaveLength(shown.length + 1);
  expect(Array.from(document.querySelectorAll('.home-contributors-core li img')).length).toBe(2);
  expect(document.querySelectorAll('.home-contributors-rest li')).toHaveLength(
    Math.min(homeContributors.length - 2, HOME_CONTRIBUTOR_SLOTS - 1) + 1,
  );
  expect(homeContributors.every((person) => person.commits > 10)).toBe(true);
  const all = screen.getByRole('link', { name: 'homeUi.allContributors' });
  expect(all).toHaveAttribute(
    'href',
    'https://github.com/debpalash/VoiceStudio/graphs/contributors',
  );
  fireEvent.click(all);
  expect(files.openExternal).toHaveBeenCalledWith(
    'https://github.com/debpalash/VoiceStudio/graphs/contributors',
  );
  for (const { login } of shown) {
    if (login === 'debpalash' || login === 'velixio') continue;
    const profile = screen.getByRole('link', { name: `GitHub · @${login}` });
    expect(profile).toHaveAttribute('href', `https://github.com/${login}`);
    expect(profile.querySelector('img')?.src).not.toMatch(/^https?:\/\/(avatars|github)/);
    fireEvent.click(profile);
    expect(files.openExternal).toHaveBeenCalledWith(`https://github.com/${login}`);
  }
});

it('opens both creator profiles from the accessible avatar card', async () => {
  render(<HomePage />);
  fireEvent.click(screen.getByRole('button', { name: '@debpalash' }));
  const github = await screen.findByRole('link', { name: 'GitHub @debpalash' });
  const x = screen.getByRole('link', { name: 'X @idebpalash' });
  expect(screen.getByRole('link', { name: 'homeUi.website palash.dev' })).toHaveAttribute(
    'href',
    'https://palash.dev',
  );
  expect(screen.getByText('homeUi.creatorCoreTeam')).toBeVisible();
  expect(screen.getByText('homeUi.maintainerPalash')).toBeVisible();
  expect(screen.getAllByText('homeUi.follow')).toHaveLength(2);
  expect(github).toHaveAttribute('href', 'https://github.com/debpalash');
  expect(x).toHaveAttribute('href', 'https://x.com/idebpalash');
  fireEvent.click(github);
  expect(files.openExternal).toHaveBeenCalledWith('https://github.com/debpalash');
  fireEvent.click(x);
  expect(files.openExternal).toHaveBeenCalledWith('https://x.com/idebpalash');
});

it('gives velixio the same hover card as the creator', async () => {
  render(<HomePage />);
  fireEvent.click(screen.getByRole('button', { name: '@velixio' }));
  const github = await screen.findByRole('link', { name: 'GitHub @velixio' });
  expect(github).toHaveAttribute('href', 'https://github.com/velixio');
  expect(screen.getByText('homeUi.maintainerShimul')).toBeVisible();
  expect(screen.getByRole('link', { name: 'homeUi.website shimul.me' })).toHaveAttribute(
    'href',
    'https://shimul.me',
  );
  expect(screen.getByRole('link', { name: 'X @shimuldn' })).toHaveAttribute(
    'href',
    'https://x.com/shimuldn',
  );
});

it('separates three primary creation actions and describes all ten destinations', () => {
  render(<HomePage />);
  const clone = screen.getByRole('link', { name: /nav.clone/ });
  const primary = clone.parentElement!;
  expect(Array.from(primary.querySelectorAll('a'), (a) => a.getAttribute('href'))).toEqual([
    '/clone',
    '/design',
    '/dub',
  ]);
  expect(document.querySelectorAll('.home-destinations--secondary a')).toHaveLength(7);
  const icons = document.querySelectorAll('svg.home-feature-svg');
  expect(icons).toHaveLength(10);
  expect(screen.getByRole('link', { name: /music.make/ })).toHaveAttribute('href', '/music/create');
  icons.forEach((icon) => expect(icon).toHaveAttribute('aria-hidden', 'true'));
  for (const key of ['design', 'dub', 'stories', 'audiobook', 'transcribe']) {
    expect(screen.getByText('homeUi.' + key)).toBeVisible();
  }
  expect(screen.queryByText('demo.dictation_lede')).not.toBeInTheDocument();
  expect(screen.queryByText('dub.supported_formats')).not.toBeInTheDocument();
  expect(screen.queryByText('clone.history_title')).not.toBeInTheDocument();
  expect(screen.queryByText('0')).not.toBeInTheDocument();
});

it.each([true, false])(
  'opens a saved Home project only when longform is idle: active=%s',
  async (active) => {
    const draft = {
      ...blankLongformDraft(),
      title: 'Saved synthetic book',
      script: 'Preserved saved manuscript',
    };
    projects.saved = [
      { id: 'saved', name: 'Saved synthetic book', mode: 'audiobook', updatedAt: 1, draft },
    ];
    longformSession.setState((state) => ({ ...state, active: active ? 'stories' : null }));
    render(<HomePage />);
    fireEvent.click(screen.getByRole('button', { name: /Saved synthetic book/ }));
    if (active) {
      await waitFor(() =>
        expect(screen.getByRole('alert')).toHaveTextContent('audiobook.blocked.busy'),
      );
      expect(projects.navigate).not.toHaveBeenCalled();
      expect(longformSession.state.drafts.audiobook.script).not.toBe('Preserved saved manuscript');
    } else {
      // Opening replaces the working draft, so nothing changes until confirmed.
      expect(await screen.findByText('projectActions.open')).toBeInTheDocument();
      expect(longformSession.state.drafts.audiobook.script).not.toBe('Preserved saved manuscript');
      fireEvent.click(screen.getByRole('button', { name: 'common.confirm' }));
      await waitFor(() => expect(projects.navigate).toHaveBeenCalledWith({ to: '/audiobook' }));
      expect(longformSession.state.drafts.audiobook.script).toBe('Preserved saved manuscript');
    }
  },
);

it('keeps the working draft and stays on Home when the project open is cancelled', async () => {
  const draft = { ...blankLongformDraft(), script: 'Saved manuscript' };
  projects.saved = [{ id: 'saved', name: 'Saved book', mode: 'audiobook', updatedAt: 1, draft }];
  const before = longformSession.state.drafts.audiobook.script;
  render(<HomePage />);
  fireEvent.click(screen.getByRole('button', { name: /Saved book/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'common.cancel' }));
  await waitFor(() => expect(screen.queryByText('projectActions.open')).toBeNull());
  expect(projects.navigate).not.toHaveBeenCalled();
  expect(longformSession.state.drafts.audiobook.script).toBe(before);
});

it('uses compact YouTube titles in both resume and recent project actions', () => {
  projects.dubs = [
    { id: 'latest', name: 'https://www.youtube.com/watch?v=pf5tXJZM1Rw', updated_at: 1735689600 },
    { id: 'prior', name: 'https://youtu.be/abcdefghijk', updated_at: 1735689500 },
  ];
  render(<HomePage />);
  expect(screen.getByRole('button', { name: /YouTube · pf5tXJZM1Rw/ })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /YouTube · abcdefghijk/ })).toBeInTheDocument();
});

it('warns before a saved dub replaces staged input and keeps it if canceled', async () => {
  projects.dubs = [{ id: 'saved', name: 'Saved dub', updated_at: 1735689600 }];
  const media = new File(['audio'], 'new.wav', { type: 'audio/wav' });
  setDubInputSelection({ media });
  render(<HomePage />);
  fireEvent.click(screen.getByRole('button', { name: /Saved dub/ }));
  expect(await screen.findByText('projectActions.open_discard_inputs')).toBeInTheDocument();
  expect(dubInputSelection.state.media).toBe(media);
  fireEvent.click(screen.getByRole('button', { name: 'common.cancel' }));
  await waitFor(() => expect(screen.queryByText('projectActions.open_discard_inputs')).toBeNull());
  expect(dubInputSelection.state.media).toBe(media);
  expect(projects.navigate).not.toHaveBeenCalled();
});

it('puts creation first for an empty library and keeps the credits below the workflows', () => {
  render(<HomePage />);
  const start = screen.getByRole('heading', { name: 'homeUi.startCreating' });
  const credits = screen.getByRole('heading', { name: 'homeUi.title' });
  expect(start.compareDocumentPosition(credits) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.queryByRole('heading', { name: 'homeUi.continueWorking' })).toBeNull();
});

it.each([
  { mode: 'design', route: '/design' },
  { mode: 'clone', route: '/clone' },
])('resumes the newer $mode take across mixed timestamp formats', async ({ mode, route }) => {
  projects.dubs = [{ id: 'dub', name: 'Older dub', updated_at: 1735689600 }];
  projects.saved = [
    { id: 'book', name: 'Older book', mode: 'audiobook', updatedAt: 1735776000000 },
  ];
  projects.takes = [
    { id: 'old', text: 'Old take', mode, created_at: 1735603200 },
    { id: 'new', text: 'New take', mode, created_at: '2025-01-03T00:00:00Z' },
    { id: 'effect', text: 'Thunder', mode: 'sfx', created_at: '2025-01-04T00:00:00Z' },
    { id: 'conversion', text: 'Converted', mode: 'convert', created_at: '2025-01-05T00:00:00Z' },
  ];
  render(<HomePage />);
  fireEvent.click(screen.getByRole('button', { name: /common.resume.*New take/ }));
  await waitFor(() => expect(projects.navigate).toHaveBeenCalledWith({ to: route }));
});

it('features the newer project once ahead of an older take', () => {
  projects.saved = [
    { id: 'book', name: 'Latest book', mode: 'audiobook', updatedAt: 1735862400000 },
  ];
  projects.takes = [{ id: 'old', text: 'Old take', mode: 'clone', created_at: 1735603200 }];
  render(<HomePage />);
  expect(screen.getByRole('button', { name: /common.resume.*Latest book/ })).toBeVisible();
  expect(screen.getAllByText('Latest book')).toHaveLength(1);
});
