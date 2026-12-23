export const PYTHON_SELECTION_FILE: string;
export function normalizeRemoteUrl(raw: string): string;
export function loadRemoteBackend(path: string): string | null;
export function readPythonSelection(path: string): { pythonPath: string } | null;
