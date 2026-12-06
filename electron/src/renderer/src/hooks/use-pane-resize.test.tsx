import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { usePaneResize } from './use-pane-resize';
import { useDockResize } from './use-dock-resize';

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    },
  );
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

// Dubbing moves its preview between the dock and the grid: the pane remounts
// in a new parent, which the width must follow instead of the parent it left.
it('measures a pane again when it remounts in another parent', () => {
  vi.restoreAllMocks();
  const widths = new Map<string, number>([
    ['small', 400],
    ['large', 1400],
  ]);
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(function (
    this: HTMLElement,
  ) {
    return widths.get(this.dataset.width ?? '') ?? 0;
  });
  let limit = 0;
  function Pane({ where }: { where: string }) {
    const resize = usePaneResize({
      storageKey: 'test.pane-moves',
      side: 'left',
      minimum: 100,
      reserve: 100,
    });
    limit = Number(resize.separatorProps['aria-valuemax']);
    const pane = <section ref={resize.host as React.RefObject<HTMLElement>} />;
    return where === 'small' ? (
      <div data-width="small">{pane}</div>
    ) : (
      <main data-width="large">{pane}</main>
    );
  }
  const view = render(<Pane where="small" />);
  expect(limit).toBe(300);
  view.rerender(<Pane where="large" />);
  expect(limit).toBe(1300);
});

it('announces the width on screen when CSS fits the pane, without making it custom', () => {
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(2000);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
    width: 1392,
  } as DOMRect);
  let now = 0;
  function Pane() {
    const resize = usePaneResize({ storageKey: 'test.pane-fitted', side: 'left', rendered: true });
    now = Number(resize.separatorProps['aria-valuenow']);
    return (
      <div>
        <section ref={resize.host as React.RefObject<HTMLElement>} />
      </div>
    );
  }
  render(<Pane />);
  expect(now).toBe(1392);
  expect(localStorage.getItem('test.pane-fitted')).toBeNull();
});
