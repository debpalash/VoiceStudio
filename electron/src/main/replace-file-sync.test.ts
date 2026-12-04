// @vitest-environment node
import { writeSync } from 'node:fs';
import { mkdtemp, readFile, readdir, rm, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { replaceFileSync } from './replace-file-sync';

let directory: string;
let target: string;
beforeEach(async () => {
  directory = await mkdtemp(join(tmpdir(), 'voicestudio-replace-sync-'));
  target = join(directory, 'updates.json');
});
afterEach(async () => {
  await rm(directory, { recursive: true, force: true });
});

describe('replaceFileSync', () => {
  it('writes the document and leaves no staging file behind', async () => {
    replaceFileSync(target, '{"autoDownload":false}');
    expect(await readFile(target, 'utf8')).toBe('{"autoDownload":false}');
    expect((await readdir(directory)).filter((name) => name.includes('.partial'))).toEqual([]);
  });

  it('replaces a longer document completely instead of overwriting its front half', async () => {
    await writeFile(target, JSON.stringify({ dismissedVersion: '0.5.9', channel: 'beta' }));
    replaceFileSync(target, '{"channel":"stable"}');
    expect(JSON.parse(await readFile(target, 'utf8'))).toEqual({ channel: 'stable' });
  });

  it('keeps the previous document and removes the staging file when the rename fails', async () => {
    await writeFile(target, '{"closeToTray":true}');
    expect(() =>
      replaceFileSync(target, '{"closeToTray":false}', {
        rename: {
          rename: () => {
            throw Object.assign(new Error('locked'), { code: 'EBUSY' });
          },
        },
      }),
    ).toThrow(/locked/);
    // The whole point: a failed save is a no-op, not a truncated file that reads
    // as "unset" and silently reverts the user's choice.
    expect(await readFile(target, 'utf8')).toBe('{"closeToTray":true}');
    expect((await readdir(directory)).filter((name) => name.includes('.partial'))).toEqual([]);
  });

  it('writes every byte when the OS accepts only part of each write', async () => {
    const chunky = ((fd: number, buffer: Buffer, offset: number, length: number) =>
      writeSync(fd, buffer, offset, Math.min(length, 3), null)) as typeof writeSync;
    replaceFileSync(target, '{"channel":"stable"}', { write: chunky });
    expect(await readFile(target, 'utf8')).toBe('{"channel":"stable"}');
  });

  it('keeps the previous document when the disk stops accepting bytes mid-write', async () => {
    await writeFile(target, '{"closeToTray":true}');
    let calls = 0;
    const full = ((fd: number, buffer: Buffer, offset: number) => {
      // First call lands 4 bytes, then the disk is full and nothing more is written.
      return ++calls === 1 ? writeSync(fd, buffer, offset, 4, null) : 0;
    }) as typeof writeSync;
    expect(() => replaceFileSync(target, '{"closeToTray":false}', { write: full })).toThrow(
      /short write/,
    );
    expect(await readFile(target, 'utf8')).toBe('{"closeToTray":true}');
    expect((await readdir(directory)).filter((name) => name.includes('.partial'))).toEqual([]);
  });

  it.skipIf(process.platform === 'win32')('creates the file owner-only', async () => {
    replaceFileSync(target, '{}');
    expect((await stat(target)).mode & 0o777).toBe(0o600);
  });
});
