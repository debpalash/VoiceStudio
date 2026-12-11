import { join } from 'node:path';
import { describe, expect, test, vi } from 'vitest';

import {
  DISTRIBUTION_TARGETS,
  distributionProfile,
  resolveDistributionTarget,
} from '../../../config/distributions.mjs';
import {
  applicationUpdatesSupported,
  applicationUpdatesUnsupportedReason,
  linuxDebUpdateApplies,
  readLinuxDebHost,
  runtimeSetupSupported,
  terminalMeetingDirectory,
  updateConfigPresent,
} from './distribution';

describe('distribution contract', () => {
  test('accepts only the four maintained distribution identities', () => {
    expect(DISTRIBUTION_TARGETS).toEqual([
      'direct',
      'microsoft-store',
      'snap-store',
      'mac-app-store',
    ]);
    expect(resolveDistributionTarget('')).toBe('direct');
    expect(resolveDistributionTarget(' snap-store ')).toBe('snap-store');
    expect(() => resolveDistributionTarget('unknown')).toThrow(
      'Unsupported VoiceStudio distribution',
    );
  });

  test('uses the build environment only when no target is passed', () => {
    vi.stubEnv('VOICESTUDIO_DISTRIBUTION', 'snap-store');
    try {
      expect(resolveDistributionTarget()).toBe('snap-store');
      expect(resolveDistributionTarget('direct')).toBe('direct');
    } finally {
      vi.unstubAllEnvs();
    }
  });

  test('records update ownership without treating Microsoft EXE listings as managed packages', () => {
    expect(distributionProfile('direct').applicationUpdates).toBe('application');
    expect(distributionProfile('microsoft-store').applicationUpdates).toBe('application');
    expect(distributionProfile('snap-store').applicationUpdates).toBe('store');
    expect(distributionProfile('mac-app-store').applicationUpdates).toBe('store');
  });

  test('store ownership cannot be bypassed by a runtime environment variable', () => {
    expect(applicationUpdatesSupported(true, 'direct', false, true)).toBe(true);
    expect(applicationUpdatesSupported(true, 'direct', true)).toBe(false);
    expect(applicationUpdatesSupported(true, 'microsoft-store', false, true)).toBe(true);
    expect(applicationUpdatesSupported(true, 'snap-store', false)).toBe(false);
    expect(applicationUpdatesSupported(true, 'mac-app-store', false)).toBe(false);
    expect(applicationUpdatesSupported(false, 'direct', false)).toBe(false);
  });

  test('a packaged build without app-update.yml cannot self-update (#3814)', () => {
    expect(applicationUpdatesUnsupportedReason(true, 'direct', false, false, true)).toBe(
      'no-update-config',
    );
    expect(applicationUpdatesUnsupportedReason(true, 'direct', false, () => true, true)).toBeNull();
    expect(applicationUpdatesUnsupportedReason(false, 'direct', false, false)).toBe('development');
    expect(applicationUpdatesUnsupportedReason(true, 'direct', true, false)).toBe(
      'package-manager',
    );
    expect(updateConfigPresent(undefined)).toBe(true);
    expect(updateConfigPresent('/nonexistent-voicestudio-resources')).toBe(false);
  });

  test('names why updates are unsupported, development first', () => {
    expect(applicationUpdatesUnsupportedReason(true, 'direct', false, true, true)).toBeNull();
    expect(applicationUpdatesUnsupportedReason(false, 'direct', true)).toBe('development');
    expect(applicationUpdatesUnsupportedReason(false, 'snap-store', false)).toBe('development');
    expect(applicationUpdatesUnsupportedReason(true, 'snap-store', true)).toBe('store');
    expect(applicationUpdatesUnsupportedReason(true, 'mac-app-store', false)).toBe('store');
    expect(applicationUpdatesUnsupportedReason(true, 'direct', true)).toBe('package-manager');
    expect(applicationUpdatesUnsupportedReason(true, 'microsoft-store', true)).toBe(
      'package-manager',
    );
  });

  test('bundled-only distributions cannot invoke runtime setup downloads', () => {
    expect(runtimeSetupSupported('direct')).toBe(true);
    expect(runtimeSetupSupported('microsoft-store')).toBe(true);
    expect(runtimeSetupSupported('snap-store')).toBe(true);
    expect(runtimeSetupSupported('mac-app-store')).toBe(false);
  });

  test('a non-Debian Linux package is package-managed even when update config exists', () => {
    expect(applicationUpdatesUnsupportedReason(true, 'direct', false, true, false)).toBe(
      'package-manager',
    );
    expect(applicationUpdatesUnsupportedReason(true, 'snap-store', false, true, false)).toBe(
      'store',
    );
    expect(applicationUpdatesUnsupportedReason(false, 'direct', false, true, false)).toBe(
      'development',
    );
  });
});

