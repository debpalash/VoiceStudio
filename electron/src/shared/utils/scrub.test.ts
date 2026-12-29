import { describe, expect, it, vi } from 'vitest';
import homePaths from '../../../../tests/fixtures/home_paths.json';
import { scrubText } from './scrub';

it.each([
  'https://ann:hunter2@mirror.example/simple',
  'HTTP://ann:hunter2@10.0.0.1:8080',
  'git+https://hunter2@host.test/x',
  'https://ann:hunt@er2@host.test/',
  "https://ann:it's-hunter2@host.test/",
  'https://ann:hunter2&token=er2@host.test/',
])('hides the password in %s', (url) => {
  const text = scrubText(`error: ${url} refused`);
  expect(text).not.toMatch(/ann|hunt|er2/);
  expect(text).toMatch(/@(?:mirror\.example|10\.0\.0\.1|host\.test)/);
});

it('leaves addresses without a credential alone', () => {
  for (const text of [
    'https://host.test/@handle',
    'ssh://git@github.com/x',
    'git@github.com:x/y',
    'see https://host.test, or mail bob@site.test',
  ])
    expect(scrubText(text)).toBe(text);
});

describe('a Windows home folder with doubled backslashes, as Python and JSON print it', () => {
  it.each([
    ["denied: 'C:\\\\Users\\\\jane\\\\data\\\\x'", "denied: '~\\\\data\\\\x'"],
    ["denied: 'c:\\\\users\\\\Jane Doe\\\\data'", "denied: '~\\\\data'"],
    ['{"path":"C:\\\\Users\\\\jane"}', '{"path":"~"}'],
  ])('hides the name in %s', (line, expected) => {
    expect(scrubText(line)).toBe(expected);
  });

  it('hides a real home folder outside Users', () => {
    vi.stubEnv('USERPROFILE', 'D:\\Profiles\\jane');
    try {
      expect(scrubText("denied: 'D:\\\\Profiles\\\\jane\\\\data'")).toBe("denied: '~\\\\data'");
      expect(scrubText('D:\\Profiles\\jane\\data')).toBe('~\\data');
      expect(scrubText('D:\\Profiles\\janet\\data')).toBe('D:\\Profiles\\janet\\data');
    } finally {
      vi.unstubAllEnvs();
    }
  });
});

it.each(homePaths)('hides the home folder name like the engine does: $text', (line) => {
  expect(scrubText(line.text)).toBe(line.scrubbed);
});

it("hides this computer's home folder whole, whatever follows it", () => {
  vi.stubEnv('HOME', '/home/Jane Doe');
  try {
    expect(scrubText('/home/Jane Doe: Permission denied')).toBe('~: Permission denied');
    expect(scrubText('moved to /home/Jane Doe.')).toBe('moved to ~.');
    expect(scrubText('(/home/Jane Doe)')).toBe('(~)');
    // Another account whose name starts with this one's.
    vi.stubEnv('HOME', '/home/jane');
    expect(scrubText('/home/jane+doe/x, /home/jane@corp/x')).toBe('~/x, ~/x');
    vi.stubEnv('HOME', '/srv/jané');
    expect(scrubText('/srv/jané/x, /srv/janéa/x, /srv/jané.old/x')).toBe(
      '~/x, /srv/janéa/x, /srv/jané.old/x',
    );
  } finally {
    vi.unstubAllEnvs();
  }
});
