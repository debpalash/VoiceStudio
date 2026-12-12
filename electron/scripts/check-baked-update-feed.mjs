/** Check packaged direct-download builds before a GitHub release can publish. */
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

export function checkBakedUpdateFeed(release, repository, platform) {
  assert.match(repository, /^[\w.-]+\/[\w.-]+$/, 'Pass the actual owner/repository');
  assert.match(platform, /^(win32|darwin|linux)$/, 'Pass the packaging platform');
  const expected = `https://github.com/${repository}/releases/latest/download`;
  const dirs = readdirSync(release, { withFileTypes: true })
    .filter((entry) => entry.isDirectory());
  const apps = platform === 'darwin'
    ? dirs.flatMap(({ name }) => name.endsWith('.app') ? [join(release, name)]
        : /^mac(?:-|$)/.test(name)
          ? readdirSync(join(release, name), { withFileTypes: true })
            .filter((app) => app.isDirectory() && app.name.endsWith('.app'))
            .map((app) => join(release, name, app.name))
          : [])
    : dirs.filter(({ name }) => /^(?:win|linux)(?:-[\w-]+)?-unpacked$/.test(name) &&
        name.startsWith(platform === 'win32' ? 'win' : 'linux'))
      .map(({ name }) => join(release, name));
  assert(apps.length, `No packaged ${platform} desktop app in ${release}`);
  const checked = [];
  for (const app of apps) {
    const file = join(app, ...(platform === 'darwin' ? ['Contents', 'Resources'] : ['resources']), 'app-update.yml');
    const config = readFileSync(file, 'utf8');
    // electron-builder emits plain or quoted top-level scalars here.
    const fields = [...config.matchAll(/^url:[ \t]*(["']?)([^"'\r\n]+)\1[ \t]*$/gm)];
    assert.equal(fields.length, 1, `Expected one packaged updater URL: ${file}`);
    assert.equal(fields[0][2].trim() === expected, true,
      `Packaged updater does not match release destination ${expected}: ${file}`);
    checked.push(file);
  }
  return checked;
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const [release, repo, platform] = process.argv.slice(2);
  assert(release && repo && platform, 'Usage: node check-baked-update-feed.mjs RELEASE_DIR OWNER/REPO PLATFORM');
  const checked = checkBakedUpdateFeed(release, repo, platform);
  console.log(`Verified ${checked.length} packaged desktop update feed(s) for ${repo}.`);
}
