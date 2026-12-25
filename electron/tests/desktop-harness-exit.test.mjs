import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { EventEmitter } from 'node:events';
import test from 'node:test';
import { closeAndRelease, forceAndWaitForExit } from './desktop-harness-exit.mjs';

test('a tree-kill error is harmless only after both wrapper and Electron stop', async () => {
  const child = new EventEmitter(), app = new EventEmitter();
  await forceAndWaitForExit(child, app, () => {
    queueMicrotask(() => { child.emit('exit'); app.emit('close'); });
    throw new Error('taskkill raced an exiting renderer');
  }, new AbortController().signal);
});

for (const missing of ['wrapper', 'app']) {
  test(`a tree-kill error still fails when the ${missing} remains alive`, async () => {
    const child = new EventEmitter(), app = new EventEmitter();
    const controller = new AbortController();
    const failure = new Error('taskkill could not terminate the process');
    await assert.rejects(forceAndWaitForExit(child, app, () => {
      queueMicrotask(() => {
        if (missing !== 'wrapper') child.emit('exit');
        if (missing !== 'app') app.emit('close');
        controller.abort();
      });
      throw failure;
    }, controller.signal), (error) => error === failure);
  });
}

test('a successful command still waits for both actual exit events', async () => {
  const child = new EventEmitter(), app = new EventEmitter();
  const controller = new AbortController();
  await assert.rejects(forceAndWaitForExit(child, app, () => {
    queueMicrotask(() => { child.emit('exit'); controller.abort(); });
  }, controller.signal), { name: 'AbortError' });
});

test('a helper left behind by a closed app does not keep the test run alive', () => {
  // The app exits; its helper lives on and holds the app's output open.
  const helper = 'setTimeout(() => {}, 60000)';
  const app = `require('node:child_process').spawn(process.execPath, ['-e', ${JSON.stringify(helper)}], { stdio: 'inherit' }).unref(); setTimeout(() => process.exit(), 200)`;
  const run = `
    import { spawn } from 'node:child_process';
    import { once } from 'node:events';
    import { releaseClosedApp } from ${JSON.stringify(new URL('./desktop-harness-exit.mjs', import.meta.url).href)};
    const child = spawn(process.execPath, ['-e', ${JSON.stringify(app)}], { detached: process.platform !== 'win32', stdio: 'pipe' });
    await once(child, 'exit');
    releaseClosedApp(child);
  `;
  const result = spawnSync(process.execPath, ['--input-type=module', '-e', run], {
    timeout: 20_000,
    windowsHide: true,
    encoding: 'utf8',
  });
  assert.equal(result.error, undefined);
  assert.equal(result.status, 0, result.stderr);
});

test('an app that never finishes closing is still let go', { timeout: 10_000 }, async () => {
  let destroyed = 0;
  const child = { pid: 2 ** 30, stdio: [null, { destroy: () => destroyed++ }], unref() {} };
  await closeAndRelease({ close: () => new Promise(() => {}) }, child, 50);
  assert.equal(destroyed, 1);
});
