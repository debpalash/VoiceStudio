import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { formatExamples, scriptPreview, StoryImport } from './story-import';
import { clearDetection, detection } from './character-detect';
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

const NOVEL = 'Mara closed the door. “We should go,” she said.\n\n“And miss this?” Tobias laughed.';

async function withAgents(run: () => Promise<void>) {
  const cast = vi.fn(
    async (request: { agent: string; passages: { id: string; kind: string }[] }) => ({
      agent: request.agent,
      speakers: request.passages
        .filter((p) => p.kind === 'quote')
        .map((p, index) => ({ id: p.id, name: index ? 'Tobias' : 'Mara' })),
      characters: [{ name: 'Mara', gender: 'female', age: 'young', about: 'warm' }],
    }),
  );
  vi.stubGlobal('voicestudio', {
    repair: {
      list: async () => [
        { id: 'claude', label: 'Claude Code', available: true, version: '1' },
        { id: 'pi', label: 'Pi', available: false, version: '' },
      ],
      cast,
      stopTranslation: async () => {},
    },
  });
  localStorage.clear();
  try {
    await run();
  } finally {
    clearDetection();
    vi.unstubAllGlobals();
  }
  return cast;
}

it('offers character detection only for quoted dialogue, and asks before sending text to an agent', async () => {
  const cast = await withAgents(async () => {
    const props = show(NOVEL, { onDetected: vi.fn() });
    const start = await screen.findByRole('button', { name: i18n.t('stories.detectStart') });
    fireEvent.click(start);
    // The first time, the text goes nowhere until the user says so.
    expect(detection.state.status).toBe('idle');
    expect(screen.getByText(i18n.t('stories.detectSends', { agent: 'Claude Code' }))).toBeTruthy();
    fireEvent.click(
      screen.getByRole('button', {
        name: i18n.t('stories.detectConfirm', { agent: 'Claude Code' }),
      }),
    );
    expect(detection.state.status).toBe('running');
    // The found cast replaces the text box until it is added or discarded.
    const add = await screen.findByRole('button', {
      name: new RegExp(i18n.t('stories.detectAdd')),
    });
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(document.querySelector('[data-slot="detect-review"]')!.textContent).toContain(
      [i18n.t('stories.detectYoung'), i18n.t('stories.detectFemale'), 'warm'].join(' · '),
    );
    fireEvent.click(add);
    const result = (props.onDetected as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(result.characters).toBe(2);
    expect(result.cast.map((c: { name: string }) => c.name)).toEqual([
      'Narrator',
      'Mara',
      'Tobias',
    ]);
    expect(result.lines.map((l: { character?: string }) => l.character)).toEqual([
      'narrator',
      'mara',
      'narrator',
      'tobias',
      'narrator',
    ]);
    expect(detection.state.status).toBe('idle');
  });
  expect(cast).toHaveBeenCalledTimes(1);
});

it('keeps the offer away from text with no dialogue and from the browser build', async () => {
  await withAgents(async () => {
    show('Only narration here.', { onDetected: vi.fn() });
    await Promise.resolve();
    expect(document.querySelector('[data-slot="detect-offer"]')).toBeNull();
  });
  show(NOVEL, { onDetected: vi.fn() });
  expect(document.querySelector('[data-slot="detect-offer"]')).toBeNull();
});
