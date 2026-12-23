// Both the source launcher (before bun install) and Electron must honor the same choices.
import { readFileSync } from 'node:fs';
import { isAbsolute, resolve } from 'node:path';

export const PYTHON_SELECTION_FILE = 'python-runtime-selection.json';

export function normalizeRemoteUrl(raw) {
  const value = raw.trim();
  if (!value) throw new Error('A backend URL is required');
  const url = new URL(value);
  if (
    (url.protocol !== 'http:' && url.protocol !== 'https:') ||
    url.username ||
    url.password ||
    url.search ||
    url.hash
  ) {
    throw new Error('Invalid backend URL');
  }
  return url.toString().replace(/\/+$/, '');
}

export function loadRemoteBackend(path) {
  try {
    const parsed = JSON.parse(readFileSync(path, 'utf8'));
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
    return normalizeRemoteUrl(String(parsed.url ?? ''));
  } catch {
    return null;
  }
}

export function readPythonSelection(path) {
  try {
    const parsed = JSON.parse(readFileSync(path, 'utf8'));
    if (typeof parsed.pythonPath !== 'string' || !isAbsolute(parsed.pythonPath)) return null;
    return { pythonPath: resolve(parsed.pythonPath) };
  } catch {
    return null;
  }
}
