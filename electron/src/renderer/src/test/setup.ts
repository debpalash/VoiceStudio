// Register jest-dom on the expect that `vp test` runs. The package's
// `@testing-library/jest-dom/vitest` entry extends the separate `vitest`
// package instead, which breaks `rejects.toThrow` under Vite+ 1.x.
import * as matchers from '@testing-library/jest-dom/matchers';
import { expect } from 'vite-plus/test';

expect.extend(matchers);

// SearchableSelect scrolls the highlighted option. jsdom has no layout scrolling.
if (typeof Element !== 'undefined' && !Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {};
}

// Type-only: keeps jest-dom's matcher types on `vitest`'s Assertion.
import type {} from '@testing-library/jest-dom/vitest';

// Pages defer heavy regions until after their first paint; tests assert the
// finished page, so render it at once.
import { setAfterPaintDeferred } from '@/hooks/use-after-paint';
setAfterPaintDeferred(false);
