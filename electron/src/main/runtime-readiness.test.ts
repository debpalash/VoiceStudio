// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  stat: vi.fn(),
  interrupted: vi.fn(async () => false),
}));
vi.mock('node:fs/promises', () => ({ stat: mocks.stat }));
vi.mock('./runtime-windows-rocm', () => ({
  withWindowsRocmReadinessDecision: (decide: () => Promise<boolean>) => decide(),
}));
vi.mock('./runtime-project', () => ({
  runtimeReady: async () => false,
  runtimeCompatible: async () => false,
  runtimeDependenciesReady: async () => true,
  runtimeInstallInterrupted: mocks.interrupted,
  runtimePython: (root: string) => `${root}/.venv/Scripts/python.exe`,
}));
import { runtimeProjectReady } from './runtime-readiness';

const failing = (code: string) => Object.assign(new Error(code), { code });
const file = { isFile: () => true };

async function reason(): Promise<string | undefined> {
  let why: string | undefined;
  expect(await runtimeProjectReady('/bundle', '/runtime/project', (text) => (why = text))).toBe(
    false,
  );
  return why;
}

afterEach(() => {
  mocks.stat.mockReset();
  mocks.interrupted.mockReset().mockResolvedValue(false);
});

it('calls an interpreter that is not there missing', async () => {
  mocks.stat.mockRejectedValue(failing('ENOENT'));
  expect(await reason()).toBe('its Python interpreter is missing');
});

it.each(['EACCES', 'EPERM', 'EIO'])(
  'does not call an unreadable interpreter (%s) missing',
  async (code) => {
    mocks.stat.mockRejectedValue(failing(code));
    expect(await reason()).toBe(`its Python interpreter could not be read (${code})`);
  },
);

it('names an unreadable pyvenv.cfg with its error', async () => {
  mocks.stat.mockResolvedValueOnce(file).mockRejectedValueOnce(failing('EIO'));
  expect(await reason()).toBe(
    'its virtual environment record (pyvenv.cfg) could not be read (EIO)',
  );
});

it('names an unfinished install, then a build for another version', async () => {
  mocks.stat.mockResolvedValue(file);
  mocks.interrupted.mockResolvedValueOnce(true);
  expect(await reason()).toBe('an earlier install did not finish');
  expect(await reason()).toBe(
    'it was installed for a different VoiceStudio version or device build',
  );
});
