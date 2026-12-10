import { existsSync, readFileSync } from 'node:fs';
import { join, posix } from 'node:path';
import {
  DISTRIBUTION_PROFILES,
  type DistributionProfile,
  type DistributionTarget,
} from '../../../config/distributions.mjs';

export const CURRENT_DISTRIBUTION = __DISTRIBUTION_TARGET__ as DistributionTarget;

/**
 * Where the app and its terminal command meet: the Mac App Store build's
 * shared group container (both are sandboxed, each in its own container), or
 * userData everywhere else. `home` must be the account's real home; inside the
 * sandbox `os.homedir()` is the app's container.
 */
export function terminalMeetingDirectory(
  userData: string,
  home: string,
  group: string = __MAS_APP_GROUP__,
): string {
  return group ? join(home, 'Library', 'Group Containers', group) : userData;
}

export function currentDistributionProfile(): DistributionProfile {
  return DISTRIBUTION_PROFILES[CURRENT_DISTRIBUTION];
}

/**
 * Why this build cannot update itself, or null when it can. A fixed enum so
 * the renderer can say the real reason without seeing paths or settings.
 */
export type UpdateUnsupportedReason =
  | 'development'
  | 'store'
  | 'package-manager'
  | 'no-update-config';

/**
 * electron-updater reads `app-update.yml` from the app's resources. Release
 * installers carry it; a custom or unpackaged build may not, and every update
 * check then fails with a raw ENOENT (#3814). Without a resources path (tests,
 * dev runs) there is nothing to check, so the file counts as present.
 */
export function updateConfigPresent(
  resourcesPath: string | undefined = process.resourcesPath,
): boolean {
  return !resourcesPath || existsSync(join(resourcesPath, 'app-update.yml'));
}

export interface LinuxDebHost {
  platform: NodeJS.Platform;
  appImage?: string;
  aptGetAvailable: boolean;
  debianFamily: boolean;
}

const APT_GET_PATHS = ['/usr/bin/apt-get', '/bin/apt-get'] as const;
const DEBIAN_VERSION = '/etc/debian_version';
const OS_RELEASE = '/etc/os-release';

export function linuxDebUpdateApplies(host: LinuxDebHost): boolean {
  if (host.platform !== 'linux' || host.appImage) return true;
  return host.aptGetAvailable && host.debianFamily;
}

function fileExists(path: string, exists: (path: string) => boolean): boolean {
  try {
    return exists(path);
  } catch {
    return false;
  }
}

function debianFamilyOsRelease(text: string): boolean {
  const ids = new Set<string>();
  for (const line of text.split('\n')) {
    const match = /^(?:ID|ID_LIKE)=(?:"([^"]*)"|'([^']*)'|(\S+))/.exec(line.trim());
    if (!match) continue;
    for (const id of (match[1] ?? match[2] ?? match[3] ?? '').split(/\s+/)) {
      if (id) ids.add(id.toLowerCase());
    }
  }
  return ids.has('debian') || ids.has('ubuntu');
}

function aptGetAvailable(env: NodeJS.ProcessEnv, exists: (path: string) => boolean): boolean {
  if (APT_GET_PATHS.some((path) => fileExists(path, exists))) return true;
  return (env.PATH ?? '').split(':').some((dir) => {
    const trimmed = dir.trim();
    return trimmed !== '' && fileExists(posix.join(trimmed, 'apt-get'), exists);
  });
}

function debianFamilyHost(
  exists: (path: string) => boolean,
  read: (path: string) => string,
): boolean {
  if (fileExists(DEBIAN_VERSION, exists)) return true;
  if (!fileExists(OS_RELEASE, exists)) return false;
  try {
    return debianFamilyOsRelease(read(OS_RELEASE));
  } catch {
    return false;
  }
}

export function readLinuxDebHost(
  platform: NodeJS.Platform = process.platform,
  appImage: string | undefined = process.env.APPIMAGE,
  env: NodeJS.ProcessEnv = process.env,
  exists: (path: string) => boolean = existsSync,
  read: (path: string) => string = (path) => readFileSync(path, 'utf8'),
): LinuxDebHost {
  if (platform !== 'linux' || appImage) {
    return { platform, appImage, aptGetAvailable: true, debianFamily: true };
  }
  return {
    platform,
    appImage,
    aptGetAvailable: aptGetAvailable(env, exists),
    debianFamily: debianFamilyHost(exists, read),
  };
}

export function applicationUpdatesUnsupportedReason(
  packaged: boolean,
  target: DistributionTarget = CURRENT_DISTRIBUTION,
  disabledByEnvironment = process.env.VOICESTUDIO_DISABLE_UPDATER === '1',
  hasUpdateConfig: boolean | (() => boolean) = updateConfigPresent,
  linuxDebUpdate: boolean | (() => boolean) = () => linuxDebUpdateApplies(readLinuxDebHost()),
): UpdateUnsupportedReason | null {
  if (!packaged) return 'development';
  if (DISTRIBUTION_PROFILES[target].applicationUpdates !== 'application') return 'store';
  if (disabledByEnvironment) return 'package-manager';
  if (!(typeof linuxDebUpdate === 'function' ? linuxDebUpdate() : linuxDebUpdate))
    return 'package-manager';
  if (!(typeof hasUpdateConfig === 'function' ? hasUpdateConfig() : hasUpdateConfig))
    return 'no-update-config';
  return null;
}

export function applicationUpdatesSupported(
  packaged: boolean,
  target: DistributionTarget = CURRENT_DISTRIBUTION,
  disabledByEnvironment = process.env.VOICESTUDIO_DISABLE_UPDATER === '1',
  linuxDebUpdate: boolean | (() => boolean) = () => linuxDebUpdateApplies(readLinuxDebHost()),
): boolean {
  return (
    applicationUpdatesUnsupportedReason(
      packaged,
      target,
      disabledByEnvironment,
      updateConfigPresent,
      linuxDebUpdate,
    ) === null
  );
}

export function runtimeSetupSupported(target: DistributionTarget = CURRENT_DISTRIBUTION): boolean {
  return DISTRIBUTION_PROFILES[target].runtimeCode === 'user-initiated-download';
}
