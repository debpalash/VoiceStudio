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

/**
 * Where the runtime really is for a Microsoft Store app. Windows redirects the app's own
 * AppData writes into its package folder, but uv and Python run outside the package and are
 * not redirected: they look in the plain AppData folder and find nothing there (#5108).
 * Using the real folder everywhere lets both sides see the same files. A finished setup
 * whose Python already sits in the plain folder works, so it stays where it is.
 */
export function storeRuntimeRoot(
  root: string,
  readyMarker: string,
  store = process.platform === 'win32' && process.windowsStore === true,
): string {
  if (!store || inPackageStore(root)) return root;
  const project = join(root, 'project');
  const python = realPath(join(project, '.venv', 'Scripts', 'python.exe'));
  if (python && !inPackageStore(dirname(python)) && existsSync(join(project, readyMarker)))
    return root;
  const probe = join(root, `.write-probe-${randomUUID()}`);
  try {
    mkdirSync(root, { recursive: true });
    writeFileSync(probe, '', { flag: 'wx' });
    const real = dirname(realPath(probe) ?? probe);
    return inPackageStore(real) ? real : root;
  } catch {
    // An unwritable folder is reported by setup itself.
    return root;
  } finally {
    try {
      rmSync(probe, { force: true, maxRetries: 3, retryDelay: 50 });
    } catch {
      // A scanner may still hold the empty file; that must not stop the app from starting.
    }
  }
}
