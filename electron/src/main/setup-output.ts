/**
 * A failed setup command rejects with only its exit code; why it failed is in
 * what uv printed. Without that the screen could not say what to do.
 */

import { scrubText } from '../shared/utils/scrub';

const ANSI = new RegExp(`${String.fromCharCode(27)}\\[[0-9;]*m`, 'g');

/** uv's closing error block, or '' when the failure is not a command's. */
export function setupErrorOutput(error: unknown): string {
  for (let at = error, depth = 0; at && depth < 5; depth++) {
    const { stderr, cause } = at as { stderr?: unknown; cause?: unknown };
    if (typeof stderr === 'string') {
      const lines = stderr.replace(ANSI, '').trimEnd().split(/\r?\n/);
      let start = lines.length - 1;
      while (start >= 0 && !/^\s*(?:error:|×)/.test(lines[start]!)) start--;
      // Shown on screen and quoted in reports: no home folder, password or token.
      return start < 0 ? '' : scrubText(lines.slice(start).join('\n'));
    }
    at = cause;
  }
  return '';
}

/** Short enough for the screen; the root cause is at the end of uv's chain. */
export function shortSetupError(output: string): string {
  return output.length > 700 ? `${output.slice(0, 200)} … ${output.slice(-480)}` : output;
}

export type SetupOutputIssue = 'certificate' | 'space' | 'files_locked' | 'access';

/** An untrusted issuer, which a proxy or antivirus causes; not an expired one (clock). */
const UNTRUSTED_CERTIFICATE =
  /unknown ?issuer|unable to get local issuer|self[- ]signed certificate/i;

/** Windows words its errors in the system language, so the numbers are matched too. */
export function setupOutputIssue(
  output: string,
  platform: NodeJS.Platform = process.platform,
): SetupOutputIssue | undefined {
  const windows = platform === 'win32';
  const os = (codes: string) => new RegExp(`\\(os error (?:${codes})\\)`).test(output);
  if (UNTRUSTED_CERTIFICATE.test(output)) return 'certificate';
  if (
    /no space left on device|not enough space on the disk/i.test(output) ||
    os(windows ? '112|39' : '28')
  )
    return 'space';
  // A firewall refusing a connection is worded like a refused file.
  if (/tcp connect error|error sending request/i.test(output)) return undefined;
  if (/being used by another process/i.test(output) || (windows && os('32|33')))
    return 'files_locked';
  if (
    /permission denied|access is denied|read-only file system/i.test(output) ||
    os(windows ? '5' : '13|30')
  )
    return 'access';
  return undefined;
}
