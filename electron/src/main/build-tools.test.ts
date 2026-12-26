// @vitest-environment node
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, it } from 'vitest';
import { BUILD_TOOL_WHEELS } from './build-tools';
import { lockedWheels } from './wheel-prefetch';

const root = join(__dirname, '..', '..', '..');
const lock = readFileSync(join(root, 'uv.lock'), 'utf8');

it('pins every build tool the app asks for', () => {
  const pyproject = readFileSync(join(root, 'pyproject.toml'), 'utf8');
  const requires = /\[build-system\]\s*requires = \[([^\]]*)\]/.exec(pyproject)![1]!;
  const names = [...requires.matchAll(/"([a-z0-9-]+)/g)].map((match) => match[1]);
  expect(names.length).toBeGreaterThan(0);
  for (const name of names) expect(BUILD_TOOL_WHEELS.map((tool) => tool.name)).toContain(name);
});

it('covers the locked packages that are published only as source', () => {
  // Each builds with setuptools. Before adding one, check what its
  // pyproject.toml requires and pin that in BUILD_TOOL_WHEELS too.
  const sourceOnly = lock
    .split('[[package]]')
    .slice(1)
    .filter((entry) => /\bsource = \{ registry/.test(entry) && !entry.includes('.whl"'))
    .map((entry) => /name = "([^"]+)"/.exec(entry)![1]);
  expect(sourceOnly).toEqual(['crcmod', 'demucs', 'jieba', 'oss2', 's3prl', 'zhconv']);
});

it('agrees with the lock on tools the app also installs', () => {
  const locked = new Map(lockedWheels(lock).map((wheel) => [wheel.filename, wheel.sha256]));
  for (const tool of BUILD_TOOL_WHEELS) {
    expect(tool.sha256).toMatch(/^[0-9a-f]{64}$/);
    expect(locked.get(tool.filename) ?? tool.sha256).toBe(tool.sha256);
  }
});
