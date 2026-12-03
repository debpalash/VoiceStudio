import { afterEach, expect, it, vi } from 'vitest';
import { PAGES, preloadPagesWhenIdle, routeTree } from './index';

afterEach(() => vi.unstubAllGlobals());

type Node = { options?: { component?: unknown }; children?: Record<string, Node> | Node[] };
function components(node: Node): unknown[] {
  const children = node.children ? Object.values(node.children) : [];
  return [node.options?.component, ...children.flatMap(components)];
}

// A page missing from PAGES makes its first visit wait on its chunk again.
it('preloads every lazily loaded page in the route tree', () => {
  const lazy = new Set(
    components(routeTree as unknown as Node).filter(
      (component) => typeof (component as { preload?: unknown } | undefined)?.preload === 'function',
    ),
  );
  expect(lazy.size).toBeGreaterThan(10);
  for (const component of lazy) expect(PAGES).toContain(component);
});

it('loads one page per idle period and keeps going past a failed chunk', async () => {
  const idle: (() => void)[] = [];
  vi.stubGlobal('requestIdleCallback', (run: () => void) => idle.push(run));
  const order: string[] = [];
  const page = (name: string, fail = false) => ({
    preload: () => {
      order.push(name);
      return fail ? Promise.reject(new Error('offline')) : Promise.resolve();
    },
  });
  preloadPagesWhenIdle([page('a'), page('b', true), page('c')]);
  expect(order).toEqual([]);
  while (idle.length) {
    idle.shift()!();
    await new Promise((resolve) => setTimeout(resolve));
  }
  expect(order).toEqual(['a', 'b', 'c']);
});
