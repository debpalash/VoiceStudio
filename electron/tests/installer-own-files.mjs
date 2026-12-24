import { readFileSync } from 'node:fs';

const script = new URL('../packaging/keep-user-files.nsh', import.meta.url);

/** Top-level entries of a packaged Windows app that the installer would take for the user's. */
export function filesUnknownToInstaller(entries, productName) {
  const known = new Set(
    [...readFileSync(script, 'utf8').matchAll(/insertmacro keepOwn "([^"]+)"/g)].map((match) =>
      match[1].replaceAll('${PRODUCT_FILENAME}', productName).toLowerCase(),
    ),
  );
  if (!known.size) throw new Error('No keepOwn entries found in keep-user-files.nsh');
  return entries.filter((entry) => !known.has(entry.toLowerCase()));
}
