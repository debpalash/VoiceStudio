import { expect, it } from 'vitest';
import { RUNTIME_IMPORT_PROBE, readableProbeLine } from './runtime-import-probe';

it('says in words which dependency the probe is loading', () => {
  expect(readableProbeLine('VOICESTUDIO_IMPORT=faster_whisper')).toBe('Checking faster_whisper');
  expect(readableProbeLine('VOICESTUDIO_BACKEND_IMPORT=main')).toBe('Checking main');
  for (const [, marker] of RUNTIME_IMPORT_PROBE.matchAll(/print\('([^']+)'/g))
    expect(readableProbeLine(marker)).toMatch(/^Checking /);
});

it('leaves every other line as it is', () => {
  for (const line of ['Downloading torch (80MB)', 'x VOICESTUDIO_IMPORT=torch', ''])
    expect(readableProbeLine(line)).toBe(line);
});
