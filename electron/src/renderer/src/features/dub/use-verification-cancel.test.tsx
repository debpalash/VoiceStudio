import { act, render } from '@testing-library/react';
import { Activity, useRef, useState } from 'react';
import { expect, it } from 'vitest';
import { useVerificationCancel } from './use-verification-cancel';

let start: () => AbortController = () => new AbortController();

function Verify() {
  const qcAbort = useRef<AbortController | null>(null);
  const [running, setRunning] = useState(false);
  useVerificationCancel(qcAbort, setRunning);
  start = () => {
    const controller = new AbortController();
    qcAbort.current = controller;
    setRunning(true);
    return controller;
  };
  return <button disabled={running}>Verify</button>;
}

const Page = ({ visible }: { visible: boolean }) => (
  <Activity mode={visible ? 'visible' : 'hidden'}>
    <Verify />
  </Activity>
);

it('leaves Verify usable after Dubbing hides mid-check', () => {
  const { rerender, getByText } = render(<Page visible />);
  let controller!: AbortController;
  act(() => {
    controller = start();
  });
  expect(getByText('Verify')).toBeDisabled();
  act(() => rerender(<Page visible={false} />));
  expect(controller.signal.aborted).toBe(true);
  act(() => rerender(<Page visible />));
  expect(getByText('Verify')).toBeEnabled();
});
