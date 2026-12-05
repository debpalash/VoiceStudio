import { afterEach, expect, it } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { DubInfoTip, DubTip } from './dub-info-tip';

afterEach(cleanup);

it('opens an info tip on click, which is how touch reaches it', async () => {
  render(<DubInfoTip text="How it works" />);
  const button = screen.getByRole('button', { name: 'How it works' });
  expect(screen.queryByText('How it works')).toBeNull();
  await act(async () => fireEvent.click(button));
  expect(await screen.findByText('How it works')).toBeTruthy();
});

it('opens a control tooltip on a touch tap', async () => {
  render(
    <DubTip text="What this mode does">
      <button type="button">Mode</button>
    </DubTip>,
  );
  await act(async () =>
    fireEvent.pointerUp(screen.getByRole('button', { name: 'Mode' }), { pointerType: 'touch' }),
  );
  expect(await screen.findByText('What this mode does')).toBeTruthy();
});

it('stays open after a touch tap and the click that follows it', async () => {
  render(<DubInfoTip text="Still open" />);
  const button = screen.getByRole('button', { name: 'Still open' });
  await act(async () => {
    fireEvent.pointerUp(button, { pointerType: 'touch' });
    fireEvent.click(button);
  });
  expect(await screen.findByText('Still open')).toBeTruthy();
});
