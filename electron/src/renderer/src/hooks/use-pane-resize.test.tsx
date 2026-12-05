import { cleanup, fireEvent, render } from '@testing-library/react';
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

// A pane its CSS fits to the window: the first arrow key moves from the width
// on screen, not the hook's default, then that width is the user's choice.
it('steps from the rendered width when its CSS sizes the pane', () => {
  let custom = false;
  function Pane() {
    const resize = usePaneResize({
      storageKey: 'test.pane-rendered',
      side: 'left',
      minimum: 100,
      reserve: 100,
      rendered: true,
    });
    custom = resize.custom;
    return (
      <section ref={resize.host as React.RefObject<HTMLElement>} data-testid="pane">
        <div {...resize.separatorProps} data-testid="separator" />
      </section>
    );
  }
  const view = render(
    <div>
      <Pane />
    </div>,
  );
  vi.spyOn(view.getByTestId('pane'), 'getBoundingClientRect').mockReturnValue({
    width: 900,
  } as DOMRect);
  expect(custom).toBe(false);
  fireEvent.keyDown(view.getByTestId('separator'), { key: 'ArrowLeft' });
  expect(localStorage.getItem('test.pane-rendered')).toBe('880');
  expect(custom).toBe(true);
  fireEvent.keyDown(view.getByTestId('separator'), { key: 'Home' });
  expect(localStorage.getItem('test.pane-rendered')).toBeNull();
  expect(custom).toBe(false);
});
