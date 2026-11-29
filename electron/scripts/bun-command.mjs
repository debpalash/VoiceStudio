import { statSync } from 'node:fs';
import { basename, dirname, isAbsolute, join } from 'node:path';

function isFile(file) {
  try {
    return statSync(file, { throwIfNoEntry: false })?.isFile() ?? false;
  } catch {
    // PATH can include inaccessible directories before the working install.
    return false;
  }
}

/**
 * The Bun executable a script should spawn for a child `bun` command.
 *
 * `spawn` runs no shell, so on Windows a bare "bun" only finds `bun.exe`. An
 * npm-installed Bun puts only `bun.cmd`/`bun.ps1` shims on PATH, and the spawn
 * fails with ENOENT. `bun run` exports its own binary as `npm_execpath`, so the
 * running Bun is used whenever a script was started through it.
 */
export function bunCommand({
  env = process.env,
  versions = process.versions,
  execPath = process.execPath,
} = {}) {
  if (versions.bun) return execPath;
  const runner = String(env.npm_execpath ?? '').trim();
  const name = runner.split(/[\\/]/).pop() ?? '';
  if (/^bun(\.exe)?$/i.test(name)) return runner;
  // Direct Node and npm launches have no Bun runner in npm_execpath.
  if (process.platform === 'win32') {
    for (const entry of (env.Path ?? env.PATH ?? '').split(';')) {
      const dir = entry.trim().replace(/^"(.*)"$/, '$1');
      if (!isAbsolute(dir)) continue;
      const native = join(dir, 'bun.exe');
      if (isFile(native)) return native;
      if (!isFile(join(dir, 'bun.cmd'))) continue;
      const modules = basename(dir).toLowerCase() === '.bin' ? dirname(dir) : join(dir, 'node_modules');
      const npmBun = join(modules, 'bun', 'bin', 'bun.exe');
      if (isFile(npmBun)) return npmBun;
    }
  }
  return 'bun';
}
