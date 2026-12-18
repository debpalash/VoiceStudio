import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { test } from 'node:test';
import { checkBakedUpdateFeed } from '../scripts/check-baked-update-feed.mjs';

const repo = 'debpalash/VoiceStudio';
const expected = `https://github.com/${repo}/releases/latest/download`;
const legacy = 'https://github.com/VoiceStudio-Labs/VoiceStudio/releases/latest/download';
const win = 'win-unpacked/resources/app-update.yml';

function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'baked-feed-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  return {
    root,
    write(path, config) {
      const file = join(root, path);
      mkdirSync(dirname(file), { recursive: true });
      writeFileSync(file, config);
    },
  };
}

test('reads actual packaged config on all three platforms', (t) => {
  const { root, write } = fixture(t);
  write(win, `provider: generic\r\nurl: ${expected}\r\nchannel: electron-stable-win32-x64\r\n`);
  write('linux-unpacked/resources/app-update.yml', `url: '${expected}'\n`);
  write('mac-arm64/VoiceStudio.app/Contents/Resources/app-update.yml', `url: "${expected}"\n`);
  for (const platform of ['win32', 'linux', 'darwin']) {
    assert.equal(checkBakedUpdateFeed(root, repo, platform).length, 1);
  }
});

test('rejects the stranded legacy feed even when another build is correct', (t) => {
  const { root, write } = fixture(t);
  write(win, `url: ${expected}\n`);
  write('win-arm64-unpacked/resources/app-update.yml', `url: ${legacy}\n`);
  assert.throws(() => checkBakedUpdateFeed(root, repo, 'win32'), /does not match release destination/);
});

test('checks the actual release repository, not a hardcoded repository', (t) => {
  const { root, write } = fixture(t);
  write(win, `url: ${expected}\n`);
  assert.throws(() => checkBakedUpdateFeed(root, 'example/Fork', 'win32'), /does not match/);
});

test('fails closed on missing layout, missing config, or conflicting URL declarations', (t) => {
  const { root, write } = fixture(t);
  assert.throws(() => checkBakedUpdateFeed(root, repo, 'win32'), /No packaged/);
  mkdirSync(join(root, 'win-unpacked', 'resources'), { recursive: true });
  assert.throws(() => checkBakedUpdateFeed(root, repo, 'win32'), { code: 'ENOENT' });
  write(win, `url: ${legacy}\nurl: ${expected}\n`);
  assert.throws(() => checkBakedUpdateFeed(root, repo, 'win32'), /Expected one/);
});
