import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

const root = fileURLToPath(new URL('../..', import.meta.url));

for (const distribution of ['direct', 'microsoft-store', 'snap-store', 'mac-app-store']) {
  test(`${distribution} packages use their registered application identity`, () => {
    const applicationId = execFileSync(
      process.execPath,
      [
        '--input-type=module',
        '-e',
        "import config from './electron/electron-builder.config.mjs'; console.log(config.appId)",
      ],
      {
        cwd: root,
        env: { ...process.env, VOICESTUDIO_DISTRIBUTION: distribution },
        encoding: 'utf8',
      },
    ).trim();
    assert.equal(
      applicationId,
      distribution === 'mac-app-store' ? 'sh.voicestudio.mac' : 'com.voicestudio.desktop',
    );
  });
}

test('the open-source Mac App Store build never targets the VoiceStudio Pro listing', async () => {
  const { readFile } = await import('node:fs/promises');
  const store = JSON.parse(await readFile(new URL('../../store/metadata.json', import.meta.url), 'utf8'));
  const mas = store.identity.macAppStore;
  // VoiceStudio Pro for Mac (sh.voicestudio.pro, App Store Connect 6829361961) is a separate product.
  assert.equal(mas.applicationId, 'sh.voicestudio.mac');
  assert.equal(mas.appStoreConnectId, '6845800088');
  for (const file of ['entitlements.mas.plist', 'entitlements.mas.cli.plist']) {
    const plist = await readFile(new URL(`../build/${file}`, import.meta.url), 'utf8');
    assert.doesNotMatch(plist, /sh\.voicestudio\.pro/, file);
  }
});

test('Mac App Store builds send App Store Connect an X.Y.Z marketing version', async () => {
  const { macAppStoreShortVersion } = await import('../electron-builder.config.mjs');
  assert.equal(macAppStoreShortVersion('0.6.1'), '0.6.1');
  assert.equal(macAppStoreShortVersion('0.6.1-beta.0'), '0.6.1');
  assert.equal(macAppStoreShortVersion('0.6.1-beta.12'), '0.6.1');
  assert.throws(() => macAppStoreShortVersion('0.6.1-rc.1'));
});

for (const [arch, target] of [
  ['arm64', 'aarch64-apple-darwin'],
  ['x64', 'x86_64-apple-darwin'],
]) {
  test(`MAS ${arch} runtime resources follow the supported local-backend architecture`, () => {
    const resources = JSON.parse(
      execFileSync(
        process.execPath,
        [
          '--input-type=module',
          '-e',
          "import config from './electron/electron-builder.config.mjs'; console.log(JSON.stringify(config.extraResources.map(item=>item.to)))",
        ],
        {
          cwd: root,
          env: {
            ...process.env,
            VOICESTUDIO_DISTRIBUTION: 'mac-app-store',
            VOICESTUDIO_RUST_TARGET: target,
          },
          encoding: 'utf8',
        },
      ),
    );
    assert.equal(resources.includes('python-runtime'), arch === 'arm64');
    assert.equal(resources.includes('media-tools'), arch === 'arm64');
    assert.equal(
      resources.some((name) => name.startsWith('tools/uv')),
      false,
    );
  });
}
