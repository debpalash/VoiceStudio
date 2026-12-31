import { spawnSync } from 'node:child_process';
import './locale-encoding.mjs';
import config from '../electron-builder.config.mjs';
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { resolve, dirname, basename } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { filesUnknownToInstaller } from './installer-own-files.mjs';
import { verifyLinuxLibraries } from '../native-linux-libraries.mjs';
import { appLoadPathProblems } from '../mac-load-paths.mjs';
import {
  MAS_CLI_ENTITLEMENTS,
  MAS_CLI_IDENTIFIER,
  OMNIVOICE_TTS_MANIFEST,
  OMNIVOICE_TTS_RESOURCE_DIR,
  manifestMismatches,
  omnivoiceTtsBinaryName,
  omnivoiceTtsServerName,
  omnivoiceTtsSlug,
  readManifest,
} from '../omnivoice-tts-bundle.mjs';
import { APP_ID, PRODUCT_NAME } from '../../config/app-config.mjs';
import { verifyMediaInventory, verifyRuntimeInventory } from '../mas-runtime-bundle.mjs';
import { DISTRIBUTION_PROFILE, DISTRIBUTION_TARGET } from '../../config/distributions.mjs';
import { MAS_APP_GROUP } from '../../config/mac-app-store.mjs';
const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const installerProcessesTest = spawnSync(
  process.execPath,
  ['--test', resolve(root, 'tests/windows-installer-processes.test.mjs')],
  { encoding: 'utf8' },
);
assert.equal(
  installerProcessesTest.status,
  0,
  installerProcessesTest.stdout + installerProcessesTest.stderr,
);
const distributionIdentityTest = spawnSync(
  process.execPath,
  [
    '--test',
    resolve(root, 'tests/distribution-identity.test.mjs'),
    resolve(root, 'tests/mas-runtime-bundle.test.mjs'),
    resolve(root, 'tests/dmg-window.test.mjs'),
  ],
  { encoding: 'utf8' },
);
assert.equal(
  distributionIdentityTest.status,
  0,
  distributionIdentityTest.stdout + distributionIdentityTest.stderr,
);
if (process.platform === 'linux') {
  const librariesTest = spawnSync(
    process.execPath,
    ['--test', resolve(root, 'tests/native-linux-libraries.test.mjs')],
    { encoding: 'utf8' },
  );
  assert.equal(librariesTest.status, 0, librariesTest.stdout + librariesTest.stderr);
}
const require = createRequire(import.meta.url);
const artifactRequested = process.argv.includes('--artifact');
const artifactArch = process.env.VOICESTUDIO_RUST_TARGET?.startsWith('aarch64')
  ? 'arm64'
  : process.env.VOICESTUDIO_RUST_TARGET?.startsWith('x86_64')
    ? 'x64'
    : process.arch;
const artifactCandidates =
  process.platform === 'win32'
    ? artifactArch === 'arm64'
      ? ['release/win-arm64-unpacked', 'release/win-unpacked']
      : ['release/win-unpacked']
    : process.platform === 'darwin'
      ? DISTRIBUTION_TARGET === 'mac-app-store'
        ? artifactArch === 'arm64'
          ? [
              `release/mas-arm64/${PRODUCT_NAME}.app/Contents`,
              `release/mas/${PRODUCT_NAME}.app/Contents`,
            ]
          : [
              `release/mas/${PRODUCT_NAME}.app/Contents`,
              `release/mas-x64/${PRODUCT_NAME}.app/Contents`,
            ]
        : artifactArch === 'arm64'
          ? [
              `release/mac-arm64/${PRODUCT_NAME}.app/Contents`,
              `release/mac/${PRODUCT_NAME}.app/Contents`,
            ]
          : [
              `release/mac/${PRODUCT_NAME}.app/Contents`,
              `release/mac-x64/${PRODUCT_NAME}.app/Contents`,
            ]
      : artifactArch === 'arm64'
        ? ['release/linux-arm64-unpacked', 'release/linux-unpacked']
        : ['release/linux-unpacked'];
