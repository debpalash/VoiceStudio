import { execFileSync } from 'node:child_process';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { nativeTarget } from './native-helper-build.mjs';

const root = dirname(fileURLToPath(import.meta.url));

export function packageSpeechWorker(context) {
  const arch = ['ia32', 'x64', 'armv7l', 'arm64', 'universal'][context.arch];
  const build = join(root, 'build', 'asr-' + arch);
  const platform = context.electronPlatformName;
  const options = [];
  if (platform === 'darwin' || platform === 'mas') {
    options.push('-DCMAKE_OSX_ARCHITECTURES=' + (arch === 'x64' ? 'x86_64' : arch));
  } else if (platform === 'win32') {
    options.push('-A', arch === 'arm64' ? 'ARM64' : 'x64');
  }
  const cmake = (...args) => execFileSync('cmake', args, { stdio: 'inherit' });
  cmake(
    '-S',
    resolve(root, '../native/speech-recognition'),
    '-B',
    build,
    '-DCMAKE_BUILD_TYPE=Release',
    ...options,
  );
  cmake('--build', build, '--config', 'Release', '--target', 'vs-asr', '--parallel', '4');
  const resources = context.packager.getResourcesDir(context.appOutDir);
  cmake(
    '--install',
    build,
    '--config',
    'Release',
    '--component',
    'VoiceStudioAsr',
    '--prefix',
    join(resources, 'tools/asr'),
  );
  // The DLL loads inside Python, which is x64 on both Windows architectures.
  const pythonArch = platform === 'win32' ? 'x64' : arch;
  if (platform === 'win32' && arch === 'arm64') {
    execFileSync('rustup', ['target', 'add', nativeTarget(platform, pythonArch)], {
      stdio: 'inherit',
    });
  }
  execFileSync(
    process.platform === 'win32' ? 'python' : 'python3',
    [
      resolve(root, '../scripts/build_tinyasr.py'),
      '--target',
      nativeTarget(platform === 'mas' ? 'darwin' : platform, pythonArch),
      '--output',
      join(resources, 'tools/asr'),
    ],
    { stdio: 'inherit' },
  );
}
