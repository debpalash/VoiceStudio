// @vitest-environment node
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { EventEmitter } from 'node:events';
import { browserCandidates, listInstalledBrowsers, openInBrowser } from './installed-browsers';

const mocks = vi.hoisted(() => ({ access: vi.fn(), stat: vi.fn(), spawn: vi.fn(), external: vi.fn() }));
vi.mock('node:fs/promises', () => ({ access: mocks.access, stat: mocks.stat }));
vi.mock('node:child_process', () => ({ spawn: mocks.spawn }));
vi.mock('node:os', async (importOriginal) => ({
  ...(await importOriginal<typeof import('node:os')>()),
  homedir: () => '/Users/browser-user',
}));
vi.mock('electron', () => ({ shell: { openExternal: mocks.external } }));
const platform = Object.getOwnPropertyDescriptor(process, 'platform')!;
afterEach(() => {
  Object.defineProperty(process, 'platform', platform);
  vi.unstubAllEnvs();
});
beforeEach(() => {
  vi.clearAllMocks();
  vi.stubEnv('LOCALAPPDATA', 'C:/Users/User/AppData/Local');
  mocks.access.mockRejectedValue(new Error('missing'));
  mocks.stat.mockImplementation(async (path: string) => ({
    isFile: () => !path.endsWith('.app'),
    isDirectory: () => path.endsWith('.app'),
  }));
});

it('discovers native locations on all three platforms regardless of test host', () => {
  expect(
    browserCandidates(
      'win32',
      { LOCALAPPDATA: 'C:\\Users\\User\\AppData\\Local', ProgramFiles: 'C:\\Program Files' },
      'C:\\Users\\User',
    ),
  ).toContainEqual({
    id: 'edge',
    name: 'Microsoft Edge',
    path: 'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
  });
  expect(browserCandidates('darwin', {}, '/Users/user')).toContainEqual({
    id: 'chrome',
    name: 'Google Chrome',
    path: '/Users/user/Applications/Google Chrome.app',
  });
  const linux = browserCandidates('linux', { PATH: '/usr/bin:.:relative:/snap/bin' }, '/home/user');
  expect(linux).toContainEqual({
    id: 'chromium',
    name: 'Chromium',
    path: '/snap/bin/chromium-browser',
  });
  expect(linux.every((candidate) => candidate.path.startsWith('/'))).toBe(true);
});

it('lists only installed browsers, deduplicates them, and hides executable paths', async () => {
  mocks.access.mockImplementation(async (path: string) => {
    if (!/google[\\/ -]chrome/i.test(path)) throw new Error('missing');
  });
  expect(await listInstalledBrowsers()).toEqual([{ id: 'chrome', name: 'Google Chrome' }]);
});

it('always supports the default browser and rejects arbitrary executables and schemes', async () => {
  await openInBrowser('default', 'https://voicestudio.sh');
  expect(mocks.external).toHaveBeenCalledWith('https://voicestudio.sh/');
  await expect(openInBrowser('cmd.exe', 'https://example.com')).rejects.toThrow();
  await expect(openInBrowser('default', 'file:///private')).rejects.toThrow();
  expect(mocks.spawn).not.toHaveBeenCalled();
});

it('passes URLs as a single argument to a detected browser without a command shell', async () => {
  mocks.access.mockImplementation(async (path: string) => {
    if (!/google[\\/ -]chrome/i.test(path)) throw new Error('missing');
  });
  mocks.spawn.mockImplementation(() => {
    const child = Object.assign(new EventEmitter(), { unref: vi.fn() });
    queueMicrotask(() => {
      child.emit('spawn');
      child.emit('exit', 0, null);
    });
    return child;
  });
  await openInBrowser('chrome', 'https://example.com/?q=$(unsafe)&a=2');
  const [, args, options] = mocks.spawn.mock.calls[0];
  expect(args.at(-1)).toBe('https://example.com/?q=$(unsafe)&a=2');
  expect(options.shell).not.toBe(true);
  expect(options.windowsHide).toBe(true);
});


it.each([
  [1, null],
  [null, 'SIGTERM'],
] as const)('rejects a failed macOS browser launcher (%s, %s)', async (code, signal) => {
  Object.defineProperty(process, 'platform', { value: 'darwin' });
  mocks.access.mockResolvedValue(undefined);
  mocks.spawn.mockImplementation(() => {
    const child = Object.assign(new EventEmitter(), { unref: vi.fn() });
    queueMicrotask(() => {
      child.emit('spawn');
      child.emit('exit', code, signal);
    });
    return child;
  });
  await expect(openInBrowser('chrome', 'https://example.com')).rejects.toThrow();
});

