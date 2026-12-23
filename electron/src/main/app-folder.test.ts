import { mkdirSync, mkdtempSync, rmSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

vi.mock('electron', () => ({ app: { getPath: () => '/unused/app' } }));
import { appFolder, assertOutsideAppFolder, isInAppFolder } from './app-folder';

let drive = '';
beforeEach(() => {
  drive = mkdtempSync(join(tmpdir(), 'vs-app-folder-'));
  mkdirSync(join(drive, 'VoiceStudio', 'Environment'), { recursive: true });
});
afterEach(() => rmSync(drive, { recursive: true, force: true }));

it.each([
  ['the app folder itself', ['VoiceStudio'], true],
  ['an existing folder in it', ['VoiceStudio', 'Environment'], true],
  ['a folder that does not exist yet', ['VoiceStudio', 'new', 'data'], true],
  ['the drive', [], false],
  ['a folder beside it', ['VoiceStudio Data'], false],
  ['a folder whose name starts with dots', ['..data'], false],
])('knows whether %s is replaced by an update', (_name, parts, inside) => {
  const app = join(drive, 'VoiceStudio');
  expect(isInAppFolder(join(drive, ...parts), app)).toBe(inside);
  if (inside)
    expect(() => assertOutsideAppFolder(join(drive, ...parts), app)).toThrow('inside_app_folder');
});

it('follows a link into the app folder', () => {
  const link = join(drive, 'link');
  symlinkSync(join(drive, 'VoiceStudio'), link, 'junction');
  expect(isInAppFolder(join(link, 'data'), join(drive, 'VoiceStudio'))).toBe(true);
});

it('protects the whole bundle on macOS', () => {
  expect(appFolder('/Applications/VoiceStudio.app/Contents/MacOS/VoiceStudio', 'darwin')).toMatch(
    /VoiceStudio\.app$/,
  );
});
