// @vitest-environment node
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, it } from 'vitest';
import { mirrorLock } from '../../scripts/source-mirrors.mjs';
import { AUTO_PYPI_MIRROR, mirrorLockUrls, PYTORCH_FILES_MIRROR } from './pypi-mirror';
import { GITHUB_RELEASE_PROXY } from './runtime-project';

const lock = readFileSync(join(__dirname, '..', '..', '..', 'uv.lock'), 'utf8');

it('sends a checkout to the same mirrors as packaged setup', () => {
  expect(
    mirrorLock(
      lock,
      new Set(['files.pythonhosted.org', 'download.pytorch.org', 'download-r2.pytorch.org']),
    ),
  ).toBe(mirrorLockUrls(lock, AUTO_PYPI_MIRROR, PYTORCH_FILES_MIRROR));
  expect(mirrorLock(lock, new Set())).toBe(lock);
  const github = mirrorLock(lock, new Set(['github.com']));
  expect(github).toContain(`{ url = "${GITHUB_RELEASE_PROXY}https://github.com/KittenML/`);
  expect(github.replaceAll(GITHUB_RELEASE_PROXY, '')).toBe(lock);
});