const artifactRoot = resolve(
  root,
  artifactCandidates.find((candidate) => existsSync(resolve(root, candidate))) ??
    artifactCandidates[0],
);
const artifactResources = resolve(
  artifactRoot,
  process.platform === 'darwin' ? 'Resources' : 'resources',
);
const artifactExecutable = resolve(
  artifactRoot,
  process.platform === 'win32'
    ? `${PRODUCT_NAME}.exe`
    : process.platform === 'darwin'
      ? `MacOS/${PRODUCT_NAME}`
      : (config.linux.executableName ?? 'voicestudio-electron'),
);
const electronPackage = JSON.parse(readFileSync(resolve(root, 'package.json'), 'utf8'));
assert.match(electronPackage.author?.email ?? '', /@/, 'Linux package declares a maintainer email');
assert.equal(config.productName, PRODUCT_NAME, 'Builder uses the central product name');
assert.equal(
  config.appId,
  DISTRIBUTION_TARGET === 'mac-app-store' ? 'sh.voicestudio.mac' : APP_ID,
  'Builder uses the registered identity for the selected distribution',
);
const storeLabel = {
  'microsoft-store': 'MicrosoftStore-',
  'mac-app-store': 'MacAppStore-',
}[DISTRIBUTION_TARGET];
assert.equal(
  config.artifactName,
  `${PRODUCT_NAME}-${storeLabel ?? ''}\${version}-\${os}-\${arch}.\${ext}`,
  'Direct downloads are VoiceStudio-<version>-<os>-<arch>; store packages stay labelled',
);
assert.equal(
  config.extraMetadata.voicestudioDistribution,
  DISTRIBUTION_TARGET,
  'Package records its immutable distribution identity',
);
assert.equal(
  config.extraMetadata.voicestudioUpdateOwner,
  DISTRIBUTION_PROFILE.applicationUpdates,
  'Package records who owns application updates',
);
if (DISTRIBUTION_TARGET === 'microsoft-store') {
  assert.equal(
    config.extraMetadata.author.name,
    'Yupcha Softwares Private Limited',
    'Microsoft Store uninstall metadata uses the legal publisher',
  );
} else {
  assert.equal(
    config.extraMetadata.author,
    undefined,
    'Direct package author metadata is unchanged',
  );
}
assert.equal(
  config.extraMetadata.desktopName,
  PRODUCT_NAME,
  'Linux desktop identity stays branded',
);
assert.equal(
  config.linux.syncDesktopName,
  true,
  'Linux window and desktop entry share one identity',
);
assert(config.mac.extendInfo.NSMicrophoneUsageDescription.includes(PRODUCT_NAME));
assert(config.mac.extendInfo.NSAudioCaptureUsageDescription.includes(PRODUCT_NAME));
for (const entitlementFile of [config.mac.entitlements, config.mac.entitlementsInherit]) {
  const entitlements = readFileSync(resolve(root, entitlementFile), 'utf8');
  assert.match(entitlements, /<key>com\.apple\.security\.device\.audio-input<\/key>\s*<true\s*\/>/);
  assert.match(entitlements, /<key>com\.apple\.security\.cs\.allow-jit<\/key>\s*<true\s*\/>/);
}
if (DISTRIBUTION_TARGET !== 'mac-app-store') {
  assert.equal(
    config.mac.identity,
    process.env.CSC_LINK ? undefined : '-',
    'Unsigned macOS builds are signed ad hoc so the bundle signature stays valid',
  );
  if (config.mac.identity === '-') assert.equal(config.mac.hardenedRuntime, false);
}
if (DISTRIBUTION_TARGET === 'mac-app-store') {
  assert.deepEqual(config.mac.target, ['mas'], 'Mac App Store builds only the MAS package');
  assert.equal(config.mac.notarize, false, 'Apple handles Mac App Store notarization');
  assert.equal(config.mac.hardenedRuntime, false, 'MAS uses App Sandbox instead of Developer ID');
  assert.equal(config.mas.entitlements, 'build/entitlements.mas.plist');
  assert.equal(config.mas.entitlementsInherit, 'build/entitlements.mas.inherit.plist');
  const appEntitlements = readFileSync(resolve(root, config.mas.entitlements), 'utf8');
  for (const key of [
    'com.apple.security.app-sandbox',
    'com.apple.security.cs.allow-jit',
    'com.apple.security.device.audio-input',
    'com.apple.security.files.user-selected.read-write',
    'com.apple.security.files.bookmarks.app-scope',
    'com.apple.security.network.client',
    'com.apple.security.network.server',
  ]) {
    assert.match(
      appEntitlements,
      new RegExp(`<key>${key.replaceAll('.', '\\.')}</key>\\s*<true\\s*/>`),
    );
  }
  // The signed identity must match the store record and provisioning profile.
  const masIdentity = JSON.parse(readFileSync(resolve(root, '../store/metadata.json'), 'utf8'))
    .identity.macAppStore;
  assert.match(masIdentity.teamId, /^[A-Z0-9]{10}$/, 'MAS team ID is recorded');
  const appIdentifier = `${masIdentity.teamId}.${masIdentity.applicationId}`;
  const escaped = (value) => value.replaceAll('.', '\\.');
  const plistString = (key) =>
    appEntitlements.match(
      new RegExp(`<key>${escaped(key)}</key>\\s*<string>([^<]+)</string>`),
    )?.[1];
  assert.equal(plistString('com.apple.application-identifier'), appIdentifier);
  assert.equal(plistString('com.apple.developer.team-identifier'), masIdentity.teamId);
  assert.match(
    appEntitlements,
    new RegExp(
      `<key>com\\.apple\\.security\\.application-groups</key>\\s*<array>\\s*<string>${escaped(appIdentifier)}</string>`,
    ),
    'Electron MAS IPC needs the team-prefixed application group',
  );
  assert.equal(config.appId, masIdentity.applicationId);
  assert.equal(config.mac.extendInfo.ElectronTeamID, masIdentity.teamId);
  assert.equal(config.mac.extendInfo.ITSAppUsesNonExemptEncryption, false);
  const inheritedEntitlements = readFileSync(resolve(root, config.mas.entitlementsInherit), 'utf8');
  for (const key of ['com.apple.security.app-sandbox', 'com.apple.security.inherit']) {
    assert.match(
      inheritedEntitlements,
      new RegExp(`<key>${key.replaceAll('.', '\\.')}</key>\\s*<true\\s*/>`),
    );
  }
  // The terminal command runs from Terminal, outside the app's sandbox: its own
  // sandbox, never `inherit` (an inheriting tool with no sandboxed parent is killed).
  const cliEntitlements = readFileSync(MAS_CLI_ENTITLEMENTS, 'utf8');
  assert.match(cliEntitlements, /<key>com\.apple\.security\.app-sandbox<\/key>\s*<true\s*\/>/);
  assert.match(cliEntitlements, /<key>com\.apple\.security\.network\.client<\/key>\s*<true\s*\/>/);
  assert.doesNotMatch(cliEntitlements, /com\.apple\.security\.inherit/);
  assert.match(
    cliEntitlements,
    new RegExp(`<key>com\\.apple\\.security\\.application-groups</key>\\s*<array>\\s*<string>${escaped(MAS_APP_GROUP)}</string>`),
    'The command shares the app group container',
  );
  assert.equal(MAS_APP_GROUP, appIdentifier);
  assert(MAS_CLI_IDENTIFIER.startsWith(`${masIdentity.applicationId}.`));
} else {
  assert.deepEqual(config.mac.target, ['dmg', 'zip'], 'Direct macOS artifacts stay unchanged');
}
if (process.platform === 'win32')
  assert.equal(
    process.env.ELECTRON_BUILDER_7Z_FILTER?.toUpperCase(),
    'BCJ',
    'NSIS payloads use a filter the Nsis7z extractor can decode (#4700)',
  );
