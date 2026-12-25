import { realpathSync } from 'node:fs';
import { app } from 'electron';
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';

/** The real location of a path that may not exist yet (links, 8.3 names, case). */
function real(path: string): string {
  const full = resolve(path);
  try {
    return realpathSync.native(full);
  } catch {
    const parent = dirname(full);
    return parent === full ? full : join(real(parent), basename(full));
  }
}

/** The folder an update replaces: the .app bundle on macOS, else the program's folder. */
export function appFolder(exe = app.getPath('exe'), platform = process.platform): string {
  const folder = dirname(exe);
  return platform === 'darwin' && /\.app\/Contents\/MacOS$/.test(folder)
    ? resolve(folder, '..', '..')
    : folder;
}

/**
 * Updates and uninstalls delete the app's folder, and with it any voices, projects
 * or models stored there (#4962), so no storage location may be inside it.
 */
export function isInAppFolder(path: string, folder = appFolder()): boolean {
  const steps = relative(real(folder), real(path));
  return !(steps === '..' || steps.startsWith(`..${sep}`) || isAbsolute(steps));
}

export function assertOutsideAppFolder(path: string, folder = appFolder()): void {
  if (isInAppFolder(path, folder)) throw new Error('inside_app_folder');
}
