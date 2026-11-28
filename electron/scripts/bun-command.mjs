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
  return 'bun';
}
