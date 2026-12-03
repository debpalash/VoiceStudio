import { cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { usePaneResize } from './use-pane-resize';
import { useDockResize } from './use-dock-resize';

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1400);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(900);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function counted(useResize: () => { host: React.RefObject<HTMLElement | null> }) {
  const renders = { count: 0 };
  function Pane() {
    renders.count += 1;
    const { host } = useResize();
    return <aside ref={host as React.RefObject<HTMLElement>} />;
  }
  const mount = () => {
    renders.count = 0;
    const view = render(
      <div>
        <Pane />
      </div>,
    );
    view.unmount();
    return renders.count;
  };
  return mount;
}

// Navigating remounts the page; a placeholder size made React render the whole
// page twice before its first paint on every visit.
it('remounts a pane with its measured width in one render', () => {
  const mount = counted(() => usePaneResize({ storageKey: 'test.pane-remount', side: 'left' }));
  mount();
  expect(mount()).toBe(1);
});

it('remounts a dock with its measured height in one render', () => {
  const mount = counted(() => useDockResize({ storageKey: 'test.dock-remount' }));
  mount();
  expect(mount()).toBe(1);
});
