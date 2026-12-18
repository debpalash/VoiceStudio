import { fireEvent, render, screen } from '@testing-library/react';
import { it, expect, vi } from 'vitest';
import '@/i18n';
import { ToolsPage } from './tools-page';
vi.mock('@/components/app-shell/workspace-header', () => ({
  WorkspaceHeader: ({ children }: { children: React.ReactNode }) => <header>{children}</header>,
}));
vi.mock('./compare-voices', () => ({
  CompareVoices: () => null,
  compareSession: { useBusy: () => false },
}));
vi.mock('./convert-voice', () => ({
  ConvertVoice: () => null,
  convertSession: { useBusy: () => false },
}));
vi.mock('./sound-effects', () => ({
  SoundEffects: () => <div data-testid="effects" />,
  effectsSession: { useBusy: () => false },
}));
it('opens on six tool cards and returns to the picker', () => {
  render(<ToolsPage />);
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(screen.getAllByRole('button')).toHaveLength(6);
  fireEvent.click(screen.getByRole('button', { name: 'Sound effects' }));
  expect(screen.getByTestId('effects')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Tools' }));
  expect(screen.getByRole('button', { name: 'Directorial AI' })).toBeTruthy();
});
