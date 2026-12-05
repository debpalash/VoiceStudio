import { expect, it } from 'vitest';
import { splitEngineName } from './dub-translation-panel';

// A narrow inspector wrapped "NLLB-200 (Local, Heavy)" onto three lines.
it('splits an engine name from its parenthesised details', () => {
  expect(splitEngineName('NLLB-200 (Local, Heavy)')).toEqual(['NLLB-200', 'Local, Heavy']);
  expect(splitEngineName('Argos')).toEqual(['Argos', undefined]);
  expect(splitEngineName('(Local)')).toEqual(['(Local)', undefined]);
});
