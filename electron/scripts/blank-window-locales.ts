import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

// The recovery page runs when the renderer cannot load. Include just its
// two messages at build time so main never needs the full UI bundles.
export function blankWindowLocales(electronRoot: string) {
  const directory = join(electronRoot, 'src/renderer/src/i18n/locales');
  const messages: Record<string, { title: string; retry: string }> = {};
  for (const file of readdirSync(directory)) {
    if (!file.endsWith('.json')) continue;
    const catalog = JSON.parse(readFileSync(join(directory, file), 'utf8'));
    messages[file.slice(0, -5)] = { title: catalog.common.error, retry: catalog.errors.tryAgain };
  }
  return JSON.stringify(messages);
}
