import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { CastingBoard } from './casting-board';
import type { DubSegment } from './dub-session';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    // One preset keeps its real emoji-led name, so its chip can be checked.
    t: (key: string) => (key === 'clone.preset_excited_child' ? '\u{1F973} Excited child' : key),
    i18n: { language: 'en' },
  }),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn() } }));

afterEach(cleanup);

const segment = (profileId: string): DubSegment =>
  ({
    id: '1',
    start: 0,
    end: 1,
    text: 'Hello',
    speaker_id: 'Speaker 1',
    profile_id: profileId,
  }) as DubSegment;

it('offers the source-extracted Auto voice after a speaker was recast (#3582)', async () => {
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(320);
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(340);
  const onAssign = vi.fn();
  render(
    <CastingBoard
      segments={[segment('preset:narrator')]}
      profiles={[]}
      disabled={false}
      onAssign={onAssign}
    />,
  );
  fireEvent.click(screen.getByRole('combobox', { name: 'dub.casting_assign_to' }));
  expect(await screen.findByRole('option', { name: 'dub.auto · Speaker 1' })).toBeTruthy();
  // Choosing it goes through the same assignment every input path uses.
  const row = document.querySelector('[data-speaker="Speaker 1"]') as HTMLElement;
  fireEvent.drop(row, { dataTransfer: { getData: () => 'auto:speaker_1' } });
  expect(onAssign).toHaveBeenCalledWith('Speaker 1', 'auto:speaker_1');
});

it('shows Auto as the current voice while the extracted voice is assigned', () => {
  render(
    <CastingBoard
      segments={[segment('auto:speaker_1')]}
      profiles={[]}
      disabled={false}
      onAssign={vi.fn()}
    />,
  );
  expect(screen.getAllByText('dub.auto · Speaker 1').length).toBeGreaterThan(0);
});

it('shows Default, not Auto, for a voice that is no longer available', () => {
  render(
    <CastingBoard
      segments={[segment('deleted-profile')]}
      profiles={[]}
      disabled={false}
      onAssign={vi.fn()}
    />,
  );
  expect(screen.getAllByText('dub.default').length).toBeGreaterThan(0);
  expect(screen.queryByText('dub.auto · Speaker 1')).toBeNull();
});

it('shows one icon per voice chip: an emoji-led preset name needs no sparkle', () => {
  render(
    <CastingBoard
      segments={[segment('auto:speaker_1')]}
      profiles={[]}
      disabled={false}
      onAssign={vi.fn()}
    />,
  );
  const chip = (name: string) =>
    screen.getAllByRole('listitem').find((item) => item.textContent?.includes(name))!;
  expect(chip('Excited child').querySelector('.lucide-sparkles')).toBeNull();
  expect(chip('clone.preset_narrator').querySelector('.lucide-sparkles')).not.toBeNull();
});

it('keeps the casting how-to behind the info button beside Voices', () => {
  render(
    <CastingBoard
      segments={[segment('auto:speaker_1')]}
      profiles={[]}
      disabled={false}
      onAssign={vi.fn()}
    />,
  );
  expect(screen.getByRole('button', { name: 'dub.casting_drag_hint' })).toBeTruthy();
  expect(screen.queryByText('dub.casting_drag_hint')).toBeNull();
});
