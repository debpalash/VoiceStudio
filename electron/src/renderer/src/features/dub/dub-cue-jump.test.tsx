import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import '@/i18n';
import { DubCueJump } from './dub-cue-jump';

it('jumps to a numbered cue, keeps focus and follows a later selection', () => {
  const jump = vi.fn();
  const view = render(<DubCueJump count={315} selectedIndex={0} onJump={jump} />);
  const field = screen.getByRole('spinbutton', { name: 'Go to segment' }) as HTMLInputElement;
  field.focus();
  fireEvent.change(field, { target: { value: '267' } });
  fireEvent.submit(field.form!);
  expect(jump).toHaveBeenCalledWith(266);
  view.rerender(<DubCueJump count={315} selectedIndex={299} onJump={jump} />);
  expect(field).toHaveValue(300);
  expect(field).toHaveFocus();
  fireEvent.change(field, { target: { value: '316' } });
  fireEvent.submit(field.form!);
  expect(jump).toHaveBeenCalledTimes(1);
});
