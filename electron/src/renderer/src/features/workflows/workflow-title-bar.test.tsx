import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { WorkflowTitleBar } from './workflow-title-bar';
import '@/i18n';

afterEach(cleanup);

it('keeps the compact actions available and preserves the last workflow', async () => {
  const onDuplicate = vi.fn();
  const onDelete = vi.fn();
  const props = {
    name: 'Draft',
    saved: true,
    running: false,
    blocked: null,
    canDelete: false,
    onRename: vi.fn(),
    onRestoreName: vi.fn(),
    onRun: vi.fn(),
    onSetUp: vi.fn(),
    onDuplicate,
    onDelete,
  };
  const view = render(<WorkflowTitleBar {...props} />);
  const more = screen.getByRole('button', { name: /More actions/ });
  fireEvent.click(more);
  expect(await screen.findByRole('menuitem', { name: 'Delete' })).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(screen.getByRole('menuitem', { name: 'Duplicate' }));
  expect(onDuplicate).toHaveBeenCalledOnce();
  view.rerender(<WorkflowTitleBar {...props} canDelete />);
  fireEvent.click(more);
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }));
  expect(onDelete).toHaveBeenCalledOnce();
});
