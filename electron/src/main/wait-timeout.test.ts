import { expect, it, vi } from 'vitest';

it('vi.waitFor outlasts a one-second stall, and still honours an explicit limit', async () => {
  const start = Date.now();
  await vi.waitFor(() => expect(Date.now() - start).toBeGreaterThan(1300));
  const limited = Date.now();
  await expect(vi.waitFor(() => expect(1).toBe(2), { timeout: 100 })).rejects.toThrow();
  await expect(vi.waitFor(() => expect(1).toBe(2), 100)).rejects.toThrow();
  expect(Date.now() - limited).toBeLessThan(3000);
});
