import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Activity, useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { KeptPage, useKeptPageIdentity, useOwnedObjectUrl } from './kept-page';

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

function UrlOwner({ url }: { url: string }) {
  useOwnedObjectUrl(url);
  return null;
}

function UrlHarness({
  visible,
  url,
  holdings,
}: {
  visible: boolean;
  url: string;
  holdings: Set<() => void>;
}) {
  return (
    <Activity mode={visible ? 'visible' : 'hidden'}>
      <KeptPage holdings={holdings} onStale={() => {}}>
        <UrlOwner url={url} />
      </KeptPage>
    </Activity>
  );
}

// A kept page's state survives hiding, so the URL it points at must too.
it('revokes an owned URL when replaced or discarded, never just for hiding', () => {
  const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  const holdings = new Set<() => void>();
  const { rerender } = render(<UrlHarness visible url="blob:a" holdings={holdings} />);
  act(() => rerender(<UrlHarness visible={false} url="blob:a" holdings={holdings} />));
  act(() => rerender(<UrlHarness visible url="blob:a" holdings={holdings} />));
  expect(revoke).not.toHaveBeenCalled();
  act(() => rerender(<UrlHarness visible url="blob:b" holdings={holdings} />));
  expect(revoke).toHaveBeenCalledWith('blob:a');
  holdings.forEach((release) => release());
  expect(revoke).toHaveBeenLastCalledWith('blob:b');
  revoke.mockRestore();
});

it('revokes an owned URL on unmount outside a kept page', () => {
  const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  const { unmount } = render(<UrlOwner url="blob:c" />);
  unmount();
  expect(revoke).toHaveBeenCalledWith('blob:c');
  revoke.mockRestore();
});
