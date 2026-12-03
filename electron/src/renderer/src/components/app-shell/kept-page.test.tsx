import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Activity, useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { KeptPage, useKeptPageIdentity } from './kept-page';

afterEach(cleanup);

const shown = { id: 'dub-a' };
const readShown = () => shown.id;

function Counter() {
  useKeptPageIdentity(readShown);
  const [count, setCount] = useState(0);
  return (
    <>
      <button onClick={() => setCount((value) => value + 1)}>count {count}</button>
      <audio data-testid="clip" />
    </>
  );
}

function Harness({ visible }: { visible: boolean }) {
  const [generation, setGeneration] = useState(0);
  return (
    <Activity mode={visible ? 'visible' : 'hidden'}>
      <KeptPage key={generation} onStale={() => setGeneration((value) => value + 1)}>
        <Counter />
      </KeptPage>
    </Activity>
  );
}

it('keeps a hidden page as it was and pauses its media', () => {
  shown.id = 'dub-a';
  const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  const { rerender } = render(<Harness visible />);
  fireEvent.click(screen.getByRole('button', { name: 'count 0' }));
  act(() => rerender(<Harness visible={false} />));
  expect(pause).toHaveBeenCalled();
  act(() => rerender(<Harness visible />));
  expect(screen.getByRole('button', { name: 'count 1' })).toBeInTheDocument();
});

// Opening another dub from Projects must not show the last dub's leftovers.
it('rebuilds a page whose content changed while it was hidden', () => {
  shown.id = 'dub-a';
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  const { rerender } = render(<Harness visible />);
  fireEvent.click(screen.getByRole('button', { name: 'count 0' }));
  act(() => rerender(<Harness visible={false} />));
  shown.id = 'dub-b';
  act(() => rerender(<Harness visible />));
  expect(screen.getByRole('button', { name: 'count 0' })).toBeInTheDocument();
});