it('waits for successful macOS launcher completion', async () => {
  Object.defineProperty(process, 'platform', { value: 'darwin' });
  mocks.access.mockResolvedValue(undefined);
  const child = Object.assign(new EventEmitter(), { unref: vi.fn() });
  mocks.spawn.mockReturnValue(child);
  let completed = false;
  const opening = openInBrowser('chrome', 'https://example.com').then(() => {
    completed = true;
  });
  await vi.waitFor(() => expect(mocks.spawn).toHaveBeenCalled());
  child.emit('spawn');
  await new Promise<void>((resolve) => setImmediate(resolve));
  expect(completed).toBe(false);
  child.emit('exit', 0, null);
  await opening;
  expect(completed).toBe(true);
});

// A faked Linux host needs a POSIX PATH: on a Windows runner the real one
// splits on ':' into no absolute directories, so no browser is found.
const fakeHost = (host: NodeJS.Platform) => {
  Object.defineProperty(process, 'platform', { value: host });
  if (host === 'linux') vi.stubEnv('PATH', '/usr/bin');
};

it.each(['win32', 'linux'] as const)('resolves a direct %s browser launch before exit', async (host) => {
  fakeHost(host);
  mocks.access.mockResolvedValue(undefined);
  const child = Object.assign(new EventEmitter(), { unref: vi.fn() });
  mocks.spawn.mockImplementation(() => {
    queueMicrotask(() => child.emit('spawn'));
    return child;
  });
  await openInBrowser('chrome', 'https://example.com');
  expect(child.unref).toHaveBeenCalled();
});

it.each(['darwin', 'win32', 'linux'] as const)('reports %s spawn errors', async (host) => {
  fakeHost(host);
  mocks.access.mockResolvedValue(undefined);
  mocks.spawn.mockImplementation(() => {
    const child = Object.assign(new EventEmitter(), { unref: vi.fn() });
    queueMicrotask(() => child.emit('error', new Error('launch refused')));
    return child;
  });
  await expect(openInBrowser('chrome', 'https://example.com')).rejects.toThrow('launch refused');
});


it.each(['linux', 'win32', 'darwin'] as const)(
  'does not list or launch a %s browser candidate with the wrong file type',
  async (host) => {
    fakeHost(host);
    mocks.access.mockResolvedValue(undefined);
    mocks.stat.mockResolvedValue({
      isFile: () => host === 'darwin',
      isDirectory: () => host !== 'darwin',
    });
    expect(await listInstalledBrowsers()).toEqual([]);
    await expect(openInBrowser('firefox', 'https://example.com')).rejects.toThrow(
      'Browser is no longer installed',
    );
    expect(mocks.spawn).not.toHaveBeenCalled();
  },
);

it('ignores a candidate that disappears between access and stat', async () => {
  fakeHost('linux');
  mocks.access.mockResolvedValue(undefined);
  mocks.stat.mockRejectedValue(Object.assign(new Error('removed'), { code: 'ENOENT' }));
  expect(await listInstalledBrowsers()).toEqual([]);
});


it.each([
  ['arc', 'Arc', 'Arc.app'],
  ['safari', 'Safari', 'Safari.app'],
])('discovers and opens the per-user %s app', async (id, name, bundle) => {
  fakeHost('darwin');
  const path = '/Users/browser-user/Applications/' + bundle;
  mocks.access.mockImplementation(async (candidate: string) => {
    if (candidate !== path) throw new Error('missing');
  });
  expect(await listInstalledBrowsers()).toEqual([{ id, name }]);
  mocks.spawn.mockImplementation(() => {
    const child = Object.assign(new EventEmitter(), { unref: vi.fn() });
    queueMicrotask(() => {
      child.emit('spawn');
      child.emit('exit', 0, null);
    });
    return child;
  });
  await openInBrowser(id, 'https://example.com');
  expect(mocks.spawn).toHaveBeenCalledWith(
    '/usr/bin/open',
    ['-a', path, 'https://example.com/'],
    expect.objectContaining({ stdio: 'ignore', windowsHide: true }),
  );
});

it('prefers a system Arc installation when both app folders contain it', async () => {
  fakeHost('darwin');
  mocks.access.mockImplementation(async (path: string) => {
    if (!path.endsWith('/Arc.app')) throw new Error('missing');
  });
  expect(await listInstalledBrowsers()).toEqual([{ id: 'arc', name: 'Arc' }]);
  mocks.spawn.mockImplementation(() => {
    const child = Object.assign(new EventEmitter(), { unref: vi.fn() });
    queueMicrotask(() => {
      child.emit('spawn');
      child.emit('exit', 0, null);
    });
    return child;
  });
  await openInBrowser('arc', 'https://example.com');
  expect(mocks.spawn.mock.calls[0][1]).toEqual([
    '-a', '/Applications/Arc.app', 'https://example.com/',
  ]);
});