const project = readFileSync(resolve(root, '../pyproject.toml'), 'utf8');
const readme = project.match(/^readme\s*=\s*"([^"]+)"/m)?.[1];
assert(readme, 'Python project declares a README');
for (const resource of [
  readme,
  'LICENSE',
  'LICENSE-NOTICE.md',
  'electron/T3CODE-LICENSE.txt',
  'pyproject.toml',
  'uv.lock',
  'backend',
  'omnivoice',
  'config/app.json',
  'config/analytics.json',
  'config/diagnostics.json',
  'config/supermetry-app.generated.json',
]) {
  const entry = config.extraResources.find((item) => item.to === resource);
  assert(entry && existsSync(resolve(root, entry.from)), 'Required resource: ' + resource);
  if (artifactRequested)
    assert(existsSync(resolve(artifactResources, resource)), 'Packaged resource: ' + resource);
}
// #2599: LAN devices load the web UI from the backend, which serves this
// build from the app's resources. Without it they only get an error page.
const webUi = config.extraResources.find((item) => item.to === 'frontend/dist');
assert(webUi, 'Required resource: frontend/dist (web UI for LAN sharing)');
for (const [label, dir] of [
  ['Built', resolve(root, webUi.from)],
  ...(artifactRequested ? [['Packaged', resolve(artifactResources, webUi.to)]] : []),
]) {
  const index = resolve(dir, 'index.html');
  assert(existsSync(index), `${label} web UI entry (run build:web first): ${index}`);
  const html = readFileSync(index, 'utf8');
  for (const [, asset] of html.matchAll(/(?:src|href)="\/(assets\/[^"]+)"/g)) {
    assert(existsSync(resolve(dir, asset)), `${label} web UI asset: ${asset}`);
  }
}
const bundledUvSource = config.extraResources.find((item) => /^tools\/uv(?:\.exe)?$/.test(item.to));
if (
  DISTRIBUTION_TARGET !== 'mac-app-store' &&
  (process.env.VOICESTUDIO_RUST_TARGET || process.env.VOICESTUDIO_BUNDLED_UV)
) {
  assert(bundledUvSource, 'Release builds package the pinned uv executable');
  assert(existsSync(bundledUvSource.from), 'Bundled uv source exists');
}
if (DISTRIBUTION_TARGET === 'mac-app-store') {
  assert.equal(bundledUvSource, undefined, 'MAS never ships an executable installer');
  for (const resource of ['python-runtime', 'media-tools']) {
    assert.equal(
      config.extraResources.some((item) => item.to === resource),
      artifactArch === 'arm64',
      `Only Apple silicon MAS packages stage ${resource}`,
    );
  }
  if (artifactRequested && artifactArch === 'arm64') {
    verifyRuntimeInventory(
      resolve(artifactResources, 'python-runtime'),
      resolve(root, '../uv.lock'),
      artifactArch === 'arm64' ? 'arm64' : 'x86_64',
    );
    verifyMediaInventory(resolve(artifactResources, 'media-tools'));
  }
}
// #4962: updates keep every file the installer does not know, for the user. An app file
// missing from its list would survive each update as an old copy.
if (artifactRequested && process.platform === 'win32') {
  assert.deepEqual(
    filesUnknownToInstaller(readdirSync(artifactRoot), PRODUCT_NAME),
    [],
    'Add these app files to keepIsOurs in packaging/keep-user-files.nsh',
  );
}
if (artifactRequested && bundledUvSource) {
  assert(existsSync(resolve(artifactResources, bundledUvSource.to)), 'Packaged uv executable');
}
// Diagnostics from external tools can carry the builder's home directory.
const redactHome = (text) =>
  String(text ?? '').replace(/(?:\/Users\/|\/home\/|[A-Za-z]:\\Users\\)[^/\\\s'"]+/g, '<home>');
// #2780: release and rehearsal builds ship the OmniVoice GGUF runtime where
// the backend looks for it (resources/bin/omnivoice-tts-<slug>). The workflow
// names the slug it staged; it must be the one this target's backend resolves.
const omnivoiceTtsPlatform = process.env.VOICESTUDIO_OMNIVOICE_TTS_PLATFORM;
if (omnivoiceTtsPlatform) {
  assert.equal(
    omnivoiceTtsPlatform,
    omnivoiceTtsSlug(process.platform, artifactArch),
    'Staged GGUF runtime matches the backend slug for this target',
  );
  const runtime = config.extraResources.find((item) => item.to === OMNIVOICE_TTS_RESOURCE_DIR);
  assert(runtime, 'Release builds package the OmniVoice GGUF runtime');
  const binary = omnivoiceTtsBinaryName(omnivoiceTtsPlatform);
  const server = omnivoiceTtsServerName(omnivoiceTtsPlatform);
  const dirs = [['Staged', runtime.from]];
  if (artifactRequested) {
    dirs.push(['Packaged', resolve(artifactResources, OMNIVOICE_TTS_RESOURCE_DIR)]);
  }
  for (const [label, dir] of dirs) {
    const file = resolve(dir, binary);
    assert(existsSync(file) && statSync(file).size > 0, `${label} GGUF runtime: ${binary}`);
    const serverFile = resolve(dir, server);
    assert(
      existsSync(serverFile) && statSync(serverFile).size > 0,
      `${label} GGUF resident server: ${server}`,
    );
    for (const name of [binary, server]) {
      assert(
        readManifest(resolve(dir, OMNIVOICE_TTS_MANIFEST)).has(name),
        `${label} ${OMNIVOICE_TTS_MANIFEST} covers ${name}`,
      );
    }
    assert.deepEqual(manifestMismatches(dir), [], `${label} GGUF runtime matches its manifest`);
  }
  if (artifactRequested && process.platform !== 'win32') {
    for (const name of [binary, server]) {
      const packaged = resolve(artifactResources, OMNIVOICE_TTS_RESOURCE_DIR, name);
      assert(statSync(packaged).mode & 0o111, `Packaged ${name} is executable`);
    }
  }
  if (artifactRequested && process.platform === 'darwin') {
    for (const name of [binary, server]) {
      const packaged = resolve(artifactResources, OMNIVOICE_TTS_RESOURCE_DIR, name);
      const verify = spawnSync('codesign', ['--verify', '--strict', packaged], { encoding: 'utf8' });
      assert.equal(verify.status, 0, `Packaged ${name} is signed: ${redactHome(verify.stderr)}`);
    }
  }
  // A signed Mac app ignores the loader variables the backend sets, so the
  // packaged runtime must find its libraries without them (#5122). The Mac App
  // Store copy only runs inside the app's sandbox; its paths are checked below.
  if (artifactRequested && DISTRIBUTION_TARGET !== 'mac-app-store') {
    const env = { ...process.env };
    for (const name of Object.keys(env))
      if (/^(?:DYLD_|LD_LIBRARY_PATH$)/.test(name)) delete env[name];
    for (const name of [binary, server]) {
      const packaged = resolve(artifactResources, OMNIVOICE_TTS_RESOURCE_DIR, name);
      const start = spawnSync(packaged, ['--help'], { encoding: 'utf8', env, timeout: 60_000 });
      assert.equal(
        start.status,
        0,
        `Packaged ${name} starts: ${redactHome(start.error ?? start.stderr)}`,
      );
    }
  }
}
if (artifactRequested && process.platform === 'darwin') {
  assert.deepEqual(
    appLoadPathProblems(resolve(artifactResources, '../..')).map(redactHome),
    [],
    'Programs in the Mac app look for libraries only inside the app',
  );
}
assert.equal(
  config.extraMetadata.version,
  JSON.parse(readFileSync(resolve(root, '../package.json'))).version,
);
const platformIcons = {
  win: 'build/icons/icon.ico',
  mac: 'build/icons/icon.icns',
  linux: 'build/icons/icon.png',
};
for (const [platform, icon] of Object.entries(platformIcons)) {
  assert.equal(config[platform].icon, icon, `${platform} uses the shared VoiceStudio icon`);
  assert(existsSync(resolve(root, icon)), `${platform} VoiceStudio icon exists`);
}
for (const icon of [
  'brand/icon.png',
  'brand/icon-macos.png',
  'brand/icon.ico',
  'brand/32x32.png',
  'brand/tray-recording.png',
  'brand/trayTemplate.png',
  'brand/trayRecordingTemplate.png',
]) {
  const entry = config.extraResources.find((item) => item.to === icon);
  assert(entry && existsSync(resolve(root, entry.from)), `Runtime icon: ${icon}`);
  if (artifactRequested) {
    assert(existsSync(resolve(artifactResources, icon)), `Packaged runtime icon: ${icon}`);
  }
}
assert.equal(typeof config.afterPack, 'function', 'Native helper must be built before signing');
// electron-builder UNIONS an explicit per-target `arch` with the --x64/--arm64
// CLI flag, so `--win --arm64` over `{ target: 'nsis', arch: ['x64'] }` also
// packages x64, and its native helper needs a toolchain the runner lacks. The
// CLI matrix alone picks the architecture; the default is the host's.
for (const platform of ['win', 'mac', 'linux']) {
  for (const target of [config[platform]?.target ?? []].flat()) {
    assert(
      typeof target === 'string' || target.arch === undefined,
      `${platform} target ${target.target} must not pin arch; CLI flags choose it`,
    );
  }
}
if (artifactRequested) {
  const cliCommand = resolve(artifactResources, 'cli',
    'voicestudio' + (process.platform === 'win32' ? '.exe' : ''));
  assert(existsSync(cliCommand), 'Packaged unified command with its own interpreter');
  if (DISTRIBUTION_TARGET === 'mac-app-store') {
    const signed = spawnSync('codesign', ['--display', '--entitlements', '-', '--xml', cliCommand], {
      encoding: 'utf8',
    });
    assert.equal(signed.status, 0, signed.stderr);
    assert.match(signed.stdout, /com\.apple\.security\.app-sandbox/);
    assert.doesNotMatch(signed.stdout, /com\.apple\.security\.inherit/, 'Command runs in its own sandbox');
    assert.match(signed.stdout, new RegExp(MAS_APP_GROUP.replaceAll('.', '\\.')));
    const manifest = JSON.parse(readFileSync(resolve(dirname(cliCommand), 'desktop.json'), 'utf8'));
    assert.equal(manifest.appGroup, MAS_APP_GROUP);
    // macOS refuses to run code signed for Mac App Store distribution outside
    // the store (the process is killed), so the store artifact's command is
    // verified by signature here; a development-signed build runs it
    // (store/mac-app-store.md).
    const verified = spawnSync('codesign', ['--verify', '--strict', cliCommand], { encoding: 'utf8' });
    assert.equal(verified.status, 0, verified.stderr);
  } else {
    const failure = (run) => `${run.signal ? `killed by ${run.signal}\n` : ''}${run.stderr}`;
    const cliVersion = spawnSync(cliCommand, ['version', '--json'], { encoding: 'utf8' });
    assert.equal(cliVersion.status, 0, failure(cliVersion));
    assert.equal(JSON.parse(cliVersion.stdout).version, config.extraMetadata.version);
    const cliHelp = spawnSync(cliCommand, ['--help'], { encoding: 'utf8' });
    assert.equal(cliHelp.status, 0, failure(cliHelp));
  }
  if (process.platform === 'linux') {
    await verifyLinuxLibraries(resolve(artifactResources, 'native/voicestudio-desktop-bridge'));
  }
  const tinyLibrary = { darwin: 'libtinyasr.dylib', linux: 'libtinyasr.so', win32: 'tinyasr.dll' };
  for (const file of [tinyLibrary[process.platform], 'TinyASR-LICENSE.txt']) {
    assert(existsSync(resolve(artifactResources, 'tools/asr', file)), 'Missing TinyASR file ' + file);
  }
  assert(existsSync(artifactExecutable), 'Packaged VoiceStudio executable');
  assert(
    existsSync(
      resolve(
        artifactResources,
        'native',
        'voicestudio-desktop-bridge' + (process.platform === 'win32' ? '.exe' : ''),
      ),
    ),
    'Packaged native dictation helper',
  );
}

const hostIsNode = /^node(?:\.exe)?$/i.test(basename(process.execPath));
const syntaxRuntime = hostIsNode ? process.execPath : require('electron');
for (const entry of ['out/main/index.js', 'out/preload/index.mjs']) {
  const check = spawnSync(syntaxRuntime, ['--check', resolve(root, entry)], {
    encoding: 'utf8',
    env: hostIsNode ? process.env : { ...process.env, ELECTRON_RUN_AS_NODE: '1' },
  });
  assert.equal(check.status, 0, `Built entry must parse: ${entry}\n${check.stderr}`);
}

const rendererHtml = readFileSync(resolve(root, 'out/renderer/index.html'), 'utf8');
const earlyCapture = rendererHtml.indexOf('early-error-capture.js');
const rendererModule = rendererHtml.search(/<script[^>]+type="module"/);
assert(earlyCapture >= 0, 'Renderer packages the early error capture');
assert(
  rendererModule < 0 || earlyCapture < rendererModule,
  'Early error capture loads before the renderer module graph',
);
assert(
  existsSync(resolve(root, 'out/renderer/early-error-capture.js')),
  'Early error capture is a standalone classic script',
);

console.log(
  `PASS: built entry syntax, Python and web UI resource contract, app version source${artifactRequested ? ` and ${process.platform} artifact` : ''}`,
);
