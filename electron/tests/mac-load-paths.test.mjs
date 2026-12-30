import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { appLoadPathProblems, outsideLoadPaths } from '../mac-load-paths.mjs';

const command = (cmd, key, value) =>
  `Load command 1\n          cmd ${cmd}\n      cmdsize 112\n         ${key} ${value} (offset 12)\n`;
const BUILD_TREE = '/var/folders/q5/x/T/omnivoice-cpp-build.XXXXXX.hS6u/src/build';

test('a build-machine search path is reported (#5122)', () => {
  assert.deepEqual(outsideLoadPaths(command('LC_RPATH', 'path', BUILD_TREE)), [BUILD_TREE]);
  const brew = '/opt/homebrew/lib/libomp.dylib';
  assert.deepEqual(outsideLoadPaths(command('LC_LOAD_DYLIB', 'name', brew)), [brew]);
});

test('paths inside the app and the system are fine, and so is a library’s own name', () => {
  const fine = [
    command('LC_RPATH', 'path', '@loader_path'),
    command('LC_RPATH', 'path', '@executable_path/../Frameworks'),
    command('LC_RPATH', 'path', '/usr/lib/swift'),
    command('LC_LOAD_DYLIB', 'name', '@rpath/libggml.0.dylib'),
    command('LC_LOAD_DYLIB', 'name', '/System/Library/Frameworks/Metal.framework/Metal'),
    command('LC_ID_DYLIB', 'name', '/usr/local/lib/libffmpeg.dylib'),
  ];
  assert.deepEqual(outsideLoadPaths(fine.join('')), []);
});

test('every program in the app is read, and only programs', () => {
  const app = mkdtempSync(join(tmpdir(), 'load-paths-'));
  mkdirSync(join(app, 'Contents', 'bin'), { recursive: true });
  const machO = Buffer.from('cffaedfe00000000', 'hex');
  writeFileSync(join(app, 'Contents', 'bin', 'engine'), machO);
  writeFileSync(join(app, 'Contents', 'bin', 'notes.txt'), 'text');
  const read = [];
  const problems = appLoadPathProblems(app, (file) => {
    read.push(file);
    return command('LC_RPATH', 'path', BUILD_TREE);
  });
  assert.deepEqual(read, [join(app, 'Contents', 'bin', 'engine')]);
  assert.deepEqual(problems, [`${join('Contents', 'bin', 'engine')} -> ${BUILD_TREE}`]);
});
