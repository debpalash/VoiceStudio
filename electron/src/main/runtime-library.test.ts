// @vitest-environment node
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const host = vi.hoisted(() => ({ data: '', app: '', library: '' }));
vi.mock('electron', () => ({
  app: {
    isPackaged: true,
    getPath: (name: string) => (name === 'exe' ? host.app : host.data),
    getAppPath: () => host.app,
  },
}));
vi.mock('./distribution', () => ({
  runtimeSetupSupported: () => true,
  currentDistributionProfile: () => ({ fileAccess: 'user-selected' }),
}));
vi.mock('./legacy-storage', () => ({ legacyStorageEnv: () => ({}) }));
vi.mock('node:os', async (original) => {
  const actual = await original<typeof import('node:os')>();
  return { ...actual, homedir: () => host.library };
});
import { BackendSupervisor, backendDataDir, managedBackendSpawnOptions } from './backend';

let scratch: string;
beforeEach(() => {
  scratch = mkdtempSync(join(tmpdir(), 'voicestudio-library-'));
  host.data = join(scratch, 'user');
  host.app = join(scratch, 'app', 'VoiceStudio');
  host.library = join(scratch, 'home');
  mkdirSync(host.data);
  vi.stubEnv('APPDATA', join(scratch, 'home', 'AppData'));
  vi.stubEnv('OMNIVOICE_DATA_DIR', undefined);
  vi.stubEnv('OMNIVOICE_CACHE_DIR', undefined);
});
afterEach(() => {
  vi.unstubAllEnvs();
  rmSync(scratch, { recursive: true, force: true });
});

const engineData = () =>
  backendDataDir({ env: managedBackendSpawnOptions(3900).env, cwd: scratch });

function saveVoicesIn(folder: string): string {
  mkdirSync(folder, { recursive: true });
  writeFileSync(join(folder, 'omnivoice.db'), 'voices');
  return folder;
}

/** What the failure screen's folder button does after the engine cannot start. */
function moveTo(parent: string | null): BackendSupervisor {
  const supervisor = new BackendSupervisor();
  (supervisor as unknown as { stage: string }).stage = 'failed';
  supervisor.setRuntimeLocation(parent);
  return supervisor;
}

it('keeps using the voices someone already has when the engine moves', () => {
  const voices = saveVoicesIn(engineData());
  const supervisor = moveTo(join(scratch, 'drive-e'));
  expect(engineData()).toBe(voices);
  expect(supervisor.status.runtimeStorage?.data).toBe(voices);
  // Models still go to the drive the user picked.
  expect(managedBackendSpawnOptions(3900).env?.OMNIVOICE_CACHE_DIR).toContain('drive-e');
});

it('follows them through a second move and back to the default folder', () => {
  moveTo(join(scratch, 'drive-e'));
  const voices = saveVoicesIn(engineData());
  expect(voices).toContain('drive-e');
  moveTo(join(scratch, 'drive-f'));
  expect(engineData()).toBe(voices);
  const supervisor = moveTo(null);
  expect(engineData()).toBe(voices);
  // The setup screen names the folder, and claims nothing about models or temp files.
  expect(supervisor.status.runtimeStorage).toEqual({ data: voices });
});

it('puts a new library in the chosen folder when there is none yet', () => {
  moveTo(join(scratch, 'drive-e'));
  expect(engineData()).toContain('drive-e');
  moveTo(null);
  expect(existsSync(join(host.data, 'runtime-location.json'))).toBe(false);
});

it('opens the library a chosen folder already holds', () => {
  moveTo(join(scratch, 'drive-e'));
  const other = saveVoicesIn(engineData());
  moveTo(null);
  rmSync(join(host.data, 'runtime-location.json'), { force: true });
  saveVoicesIn(engineData());
  moveTo(join(scratch, 'drive-e'));
  expect(engineData()).toBe(other);
  expect(dirname(other)).toContain('drive-e');
});

it('never overrides a data folder set by the user', () => {
  saveVoicesIn(engineData());
  const mine = join(scratch, 'mine');
  vi.stubEnv('OMNIVOICE_DATA_DIR', mine);
  moveTo(join(scratch, 'drive-e'));
  expect(engineData()).toBe(mine);
});
