import { expect, it } from 'vitest';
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
