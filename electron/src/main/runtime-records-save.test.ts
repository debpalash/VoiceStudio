// @vitest-environment node
import { linkSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { afterAll, expect, it, vi } from 'vitest';

const host = vi.hoisted(() => ({ data: '', app: '' }));
vi.mock('electron', () => ({
  app: {
    isPackaged: true,
    getPath: (name: string) => (name === 'exe' ? host.app : host.data),
    getAppPath: () => host.app,
  },
}));
vi.mock('./distribution', () => ({ runtimeSetupSupported: () => true }));
import { BackendSupervisor } from './backend';
import { savePythonRuntimeSelection } from './runtime-python-selection';

const scratch = mkdtempSync(join(tmpdir(), 'voicestudio-records-'));
host.data = join(scratch, 'user');
host.app = join(scratch, 'app', 'VoiceStudio');
mkdirSync(host.data);
afterAll(() => rmSync(scratch, { recursive: true, force: true }));

function chooseLocation(name: string): void {
  const supervisor = new BackendSupervisor();
  (supervisor as unknown as { stage: string }).stage = 'setup_required';
  supervisor.setRuntimeLocation(join(scratch, name));
}

// An empty or half-written record reads as "never chosen", which sends setup back to
// the default folder. A second link to the old file shows whether it was overwritten.
it.each([
  ['runtime location', 'runtime-location.json', chooseLocation],
  [
    'Python',
    'python-runtime-selection.json',
    (name: string) => void savePythonRuntimeSelection(resolve(scratch, name)),
  ],
])('saving a new %s never overwrites the old record in place', (_label, file, save) => {
  save('first');
  const path = join(host.data, file);
  const before = readFileSync(path, 'utf8');
  linkSync(path, join(scratch, `old-${file}`));

  save('second');

  expect(readFileSync(path, 'utf8')).toContain('second');
  expect(readFileSync(join(scratch, `old-${file}`), 'utf8')).toBe(before);
  expect(readdirSync(host.data).filter((name) => name.endsWith('.partial'))).toEqual([]);
});
