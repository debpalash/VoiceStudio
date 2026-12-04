import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { FingerprintIcon } from 'lucide-react';
import { expect, it, vi } from 'vitest';
import { SettingRow, VoicePickerButton } from './setting-row';
import { voiceRows } from './voice-pick-list';

vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  apiJson: vi.fn(() => new Promise(() => {})),
}));

const presets = { label: 'Presets', options: [{ id: 'preset:narrator', name: 'Narrator' }] };

it('puts the label and its control on one line, the label naming its field', () => {
  render(
    <SettingRow icon={FingerprintIcon} label="Title" labelId="t">
      <input aria-labelledby="t" />
    </SettingRow>,
  );
  const row = document.querySelector('[data-slot="setting-row"]')!;
  expect(row.className.split(' ')).toContain('flex');
  expect(screen.getByLabelText('Title').tagName).toBe('INPUT');
});

it('lists extra choices such as presets after the user’s voices, filtered by the search', () => {
  const rows = (query: string) =>
    voiceRows({
      query,
      defaultLabel: 'Default',
      profiles: [{ id: 'p1', name: 'Ava' }],
      gallery: [],
      extra: presets,
      headings: { yours: 'Yours', gallery: 'Gallery', loading: '…', empty: 'None' },
    }).map((row) => row.key);
  expect(rows('')).toEqual(['default', 'h:yours', 'p:p1', 'h:extra', 'x:preset:narrator']);
  expect(rows('narr')).toEqual(['h:extra', 'x:preset:narrator']);
});

it('names the chosen voice, preset or default on its button and picks from the list', () => {
  const onSelect = vi.fn();
  const show = (value: string | null) =>
    render(
      <QueryClientProvider client={new QueryClient()}>
        <VoicePickerButton
          label="Voice"
          profiles={[{ id: 'p1', name: 'Ava' }]}
          value={value}
          defaultLabel="Default"
          extra={presets}
          onSelect={onSelect}
        />
      </QueryClientProvider>,
    );
  let view = show('preset:narrator');
  screen.getByRole('button', { name: 'Voice: Narrator' });
  view.unmount();
  view = show(null);
  screen.getByRole('button', { name: 'Voice: Default' });
  view.unmount();
  show('p1');
  const button = screen.getByRole('button', { name: 'Voice: Ava' });
  fireEvent.click(button);
  fireEvent.click(screen.getByRole('option', { name: 'Narrator' }));
  expect(onSelect).toHaveBeenCalledWith('preset:narrator');
});

it('offers no "no voice" choice where generation needs a real voice', () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <VoicePickerButton
        label="Voice"
        profiles={[{ id: 'p1', name: 'Ava' }]}
        value={null}
        required
        onSelect={vi.fn()}
      />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole('button', { name: /^Voice: / }));
  expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(['Ava']);
});

it('gives a regular row a label column that grows past its minimum, not a fixed width', () => {
  render(
    <SettingRow icon={FingerprintIcon} label="Geschwindigkeit">
      <input aria-label="value" />
    </SettingRow>,
  );
  const label = screen.getByText('Geschwindigkeit');
  // The full text stays readable on hover if it ever reaches the cap.
  expect(label).toHaveAttribute('title', 'Geschwindigkeit');
  const column = label.closest('[data-slot="setting-label"]');
  expect(column?.className).toMatch(/min-w-\[5\.5rem\]/);
  expect(column?.className).not.toMatch(/(^|\s)w-\[/);
});
