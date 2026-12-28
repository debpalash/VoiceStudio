// @vitest-environment node
import { describe, expect, it } from 'vitest';
import { setupErrorOutput, setupOutputIssue, shortSetupError } from './setup-output';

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
