import {
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  realpathSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join } from 'node:path';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

vi.mock('node:fs', async (original) => {
  const actual = await original<typeof import('node:fs')>();
  return {
    ...actual,
    realpathSync: { native: vi.fn(actual.realpathSync.native) },
    rmSync: vi.fn(actual.rmSync),
  };
});
import { endedRunsPath, recordEndedRun } from './backend-run-end';
import { storeRuntimeRoot } from './store-folder';

const READY = '.runtime-ready';
const real = vi.mocked(realpathSync.native as (path: string) => string);
let base: string, root: string, store: string;

beforeEach(() => {
  base = mkdtempSync(join(tmpdir(), 'store-folder-'));
  root = join(base, 'Roaming', 'VoiceStudio', 'runtime');
  store = join(base, 'Packages', 'Yupcha_x', 'LocalCache', 'Roaming', 'VoiceStudio', 'runtime');
  // Windows keeps what the app writes in its package folder.
  real.mockImplementation((path) =>
    basename(path).startsWith('.write-probe-') ? join(store, basename(path)) : path,
  );
});
afterEach(() => rmSync(base, { recursive: true, force: true }));

function finishedSetup() {
  const python = join(root, 'project', '.venv', 'Scripts', 'python.exe');
  mkdirSync(dirname(python), { recursive: true });
  writeFileSync(python, '');
  writeFileSync(join(root, 'project', READY), '');
  return python;
}

it('uses the folder that programs outside the package can see', () => {
  expect(storeRuntimeRoot(root, READY, true)).toBe(store);
  expect(readdirSync(root)).toEqual([]);
});

it('keeps a finished setup whose Python is in the plain AppData folder', () => {
  finishedSetup();
  expect(storeRuntimeRoot(root, READY, true)).toBe(root);
});

it('moves on from an unfinished setup there', () => {
  finishedSetup();
  rmSync(join(root, 'project', READY));
  expect(storeRuntimeRoot(root, READY, true)).toBe(store);
});

it('finds its own finished setup again on the next start', () => {
  const python = finishedSetup();
  real.mockImplementation((path) =>
    path === python || basename(path).startsWith('.write-probe-')
      ? join(store, path.slice(root.length))
      : path,
  );
  expect(storeRuntimeRoot(root, READY, true)).toBe(store);
});

it('still answers when the test file cannot be removed', () => {
  vi.mocked(rmSync).mockImplementationOnce(() => {
    throw Object.assign(new Error('busy'), { code: 'EBUSY' });
  });
  expect(storeRuntimeRoot(root, READY, true)).toBe(store);
});

it('leaves every other build and an unredirected folder alone', () => {
  expect(storeRuntimeRoot(root, READY, false)).toBe(root);
  real.mockImplementation((path) => path);
  expect(storeRuntimeRoot(root, READY, true)).toBe(root);
  expect(storeRuntimeRoot(store, READY, true)).toBe(store);
});

it('lists a run the app ended on purpose where the engine can read it', () => {
  mkdirSync(store, { recursive: true });
  const file = endedRunsPath(root, true);
  expect(file).toBe(join(store, 'backend-ended-runs.json'));
  const child = { exitCode: null, signalCode: null };
  recordEndedRun(file, { id: 'run-1', child }, child, 'ready');
  expect(JSON.parse(readFileSync(file, 'utf8'))).toEqual(['run-1']);
});

it('keeps that list in the app folder everywhere else', () => {
  const file = join(root, 'backend-ended-runs.json');
  expect(endedRunsPath(root, false)).toBe(file);
});
