import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { MAC_TRAFFIC_LIGHTS_INLINE_END } from '@shared/utils/windowChrome';
import { useTrafficLightInset } from './use-traffic-light-inset';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function Row() {
  const [ref, inset] = useTrafficLightInset(true);
  return <div ref={ref}>{inset}</div>;
}

const insetAt = (left: number, top: number) => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    },
  );
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
    left,
    top,
  } as DOMRect);
  render(<Row />);
  return Number(screen.getByText(/^\d+$/).textContent);
};

it('insets a row beside the traffic lights', () => {
  expect(insetAt(64, 0)).toBe(MAC_TRAFFIC_LIGHTS_INLINE_END - 64);
});

it('leaves a row below the traffic lights alone, so a side pane keeps tabs in its header', () => {
  expect(insetAt(64, 52)).toBe(0);
});
