/**
 * A failed setup command rejects with only its exit code; why it failed is in
 * what uv printed. Without that the screen could not say what to do.
 */

import { scrubText } from '../shared/utils/scrub';
import type { RuntimeRunner } from './runtime-project';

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

/**
 * A uv command that does not know the certificate's issuer runs once more
 * trusting what this computer trusts (a company proxy or antivirus adds its own
 * there), and every later one of this setup run does too. Never over the user's
 * own choice; hashes are checked as before.
 */
export function withSystemCertificates(
  run: RuntimeRunner,
  signal: AbortSignal,
  log: (line: string) => void = () => {},
): RuntimeRunner {
  let system = false;
  return async (...call) => {
    const [command, args, cwd, env, options] = call;
    if (!/(?:^|[\\/])uv(?:\.exe)?$/i.test(command)) return run(...call);
    // uv rejects an empty value, so the variable is only ever set to 1.
    const trusting = () =>
      run(command, args, cwd, { ...env, UV_SYSTEM_CERTS: '1' }, ...(options ? [options] : []));
    if (system) return trusting();
    try {
      return await run(...call);
    } catch (error) {
      signal.throwIfAborted();
      const chosen = ['UV_SYSTEM_CERTS', 'UV_NATIVE_TLS'].some(
        (name) => name in process.env || name in (env ?? {}),
      );
      const { stderr, message } = error as { stderr?: unknown; message?: unknown };
      if (chosen || !UNTRUSTED_CERTIFICATE.test(`${String(stderr)}\n${String(message)}`))
        throw error;
      system = true;
      log("The download's certificate is not known to uv; using this computer's own certificates.");
      return trusting();
    }
  };
}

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
