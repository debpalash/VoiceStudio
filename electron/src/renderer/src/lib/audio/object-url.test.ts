import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { afterEach, expect, it, vi } from 'vitest';
import { holdObjectUrl, revokeObjectUrl } from './object-url';

afterEach(() => vi.restoreAllMocks());

it('waits for the last hold before revoking a blob URL', () => {
  const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  const url = 'blob:app/1';
  const first = holdObjectUrl(url);
  const second = holdObjectUrl(url);
  revokeObjectUrl(url);
  first();
  first(); // idempotent
  expect(revoke).not.toHaveBeenCalled();
  second();
  expect(revoke).toHaveBeenCalledWith(url);
  // Released without a pending revoke: nothing is revoked on its behalf.
  revoke.mockClear();
  holdObjectUrl(url)();
  expect(revoke).not.toHaveBeenCalled();
  revokeObjectUrl(url);
  expect(revoke).toHaveBeenCalledOnce();
});

it('holds nothing for non-blob URLs', () => {
  const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  holdObjectUrl('/api/audio/a.wav');
  revokeObjectUrl('/api/audio/a.wav');
  expect(revoke).toHaveBeenCalledOnce();
});

it('routes every renderer revoke through revokeObjectUrl', () => {
  // A direct URL.revokeObjectURL would cut off a clip that is still playing
  // (in the bottom player) after the page that made it closed.
  const root = join(__dirname, '..', '..');
  const offenders: string[] = [];
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) walk(path);
      else if (/\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name)) {
        if (path === join(__dirname, 'object-url.ts')) continue;
        if (/\bURL\.revokeObjectURL\(/.test(readFileSync(path, 'utf8')))
          offenders.push(relative(root, path));
      }
    }
  };
  walk(root);
  expect(offenders).toEqual([]);
});
