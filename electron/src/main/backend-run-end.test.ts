import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, expect, it } from 'vitest';
import { recordEndedRun } from './backend-run-end';

let directory: string;
let file: string;
beforeEach(() => {
  directory = mkdtempSync(join(tmpdir(), 'run-end-'));
  file = join(directory, 'ended.json');
});
afterEach(() => rmSync(directory, { recursive: true, force: true }));

const live = () => ({ exitCode: null, signalCode: null });

it('lists a live engine ended on purpose and keeps a bounded history', () => {
  for (const id of ['a', 'b', 'c', 'd', 'e']) {
    const child = live();
    recordEndedRun(file, { id, child }, child, 'ready');
  }
  expect(JSON.parse(readFileSync(file, 'utf8'))).toEqual(['b', 'c', 'd', 'e']);
});

it('never lists an engine that stopped answering or another process', () => {
  const child = live();
  recordEndedRun(file, { id: 'a', child }, child, 'unresponsive');
  recordEndedRun(file, { id: 'a', child }, live(), 'ready');
  recordEndedRun(file, null, null, 'ready');
  expect(existsSync(file)).toBe(false);
});

it('never lists an engine that was killed from outside', async () => {
  const child = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)']);
  const exited = new Promise((resolve) => child.once('exit', resolve));
  child.kill('SIGKILL');
  await exited;
  recordEndedRun(file, { id: 'a', child }, child, 'ready');
  expect(existsSync(file)).toBe(false);
});

it('is wired into the launch environment and every deliberate kill', () => {
  const source = readFileSync(join(__dirname, 'backend.ts'), 'utf8');
  expect(source).toMatch(/processOptions\.env\[RUN_ID_ENV\] = runId;/);
  expect(source).toMatch(/this\.backendRun = \{ id: runId, child \};/);
  expect(source).toMatch(/if \(deliberate\) \{\s*this\.endBackendRun\(\);/);
});
