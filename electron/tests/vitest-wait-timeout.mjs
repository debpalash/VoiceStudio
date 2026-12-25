import { vi } from 'vitest';

// vi.waitFor gives up after one second, which a busy CI runner can exceed on a single
// file write. Match the CI test timeout's intent: a real hang still fails, a slow machine
// no longer does. Laptops keep the wait below their 5 s test timeout.
const original = vi.waitFor;
const timeout = process.env.CI ? 10_000 : 4_000;
vi.waitFor = (callback, options) =>
  original(callback, typeof options === 'number' ? options : { timeout, ...options });
