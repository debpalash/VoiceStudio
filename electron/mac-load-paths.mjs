// Library paths recorded in the Mac app's programs must stay inside the app.
//
// A path left over from the build machine makes Gatekeeper refuse the app in
// Finder even though it is signed and notarized, `codesign` and `spctl` accept
// it, and it may keep the program from finding its libraries (#5122).
import { execFileSync } from 'node:child_process';
import { readdirSync } from 'node:fs';
import { join, relative } from 'node:path';
import { isMachO } from './omnivoice-tts-bundle.mjs';

const ALLOWED = /^(?:@(?:loader_path|executable_path|rpath)(?:\/|$)|\/usr\/lib\/|\/System\/)/;
const LOADS = new Set([
  'LC_RPATH',
  'LC_LOAD_DYLIB',
  'LC_LOAD_WEAK_DYLIB',
  'LC_REEXPORT_DYLIB',
  'LC_LAZY_LOAD_DYLIB',
]);

/** Library and search paths in `otool -l` output that leave the app and the system. */
export function outsideLoadPaths(otoolOutput) {
  const outside = new Set();
  let command = '';
  for (const line of otoolOutput.split('\n')) {
    const cmd = line.match(/^\s*cmd (\S+)/);
    if (cmd) command = cmd[1];
    const path = line.match(/^\s*(?:path|name) (.+) \(offset \d+\)$/);
    if (path && LOADS.has(command) && !ALLOWED.test(path[1])) outside.add(path[1]);
  }
  return [...outside];
}

// -m: "Helper (GPU)" is a file name, not a member of an archive called "Helper".
const readLoadCommands = (file) =>
  execFileSync('otool', ['-m', '-l', file], { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 });

/** Every program and library under `app` that points outside it, as `file -> path`. */
export function appLoadPathProblems(app, read = readLoadCommands) {
  const problems = [];
  const visit = (dir) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const file = join(dir, entry.name);
      if (entry.isDirectory()) visit(file);
      else if (entry.isFile() && isMachO(file))
        for (const path of outsideLoadPaths(read(file)))
          problems.push(`${relative(app, file)} -> ${path}`);
    }
  };
  visit(app);
  return problems;
}