describe('linux deb update host', () => {
  const archRelease = 'ID=arch\nID_LIKE=archlinux\n';
  const ubuntuRelease = 'ID=ubuntu\nID_LIKE=debian\n';
  const mintRelease = 'ID=linuxmint\nID_LIKE=ubuntu\n';

  function host(
    files: Record<string, string | true>,
    platform: NodeJS.Platform = 'linux',
    appImage?: string,
    path = '',
  ) {
    return readLinuxDebHost(
      platform,
      appImage,
      { PATH: path },
      (file) => Object.prototype.hasOwnProperty.call(files, file),
      (file) => {
        const value = files[file];
        if (typeof value !== 'string') throw new Error(`no text for ${file}`);
        return value;
      },
    );
  }

  test('a Linux package needs both apt-get and a Debian-family host', () => {
    const arch = host({ '/etc/os-release': archRelease });
    expect(linuxDebUpdateApplies(arch)).toBe(false);
    expect(
      linuxDebUpdateApplies(
        host({
          '/etc/os-release': archRelease,
          '/usr/bin/apt-get': true,
        }),
      ),
    ).toBe(false);
    expect(
      linuxDebUpdateApplies(host({ '/etc/debian_version': '13.0\n' })),
    ).toBe(false);

    const debian = host({
      '/etc/debian_version': '13.0\n',
      '/usr/bin/apt-get': true,
    });
    expect(linuxDebUpdateApplies(debian)).toBe(true);
    expect(
      linuxDebUpdateApplies(
        host({
          '/etc/os-release': mintRelease,
          '/bin/apt-get': true,
        }),
      ),
    ).toBe(true);
    expect(
      linuxDebUpdateApplies(
        host({ '/etc/os-release': ubuntuRelease, '/usr/bin/apt-get': true }),
      ),
    ).toBe(true);
    expect(
      linuxDebUpdateApplies(
        host({
          '/etc/os-release': 'ID=pop\nID_LIKE="ubuntu debian"\n',
          '/usr/bin/apt-get': true,
        }),
      ),
    ).toBe(true);
    expect(
      linuxDebUpdateApplies(host({ '/etc/os-release': 'ID=debian\n', '/bin/apt-get': true })),
    ).toBe(true);
    expect(
      linuxDebUpdateApplies(
        host({
          '/etc/os-release': 'ID=fedora\nID_LIKE="rhel fedora"\n',
          '/usr/bin/apt-get': true,
        }),
      ),
    ).toBe(false);
    expect(
      linuxDebUpdateApplies(
        host(
          { '/etc/debian_version': '13.0\n', '/opt/bin/apt-get': true },
          'linux',
          undefined,
          '/opt/bin',
        ),
      ),
    ).toBe(true);
  });

  test('AppImage, Windows and macOS stay on the in-app updater', () => {
    expect(linuxDebUpdateApplies(host({}, 'linux', '/opt/VoiceStudio.AppImage'))).toBe(true);
    expect(linuxDebUpdateApplies(host({}, 'win32'))).toBe(true);
    expect(linuxDebUpdateApplies(host({}, 'darwin'))).toBe(true);
  });
});

describe('terminal meeting directory', () => {
  test('Mac App Store builds meet their sandboxed command in the group container', () => {
    const userData = '/container/Data/Library/Application Support/VoiceStudio';
    expect(terminalMeetingDirectory(userData, '/Users/a', 'T.sh.app')).toBe(
      join('/Users/a', 'Library', 'Group Containers', 'T.sh.app'),
    );
  });

  test('other builds keep userData', () => {
    const userData = '/Users/a/Library/Application Support/VoiceStudio';
    expect(terminalMeetingDirectory(userData, '/Users/a', '')).toBe(userData);
    expect(terminalMeetingDirectory('/data', '/Users/a')).toBe('/data');
  });
});
