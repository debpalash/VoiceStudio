import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { formatExamples, scriptPreview, StoryImport } from './story-import';
import type { Draft } from './longform-session';

const SCRIPT = 'MARA: Hello.\nBEN: Hi there.\nMARA: Bye.';

function show(importText: string, extra: Partial<Parameters<typeof StoryImport>[0]> = {}) {
  const props = {
    draft: { importText, cast: [] } as unknown as Draft,
    profiles: [],
    disabled: false,
    open: true,
    onOpenChange: vi.fn(),
    preset: 'paragraphs' as const,
    onPreset: vi.fn(),
    charLimit: 500,
    onCharLimit: vi.fn(),
    onScript: vi.fn(),
    onCast: vi.fn(),
    onSplit: vi.fn(),
    onImportFile: vi.fn(),
    ...extra,
  };
  render(<StoryImport {...props} />);
  return props;
}

it('previews the speakers and how many lines each action adds', () => {
  const preview = scriptPreview(SCRIPT, [], [], 'sentences', 500)!;
  expect(preview.speakers.map((s) => s.name.toUpperCase())).toEqual(['MARA', 'BEN']);
  expect(preview.cast.tracks).toHaveLength(3);
  expect(preview.narrated).toBe(false);
  expect(scriptPreview('Once upon a time.', [], [], 'paragraphs', 500)!.narrated).toBe(true);
  expect(scriptPreview('  ', [], [], 'paragraphs', 500)).toBeNull();

  show(SCRIPT);
  const found = document.querySelector('[data-slot="import-preview"]')!;
  expect(found.textContent).toContain(i18n.t('stories.importSpeakers', { count: 2 }));
  const cast = screen.getByRole('button', { name: new RegExp(i18n.t('stories.autocast')) });
  expect(cast.textContent).toContain('3');
});

it('says what it does in its heading and teaches the formats while empty', () => {
  show('');
  expect(screen.getByText(i18n.t('stories.importTitle'))).toBeTruthy();
  expect(screen.getByText('MARA: Hello.')).toBeTruthy();
  for (const name of [i18n.t('stories.autocast'), i18n.t('stories.splitIntoTracks')])
    expect(
      (screen.getByRole('button', { name: new RegExp(name) }) as HTMLButtonElement).disabled,
    ).toBe(true);
});

it('casts on Ctrl+Enter and splits on demand', () => {
  const props = show(SCRIPT);
  const box = screen.getByRole('textbox', { name: i18n.t('stories.importTitle') });
  fireEvent.keyDown(box, { key: 'Enter', ctrlKey: true });
  expect(props.onCast).toHaveBeenCalledTimes(1);
  fireEvent.keyDown(box, { key: 'Enter' });
  expect(props.onCast).toHaveBeenCalledTimes(1);
  fireEvent.click(
    screen.getByRole('button', { name: new RegExp(i18n.t('stories.splitIntoTracks')) }),
  );
  expect(props.onSplit).toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: i18n.t('common.clear') }));
  expect(props.onScript).toHaveBeenCalledWith('');
});

it('loads a dropped text file and ignores other files', () => {
  const props = show('');
  const box = screen.getByRole('textbox', { name: i18n.t('stories.importTitle') });
  const drop = (name: string) =>
    fireEvent.drop(box, { dataTransfer: { files: [new File(['x'], name)], types: ['Files'] } });
  drop('photo.png');
  expect(props.onImportFile).not.toHaveBeenCalled();
  drop('chapter.txt');
  expect(props.onImportFile).toHaveBeenCalledWith(expect.objectContaining({ name: 'chapter.txt' }));
});

it('shows the format examples in the reader’s language, prose attribution only in English', () => {
  expect(formatExamples('Hello.', 'en-US')).toEqual([
    '[Mara] Hello.',
    'MARA: Hello.',
    '“Hello,” Mara said.',
  ]);
  expect(formatExamples('Hallo.', 'de')).toEqual(['[Mara] Hallo.', 'MARA: Hallo.']);
});
