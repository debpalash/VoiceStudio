// @vitest-environment node
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  setupErrorOutput,
  setupOutputIssue,
  shortSetupError,
  withSystemCertificates,
} from './setup-output';

const failed = (stderr: string) => Object.assign(new Error('exit 2'), { code: 2, stderr });

describe('setupErrorOutput', () => {
  it('keeps only the closing error block, through a wrapping error', () => {
    const error = failed(
      'warning: Access is denied\n\u001b[31m  × Failed to download\u001b[0m\n  ╰─▶ reset\n',
    );
    expect(setupErrorOutput(new Error('retries spent', { cause: error }))).toBe(
      '  × Failed to download\n  ╰─▶ reset',
    );
  });

  it('is empty for a failure that is not a command', () => {
    expect(setupErrorOutput(new Error('Permission denied'))).toBe('');
    expect(setupErrorOutput(failed('Downloading torch'))).toBe('');
  });

  it('hides the home folder and a mirror password', () => {
    const output = setupErrorOutput(
      failed(
        'error: Failed to fetch https://ann:hunter2@mirror.example/simple\n  Caused by: /Users/annsmith/x: Permission denied (os error 13)',
      ),
    );
    expect(output).not.toMatch(/hunter2|annsmith/);
    expect(output).toContain('Permission denied (os error 13)');
  });

  it('keeps the start and the root cause of a long block', () => {
    const short = shortSetupError(`error: first ${'x'.repeat(900)} last cause`);
    expect(short.length).toBeLessThan(700);
    expect(short).toMatch(/^error: first .*last cause$/);
  });
});

describe('setupOutputIssue', () => {
  it.each([
    ['win32', 'error: x (os error 112)', 'space'],
    ['win32', 'error: x (os error 32)', 'files_locked'],
    ['win32', 'error: x (os error 5)', 'access'],
    ['linux', 'error: Read-only file system (os error 30)', 'access'],
    // The same numbers mean something else outside Windows.
    ['linux', 'error: Broken pipe (os error 32)', undefined],
    ['darwin', 'error: Input/output error (os error 5)', undefined],
    // A firewall is not an unwritable folder, and an expired certificate is the clock.
    ['linux', 'error: tcp connect error: Permission denied (os error 13)', undefined],
    ['linux', 'error: invalid peer certificate: Expired', undefined],
    ['darwin', 'error: self-signed certificate in certificate chain', 'certificate'],
  ] as const)('%s: %s', (platform, output, issue) => {
    expect(setupOutputIssue(output, platform)).toBe(issue);
  });
});

describe('withSystemCertificates', () => {
  afterEach(() => vi.unstubAllEnvs());
  const untrusted = () => failed('error: invalid peer certificate: UnknownIssuer');
  const signal = new AbortController().signal;
  const env = { TMP: 'x' };

  it('runs a refused uv command once more and keeps the certificates for later ones', async () => {
    const run = vi.fn().mockRejectedValueOnce(untrusted()).mockResolvedValue('done');
    const log = vi.fn();
    const trusting = withSystemCertificates(run, signal, log);
    await expect(trusting('/tools/uv', ['sync'], 'project', env)).resolves.toBe('done');
    await trusting('C:\\tools\\uv.exe', ['pip'], 'project', env, { timeoutMs: 1 });
    await trusting('python', ['-V'], 'project', env);
    expect(run.mock.calls.map((call) => call[3])).toEqual([
      env,
      { ...env, UV_SYSTEM_CERTS: '1' },
      { ...env, UV_SYSTEM_CERTS: '1' },
      env,
    ]);
    expect(run.mock.calls[2]![4]).toEqual({ timeoutMs: 1 });
    expect(log).toHaveBeenCalledTimes(1);
  });

  it('tries only once when the computer does not trust it either', async () => {
    const run = vi.fn().mockRejectedValue(untrusted());
    await expect(withSystemCertificates(run, signal)('uv', [], 'p', env)).rejects.toThrow('exit 2');
    expect(run).toHaveBeenCalledTimes(2);
  });

  it.each(['Expired', 'NotValidForName'])('leaves %s alone', async (reason) => {
    const run = vi.fn().mockRejectedValue(failed(`error: invalid peer certificate: ${reason}`));
    await expect(withSystemCertificates(run, signal)('uv', [], 'p', env)).rejects.toThrow();
    expect(run).toHaveBeenCalledTimes(1);
  });

  it.each(['UV_SYSTEM_CERTS', 'UV_NATIVE_TLS'])('respects the user setting %s', async (name) => {
    vi.stubEnv(name, '0');
    const run = vi.fn().mockRejectedValue(untrusted());
    await expect(withSystemCertificates(run, signal)('uv', [], 'p', env)).rejects.toThrow();
    expect(run).toHaveBeenCalledTimes(1);
  });

  it('does not run again after Cancel', async () => {
    const controller = new AbortController();
    const run = vi.fn(async () => {
      controller.abort(new Error('cancelled'));
      throw untrusted();
    });
    await expect(withSystemCertificates(run, controller.signal)('uv', [], 'p')).rejects.toThrow(
      'cancelled',
    );
    expect(run).toHaveBeenCalledTimes(1);
  });
});
