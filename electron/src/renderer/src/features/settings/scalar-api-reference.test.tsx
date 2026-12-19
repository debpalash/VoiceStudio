import { act, cleanup, fireEvent, render } from '@testing-library/react';
import { useEffect } from 'react';
import { afterEach, expect, it, vi } from 'vitest';

const built = vi.hoisted(() => ({ count: 0, theme: 'dark' }));
vi.mock('@scalar/api-reference-react', () => ({
  ApiReferenceReact: () => {
    useEffect(() => {
      built.count += 1;
    }, []);
    return <p>reference</p>;
  },
}));
vi.mock('@scalar/api-reference-react/style.css', () => ({}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/hooks/use-theme', () => ({ useTheme: () => ({ theme: built.theme }) }));

import ScalarApiReference, { RELEASE_AFTER_MS, releaseHeldReference } from './scalar-api-reference';

afterEach(() => {
  cleanup();
  act(() => releaseHeldReference());
  built.count = 0;
  built.theme = 'dark';
});

// Building the reference froze the window for ~0.5 s on every visit.
it('builds the reference once and shows it again on the next visit', async () => {
  const spec = { openapi: '3.1.0' };
  const first = render(<ScalarApiReference spec={spec} />);
  await act(async () => {});
  expect(first.container.textContent).toContain('reference');
  first.unmount();
  const second = render(<ScalarApiReference spec={spec} />);
  await act(async () => {});
  expect(second.container.textContent).toContain('reference');
  expect(built.count).toBe(1);
});

it('builds again for a different spec', async () => {
  render(<ScalarApiReference spec={{ openapi: '3.1.0' }} />).unmount();
  await act(async () => {});
  render(<ScalarApiReference spec={{ openapi: '3.1.1' }} />);
  await act(async () => {});
  expect(built.count).toBe(2);
});

it('lets the reference go a while after the page closes', async () => {
  vi.useFakeTimers();
  try {
    const spec = { openapi: '3.1.0' };
    render(<ScalarApiReference spec={spec} />).unmount();
    await act(async () => {});
    act(() => vi.advanceTimersByTime(RELEASE_AFTER_MS));
    render(<ScalarApiReference spec={spec} />);
    await act(async () => {});
    expect(built.count).toBe(2);
  } finally {
    vi.useRealTimers();
  }
});

// Detaching the reference to apply a theme dropped focus from a field inside it.
it('keeps the reference attached when the theme changes', async () => {
  const spec = { openapi: '3.1.0' };
  const view = render(<ScalarApiReference spec={spec} />);
  await act(async () => {});
  const remove = vi.spyOn(Element.prototype, 'remove');
  built.theme = 'light';
  view.rerender(<ScalarApiReference spec={spec} />);
  await act(async () => {});
  expect(remove).not.toHaveBeenCalled();
  expect(view.container.textContent).toContain('reference');
  remove.mockRestore();
});

it('closes the narrow reference menu on Escape and restores toggle focus', async () => {
  const { container } = render(<ScalarApiReference spec={{ openapi: '3.1.0' }} />);
  const menu = document.createElement('div');
  menu.className = 't-doc__header';
  menu.innerHTML = '<header><button>toggle</button></header><a href="#">endpoint</a>';
  container.querySelector('[data-slot=scalar-reference]')!.appendChild(menu);
  const toggle = menu.querySelector('button')!;
  const close = vi.fn();
  toggle.onclick = close;
  fireEvent.keyDown(menu.querySelector('a')!, { key: 'Escape' });
  expect(close).toHaveBeenCalledOnce();
  expect(toggle).toHaveFocus();
  menu.setAttribute('data-scalar-scroll-header', '');
  fireEvent.keyDown(toggle, { key: 'Escape' });
  expect(close).toHaveBeenCalledOnce();
});
