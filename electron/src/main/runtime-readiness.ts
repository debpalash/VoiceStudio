import { stat } from 'node:fs/promises';
import { join } from 'node:path';
import {
  runtimeReady,
  runtimeCompatible,
  runtimeDependenciesReady,
  runtimeInstallInterrupted,
  runtimePython,
} from './runtime-project';
import { withWindowsRocmReadinessDecision } from './runtime-windows-rocm';

/**
 * Share only the native result just proven for this read-only decision.
 *
 * `onFailure` receives why the project is not usable, so a rebuild (or a
 * rebuild that did not help) is logged with its reason instead of a bare
 * "missing".
 */
export function runtimeProjectReady(
  bundle: string,
  project: string,
  onFailure?: (reason: string) => void,
): Promise<boolean> {
  return withWindowsRocmReadinessDecision(async () => {
    if (!(await runtimeReady(bundle, project)) && !(await runtimeCompatible(bundle, project))) {
      onFailure?.(await structuralReason(project));
      return false;
    }
    if (!onFailure) return runtimeDependenciesReady(project);
    return runtimeDependenciesReady(project, (detail) =>
      onFailure(`its packages do not import: ${detail}`),
    );
  });
}

/** Why the install record rejected the project, in the order a repair would see it. */
async function structuralReason(project: string): Promise<string> {
  // Only "not there" is missing; a file the app may not read (EACCES, EPERM,
  // EIO) is a different problem and is named as such.
  const problem = async (path: string, what: string): Promise<string | null> => {
    try {
      return (await stat(path)).isFile() ? null : `${what} is not a file`;
    } catch (error) {
      const code = (error as NodeJS.ErrnoException | null)?.code;
      return !code || code === 'ENOENT' || code === 'ENOTDIR'
        ? `${what} is missing`
        : `${what} could not be read (${code})`;
    }
  };
  const python = await problem(runtimePython(project), 'its Python interpreter');
  if (python) return python;
  const config = await problem(
    join(project, '.venv', 'pyvenv.cfg'),
    'its virtual environment record (pyvenv.cfg)',
  );
  if (config) return config;
  if (await runtimeInstallInterrupted(project).catch(() => false))
    return 'an earlier install did not finish';
  return 'it was installed for a different VoiceStudio version or device build';
}
