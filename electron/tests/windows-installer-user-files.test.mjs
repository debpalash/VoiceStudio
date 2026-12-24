// Real installers built from the shipped templates: files a user keeps inside the
// install folder survive an update and an uninstall (#4962). Runs on Windows;
// VOICESTUDIO_NSIS_COMPILE=1 only builds the installers, on any system.
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import {
  copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, renameSync, rmSync, writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { filesUnknownToInstaller } from './installer-own-files.mjs';

const windows = process.platform === 'win32';
const electron = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const name = 'VoiceStudio Keep Test';
const guid = '7c1d5b0e-9f0a-4a55-8a0c-6f3f0e5d4962';
const record = `HKCU\\Software\\${guid}-kept-files`;
const DATA = join('Environment', 'VoiceStudio', 'data', 'voices', 'mine.wav');

/** A stand-in app with the file layout of a packaged Electron app. */
function unpackedApp(scratch, version) {
  const app = join(scratch, `app-${version}`);
  mkdirSync(join(app, 'resources', 'cli'), { recursive: true });
  mkdirSync(join(app, 'locales'));
  const exe = join(app, `${name}.exe`);
  if (windows) copyFileSync(join(process.env.SystemRoot, 'System32', 'where.exe'), exe);
  else writeFileSync(exe, 'MZ');
  for (const file of ['ffmpeg.dll', 'icudtl.dat', 'resources.pak', 'snapshot_blob.bin', 'LICENSE.electron.txt',
    'LICENSES.chromium.html', 'vk_swiftshader_icd.json', join('locales', 'en-US.pak'), join('resources', 'app.asar')])
    writeFileSync(join(app, file), version);
  // Stands in for the terminal command that customInstall puts on PATH.
  writeFileSync(join(app, 'resources', 'cli', 'path.ps1'), 'exit 0\n');
  return app;
}

async function buildInstaller(scratch, version, protectedFiles) {
  const { build, Platform, Arch } = await import('electron-builder');
  const project = join(scratch, `project-${version}`);
  mkdirSync(project);
  writeFileSync(join(project, 'package.json'), JSON.stringify({
    name: 'voicestudio-keep-test', version, description: 'test', author: 'test', main: 'index.js',
  }));
  await build({
    projectDir: project,
    prepackaged: unpackedApp(scratch, version),
    targets: Platform.WINDOWS.createTarget('nsis', Arch.x64),
    publish: 'never',
    config: {
      appId: 'sh.voicestudio.keeptest',
      productName: name,
      electronVersion: '40.0.0',
      directories: { output: join(scratch, 'out') },
      artifactName: `setup-${version}.exe`,
      win: { target: ['nsis'], signExecutable: false },
      nsis: {
        guid,
        oneClick: false,
        perMachine: false,
        allowToChangeInstallationDirectory: true,
        differentialPackage: false,
        ...(protectedFiles ? { include: join(electron, 'packaging', 'cli-installer.nsh') } : {}),
      },
    },
  });
  return join(scratch, 'out', `setup-${version}.exe`);
}

test('a file the installer does not know is reported', () => {
  const entries = ['VoiceStudio.exe', 'Resources', 'icudtl.dat', 'new-in-electron.dll', 'ggml-base.bin'];
  assert.deepEqual(filesUnknownToInstaller(entries, 'VoiceStudio'), ['new-in-electron.dll', 'ggml-base.bin']);
});

test('the installer knows every file of the packaged Electron', {
  skip: !windows || !existsSync(join(electron, 'node_modules', 'electron', 'dist', 'electron.exe')),
}, () => {
  // electron-builder renames the first two and leaves out the third.
  const packaged = { 'electron.exe': `${name}.exe`, LICENSE: 'LICENSE.electron.txt', version: null };
  const entries = readdirSync(join(electron, 'node_modules', 'electron', 'dist'))
    .map((entry) => (entry in packaged ? packaged[entry] : entry))
    .filter(Boolean);
  assert.deepEqual(filesUnknownToInstaller(entries, name), [], 'add these to keepIsOurs, or updates leave old copies behind');
});

const run = (exe, ...args) =>
  spawnSync(exe, args, { timeout: 120_000, windowsVerbatimArguments: true }).status;

test('an update and an uninstall keep the files a user stored in the install folder', {
  skip: !windows && !process.env.VOICESTUDIO_NSIS_COMPILE,
  timeout: 600_000,
}, async (t) => {
  const scratch = mkdtempSync(join(realpathSync.native(tmpdir()), 'vs-keep-'));
  if (windows) t.after(() => spawnSync('reg', ['delete', record, '/f']));
  t.after(() => rmSync(scratch, { recursive: true, force: true, maxRetries: 10, retryDelay: 500 }));
  // Released versions have no protection of their own, so 1.0.0 is built without it.
  const old = await buildInstaller(scratch, '1.0.0', false);
  const update = await buildInstaller(scratch, '1.1.0', true);
  const next = await buildInstaller(scratch, '1.2.0', true);
  if (!windows) return;

  const folder = join(scratch, 'VoiceStudio');
  const mine = join(folder, DATA);
  const beside = () => readdirSync(scratch).filter((entry) => entry.includes('voicestudio-keep'));
  const appVersion = () => readFileSync(join(folder, 'resources', 'app.asar'), 'utf8');
  const install = (exe, ...args) => run(exe, '/S', ...args, `/D=${folder}`);
  const uninstaller = join(folder, `Uninstall ${name}.exe`);

  await t.test('control: the old uninstaller alone deletes them', () => {
    assert.equal(install(old), 0);
    mkdirSync(dirname(mine), { recursive: true });
    writeFileSync(mine, 'my voice');
    // _? keeps the uninstaller in place, so that this call waits for it.
    run(uninstaller, '/S', `_?=${folder}`);
    assert.equal(existsSync(mine), false, 'the test must reproduce the loss');
  });

  await t.test('updating a released version keeps them', () => {
    rmSync(folder, { recursive: true, force: true });
    assert.equal(install(old), 0);
    mkdirSync(dirname(mine), { recursive: true });
    writeFileSync(mine, 'my voice');
    writeFileSync(join(folder, 'notes.txt'), 'note');
    writeFileSync(join(folder, 'ggml-base.bin'), 'model');
    assert.equal(install(update, '--updated'), 0);
    assert.equal(readFileSync(mine, 'utf8'), 'my voice');
    assert.equal(readFileSync(join(folder, 'notes.txt'), 'utf8'), 'note');
    assert.equal(appVersion(), '1.1.0');
    assert.equal(readFileSync(join(folder, 'ggml-base.bin'), 'utf8'), 'model', 'also with an extension the app uses');
    assert.deepEqual(beside(), []);
  });

  await t.test('a deeply nested file in the runtime does not stop an update (#3566)', () => {
    // The old uninstaller moves every file on its own, and Windows refuses it a path
    // over 260 characters; setup could only say that VoiceStudio cannot be closed.
    rmSync(folder, { recursive: true, force: true });
    assert.equal(install(old), 0);
    const deep = join(folder, 'runtime', ...Array.from({ length: 8 }, () => 'n'.repeat(30)), 'module.py');
    assert.ok(deep.length > 260);
    mkdirSync(dirname(deep), { recursive: true });
    writeFileSync(deep, 'code');
    // Exactly what setup runs, without moving the user's folders aside first.
    const alone = run(uninstaller, '/S', '/KEEP_APP_DATA', '/currentuser', '--updated', `_?=${folder}`);
    // null would mean it timed out or never started, which proves nothing.
    assert.ok(alone > 0, `the test must reproduce the refusal, got ${alone}`);
    assert.equal(appVersion(), '1.0.0');
    assert.equal(install(update, '--updated'), 0);
    assert.equal(appVersion(), '1.1.0');
    assert.equal(readFileSync(deep, 'utf8'), 'code');
    assert.deepEqual(beside(), []);
    rmSync(join(folder, 'runtime'), { recursive: true });
    mkdirSync(dirname(mine), { recursive: true });
    writeFileSync(mine, 'my voice');
    writeFileSync(join(folder, 'notes.txt'), 'note');
  });

  await t.test('a file in use stops the update and leaves everything in place', async () => {
    // cmd.exe runs from System32, so setup does not close it; its working folder locks Environment.
    const holder = spawn('cmd.exe', ['/d', '/c', 'ping -n 90 127.0.0.1 >nul'], {
      cwd: dirname(mine), stdio: 'ignore',
    });
    try {
      await new Promise((done) => holder.once('spawn', done));
      assert.notEqual(install(next, '--updated'), 0);
      assert.equal(readFileSync(mine, 'utf8'), 'my voice');
      assert.equal(readFileSync(join(folder, 'notes.txt'), 'utf8'), 'note');
      assert.equal(appVersion(), '1.1.0');
      assert.deepEqual(beside(), []);
    } finally {
      spawnSync('taskkill', ['/PID', String(holder.pid), '/T', '/F']);
    }
  });

  await t.test('files set aside by an update that was cut off come back', () => {
    const left = `${folder}.voicestudio-keep0`;
    mkdirSync(join(left, 'Projects'), { recursive: true });
    writeFileSync(join(left, 'Projects', 'book.json'), 'book');
    assert.equal(install(next, '--updated'), 0);
    assert.equal(readFileSync(join(folder, 'Projects', 'book.json'), 'utf8'), 'book');
    assert.equal(readFileSync(mine, 'utf8'), 'my voice');
    assert.equal(appVersion(), '1.2.0');
    assert.deepEqual(beside(), []);
  });

  await t.test('older files left aside never replace the current ones', () => {
    const left = `${folder}.voicestudio-keep0`;
    mkdirSync(join(left, 'Environment'), { recursive: true });
    writeFileSync(join(left, 'Environment', 'stale.txt'), 'stale');
    assert.equal(install(next, '--updated'), 0);
    assert.equal(readFileSync(mine, 'utf8'), 'my voice');
    assert.equal(readFileSync(join(left, 'Environment', 'stale.txt'), 'utf8'), 'stale', 'kept, not deleted');
    rmSync(left, { recursive: true, force: true });
  });

  await t.test('a retry finds them after the old version is already gone', () => {
    // As a power cut leaves it: files aside, app and its registry entry removed. One
    // folder holds an older leftover too, and another folder is also unfinished.
    const older = `${folder}.voicestudio-keep0`;
    const left = `${folder}.voicestudio-keep1`;
    const other = join(scratch, 'Other');
    mkdirSync(join(older, 'Environment'), { recursive: true });
    mkdirSync(`${other}.voicestudio-keep0`);
    writeFileSync(join(`${other}.voicestudio-keep0`, 'take.wav'), 'take');
    run(uninstaller, '/S', `_?=${folder}`);
    rmSync(uninstaller, { force: true });
    renameSync(folder, left);
    for (const pending of [folder, other])
      assert.equal(spawnSync('reg', ['add', record, '/v', pending, '/d', '1', '/f']).status, 0);
    assert.equal(install(next), 0);
    assert.equal(readFileSync(mine, 'utf8'), 'my voice');
    assert.equal(appVersion(), '1.2.0');
    assert.equal(readFileSync(join(other, 'take.wav'), 'utf8'), 'take');
    assert.deepEqual(beside(), [`${basename(folder)}.voicestudio-keep0`], 'the older copy waits');
    rmSync(older, { recursive: true });
    assert.equal(install(next, '--updated'), 0);
    assert.equal(readFileSync(mine, 'utf8'), 'my voice');
    assert.notEqual(spawnSync('reg', ['query', record]).status, 0, 'nothing is left to recover');
  });

  await t.test('uninstalling removes the app and keeps them', () => {
    run(uninstaller, '/S', `_?=${folder}`);
    assert.equal(readFileSync(mine, 'utf8'), 'my voice');
    assert.equal(existsSync(join(folder, `${name}.exe`)), false);
    assert.equal(existsSync(join(folder, 'resources')), false);
    assert.deepEqual(beside(), []);
    // reg exits with 1 when nothing matches.
    const entry = spawnSync('reg', ['query', 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall', '/s', '/f', name], {
      encoding: 'utf8',
    });
    assert.equal(entry.stdout.includes('DisplayName'), false, 'the uninstall entry is gone');
  });
});
