import { existsSync, mkdirSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { randomUUID } from 'node:crypto';
import { dirname, join } from 'node:path';

/** A file inside the private folder Windows keeps for one packaged (Store) app. */
export const PACKAGE_STORE_RE = /[\\/]Packages[\\/][^\\/]+[\\/]LocalCache[\\/]/i;

const inPackageStore = (folder: string) => PACKAGE_STORE_RE.test(`${folder}\\`);

function realPath(path: string): string | null {
  try {
    return realpathSync.native(path);
  } catch {
    return null;
  }
}

const isStoreApp = () => process.platform === 'win32' && process.windowsStore === true;

/**
 * The folder that programs outside the package see for this one. Windows redirects AppData
 * folders a Microsoft Store app creates into its package folder, but uv and Python run
 * outside the package and look in the plain folder (#5108). Folders that already existed
 * there are not redirected, so only a real write tells.
 */
function realStoreFolder(folder: string, store: boolean): string {
  if (!store || inPackageStore(folder)) return folder;
  const probe = join(folder, `.write-probe-${randomUUID()}`);
  try {
    mkdirSync(folder, { recursive: true });
    writeFileSync(probe, '', { flag: 'wx' });
    const real = dirname(realPath(probe) ?? probe);
    return inPackageStore(real) ? real : folder;
  } catch {
    // An unwritable folder is reported by setup itself.
    return folder;
  } finally {
    try {
      rmSync(probe, { force: true, maxRetries: 3, retryDelay: 50 });
    } catch {
      // A scanner may still hold the empty file; that must not stop the app from starting.
    }
  }
}

/**
 * The folder an existing file really is in, for programs outside the package. The file decides,
 * not a new write: Windows may put new files elsewhere than the ones already there.
 */
export function realFolderOf(file: string, store = isStoreApp()): string {
  return dirname((store && realPath(file)) || file);
}

/**
 * Where the runtime really is, so setup, launch and cleanup see the same files as uv and
 * Python. A finished setup whose Python already sits in the plain folder works, so it
 * stays where it is.
 */
export function storeRuntimeRoot(root: string, readyMarker: string, store = isStoreApp()): string {
  if (!store || inPackageStore(root)) return root;
  const project = join(root, 'project');
  const python = realPath(join(project, '.venv', 'Scripts', 'python.exe'));
  if (python && !inPackageStore(dirname(python)) && existsSync(join(project, readyMarker)))
    return root;
  return realStoreFolder(root, store);
}
