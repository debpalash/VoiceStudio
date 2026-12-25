import { afterEach, expect, it, vi } from 'vitest';
import { createRef } from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { DubSourcePanel } from './dub-source-panel';
import { dubSession } from './dub-session';
import { dubInputSelection } from './dub-input-selection';
const app = vi.hoisted(() => ({ language: 'en' }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: app }) }));
vi.mock('@/features/clone/language-picker', () => ({ LanguagePicker: () => null }));
vi.mock('./dub-url-form', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./dub-url-form')>()),
  DubUrlForm: () => null,
}));
afterEach(() => {
  cleanup();
  dubInputSelection.setState(() => ({ profileId: '', submitting: false }));
});
function setup(busy = false, sourceLanguage: string | null = 'es', job = {}) {
  const onFile = vi.fn().mockResolvedValue(false),
    onSubtitles = vi.fn().mockResolvedValue(false);
  const props = {
    session: {
      ...dubSession.state,
      jobId: null,
      recovery: null,
      sourceLanguage: sourceLanguage ?? undefined,
      target: 'English',
      ...job,
    },
    busy,
    cancelling: false,
    inputRef: createRef<HTMLInputElement>(),
    removable: false,
    confirmRemove: false,
    onFile,
    onSubtitles,
    onUrl: vi.fn(),
    onRemove: vi.fn(),
  };
  return { ...render(<DubSourcePanel {...props} />), props, onFile, onSubtitles };
}
const next = () => fireEvent.click(screen.getByRole('button', { name: 'dub.guide_continue' }));
function pick(container: HTMLElement, kind: 'media' | 'srt' | 'translated') {
  const file = new File(
    [kind === 'media' ? 'video' : '1\n00:00:00,000 --> 00:00:01,000\nHello'],
    kind === 'media' ? 'video.mp4' : kind === 'srt' ? 'captions.srt' : 'translated.srt',
    { type: kind === 'media' ? 'video/mp4' : 'application/x-subrip' },
  );
  if (kind !== 'media' && dubInputSelection.state.step === 1 && !dubInputSelection.state.srtChoice)
    fireEvent.click(screen.getByRole('radio', { name: /dub.import_srt/ }));
  const input = kind === 'media'
    ? container.querySelector('input[accept^="audio"]')!
    : screen.getByLabelText(kind === 'srt' ? 'dub.srt_original_file' : 'dub.srt_translated_file');
  fireEvent.change(input, { target: { files: [file] } });
  return file;
}
function toSummary() {
  next();
  next();
  fireEvent.click(screen.getByRole('button', { name: 'dub.flow_summary' }));
}
it('stages video and target SRT, explains skipped work, then imports without requiring a voice', async () => {
  const { container, onFile, onSubtitles } = setup();
  const media = pick(container, 'media');
  const srt = pick(container, 'translated');
  expect(onFile).not.toHaveBeenCalled();
  expect(onSubtitles).not.toHaveBeenCalled();
  toSummary();
  expect(screen.getByText('dub.skip_asr_hint')).toBeTruthy();
  expect(screen.getByText('dub.srt_target_hint')).toBeTruthy();
  // Media keeps its music and ambience unless the user explicitly chooses voice only.
  expect(screen.getByText('dub.flow_background_yes')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'dub.prepare_project' }));
  await waitFor(() =>
    expect(onFile).toHaveBeenCalledWith(media, srt, '', {
      separateBackground: true,
      subtitlesInTarget: true,
      narrationWanted: false,
    }),
  );
  expect(dubInputSelection.state.media).toBe(media);
  expect(dubInputSelection.state.captions).toBe(srt);
});
it('names both languages of the summary in the language of the app', () => {
  app.language = 'de';
  try {
    const { container } = setup();
    pick(container, 'media');
    pick(container, 'translated');
    toSummary();
    expect(screen.getByText('Spanisch')).toBeTruthy();
    expect(screen.getByText('Englisch')).toBeTruthy();
  } finally {
    app.language = 'en';
  }
});

it('requires a spoken language before preparing an original SRT', () => {
  const { container, onFile, onSubtitles } = setup(false, null);
  pick(container, 'media');
  pick(container, 'srt');
  toSummary();
  expect(screen.getByRole('button', { name: 'dub.prepare_project' }).hasAttribute('disabled')).toBe(
    true,
  );
  expect(screen.getByText('dub.flow_choose_source')).toBeTruthy();
  expect(onFile).not.toHaveBeenCalled();
  expect(onSubtitles).not.toHaveBeenCalled();
});
it('accepts the language a transcribed project already detected', () => {
  const { container } = setup(false, null, { jobId: 'job', sourceLang: 'es' });
  dubInputSelection.setState((value) => ({
    ...value,
    captions: new File(['1'], 'captions.srt'),
    srtChoice: true,
    srtLanguageChosen: true,
    step: 5,
  }));
  return waitFor(() => {
    expect(container.textContent).toContain('dub.');
    expect(screen.queryByText('dub.flow_choose_source')).toBeNull();
  });
});
it('does not require a spoken language for target-language SRT without speech recognition', () => {
  const { container } = setup(false, null);
  pick(container, 'media');
  pick(container, 'translated');
  toSummary();
  expect(screen.getByRole('button', { name: 'dub.prepare_project' }).hasAttribute('disabled')).toBe(
    false,
  );
  expect(screen.queryByText('dub.flow_choose_source')).toBeNull();
});
it('skips background separation only after an explicit voice-only choice', async () => {
  const { container, onFile } = setup();
  const media = pick(container, 'media');
  const srt = pick(container, 'srt');
  next();
  expect(
    (screen.getByRole('radio', { name: /dub.flow_background_yes/ }) as HTMLInputElement).checked,
  ).toBe(true);
  fireEvent.click(screen.getByRole('radio', { name: /dub.flow_background_no/ }));
  next();
  fireEvent.click(screen.getByRole('button', { name: 'dub.flow_summary' }));
  fireEvent.click(screen.getByRole('button', { name: 'dub.flow_import' }));
  await waitFor(() =>
    expect(onFile).toHaveBeenCalledWith(media, srt, '', {
      separateBackground: false,
      subtitlesInTarget: false,
      narrationWanted: false,
    }),
  );
});
it('requires an explicit SRT decision before preparation', () => {
  const { container, onFile } = setup();
  pick(container, 'media');
  expect(screen.getByRole('button', { name: 'dub.guide_continue' }).hasAttribute('disabled')).toBe(
    true,
  );
  fireEvent.click(screen.getByRole('radio', { name: /dub.import_srt/ }));
  expect(screen.getByRole('button', { name: 'dub.guide_continue' }).hasAttribute('disabled')).toBe(
    true,
  );
  expect(onFile).not.toHaveBeenCalled();
});
it('without SRT, skips its language question and confirms transcription plus optional background separation', async () => {
  const { container, onFile } = setup();
  const media = pick(container, 'media');
  fireEvent.click(screen.getByRole('radio', { name: /dub.transcribe/ }));
  next();
  fireEvent.click(screen.getByRole('radio', { name: /dub.flow_background_yes/ }));
  next();
  fireEvent.click(screen.getByRole('radio', { name: /dub.narration_prepare/ }));
  fireEvent.click(screen.getByRole('button', { name: 'dub.flow_summary' }));
  fireEvent.click(screen.getByRole('button', { name: 'dub.prepare_project' }));
  await waitFor(() =>
    expect(onFile).toHaveBeenCalledWith(media, undefined, '', {
      separateBackground: true,
      subtitlesInTarget: false,
      narrationWanted: true,
    }),
  );
});
it('imports subtitle-only material without media, separation or an initial voice', async () => {
  const { container, onSubtitles } = setup();
  const srt = pick(container, 'srt');
  next();
  expect(screen.queryByRole('radio', { name: /dub.flow_background_yes/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'dub.flow_summary' }));
  fireEvent.click(screen.getByRole('button', { name: 'dub.flow_import' }));
  await waitFor(() =>
    expect(onSubtitles).toHaveBeenCalledWith(srt, '', {
      subtitlesInTarget: false,
      narrationWanted: false,
    }),
  );
});
it('keeps files and the current question across a panel remount', () => {
  const first = setup();
  const media = pick(first.container, 'media');
  const srt = pick(first.container, 'srt');
  first.unmount();
  setup();
  expect(dubInputSelection.state).toMatchObject({ media, captions: srt, step: 2 });
  expect(screen.getByLabelText('dub.srt_translated_file')).toBeTruthy();
});
it('locks preparation decisions while a job is running', () => {
  const first = setup();
  pick(first.container, 'media');
  first.unmount();
  setup(true);
  expect(screen.getByRole('radio', { name: /dub.import_srt/ }).hasAttribute('disabled')).toBe(true);
});
it('reports skipped, dropped and clamped cues from a lossy subtitle import', () => {
  const { props, rerender } = setup();
  rerender(
    <DubSourcePanel
      {...props}
      session={{
        ...props.session,
        jobId: 'saved',
        filename: 'existing.mp4',
        segments: [],
        subtitleImport: {
          file: 'captions.srt',
          stats: { imported: 4, skipped_malformed: 2, dropped_overlap: 0, clamped_to_duration: 1 },
        },
      }}
    />,
  );
  expect(screen.getByText('dub_workflow.skipped_malformed')).toBeTruthy();
  expect(screen.getByText('dub_workflow.clamped_to_duration')).toBeTruthy();
  expect(screen.queryByText('dub_workflow.dropped_overlap')).toBeNull();
});
it('shows the loaded project summary without next-import switches', () => {
  const { props, rerender } = setup();
  rerender(
    <DubSourcePanel
      {...props}
      session={{
        ...props.session,
        jobId: 'saved',
        filename: 'existing.mp4',
        segments: [],
        separateBackground: false,
        subtitleTargetLang: 'en',
      }}
    />,
  );
  expect(screen.getByText('existing.mp4')).toBeTruthy();
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.queryByText('dub.next_srt_import')).toBeNull();
});

it('submits both subtitle files with media and shows both names before preparation', async () => {
  const { container, onFile } = setup();
  const media = pick(container, 'media');
  const original = pick(container, 'srt');
  const translated = pick(container, 'translated');
  toSummary();
  expect(screen.getByText('translated.srt')).toBeVisible();
  expect(screen.getByText('captions.srt')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'dub.prepare_project' }));
  await waitFor(() => expect(onFile).toHaveBeenCalledWith(media, original, '', expect.objectContaining({
    translatedCaptions: translated, subtitlesInTarget: false,
  })));
});

it('reselects both SRTs for prepared media after a reload', async () => {
  const { container, props, rerender, onSubtitles } = setup();
  rerender(<DubSourcePanel {...props} session={{
    ...props.session, jobId: 'prepared', filename: 'audio.wav', phase: 'editing',
    skipTranscription: true, segments: [],
  }} />);
  const original = pick(container, 'srt');
  const translated = pick(container, 'translated');
  next();
  fireEvent.click(screen.getByRole('button', { name: 'dub.flow_summary' }));
  fireEvent.click(screen.getByRole('button', { name: 'dub.flow_import' }));
  await waitFor(() => expect(onSubtitles).toHaveBeenCalledWith(original, '', expect.objectContaining({
    translatedCaptions: translated,
  })));
});

it('starts with actionable import choices and reveals progression after a file is picked', () => {
  const { container } = setup();
  expect(screen.queryByRole('button', { name: 'dub.guide_continue' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'common.clear' })).toBeNull();
  pick(container, 'media');
  expect(screen.getByRole('button', { name: 'dub.guide_continue' })).toBeTruthy();
});

it('accepts a translation first and preserves it when the original is added or replaced', async () => {
  const { container, onFile } = setup();
  const media = pick(container, 'media');
  const translated = pick(container, 'translated');
  expect(screen.getByLabelText('dub.srt_original_file')).not.toBe(
    screen.getByLabelText('dub.srt_translated_file'),
  );
  pick(container, 'srt');
  const replacement = new File(['replacement original'], 'new-original.srt');
  fireEvent.change(screen.getByLabelText('dub.srt_original_file'), {
    target: { files: [replacement] },
  });
  expect(screen.getByText('translated.srt')).toBeVisible();
  expect(screen.getByText('new-original.srt')).toBeVisible();
  expect(screen.queryByText('captions.srt')).toBeNull();
  toSummary();
  fireEvent.click(screen.getByRole('button', { name: 'dub.prepare_project' }));
  await waitFor(() => expect(onFile).toHaveBeenCalledWith(
    media, replacement, '', expect.objectContaining({
      translatedCaptions: translated, subtitlesInTarget: false,
    }),
  ));
});

it('keeps an unlabelled dropped subtitle pending until the user assigns a role', () => {
  const { container } = setup();
  const file = new File(['a cue'], 'dropped.srt');
  fireEvent.drop(container.querySelector('[data-slot="dub-source-panel"]')!, {
    dataTransfer: { files: [file] },
  });
  expect(screen.getByRole('button', { name: 'dub.guide_continue' })).toBeDisabled();
  fireEvent.click(screen.getByRole('radio', { name: /dub.flow_srt_original/ }));
  expect(screen.getByRole('button', { name: 'dub.guide_continue' })).not.toBeDisabled();
  expect(dubInputSelection.state.captions).toBe(file);
});

it('does not silently replace the other role while staging subtitle-only material', () => {
  const { container } = setup();
  pick(container, 'translated');
  expect(screen.getByLabelText('dub.srt_original_file')).toBeDisabled();
  expect(screen.getByLabelText('dub.srt_translated_file')).not.toBeDisabled();
});

it('can clear a subtitle-only candidate and reselect the correct role without importing', () => {
  const { container, onSubtitles } = setup();
  pick(container, 'translated');
  expect(screen.getByLabelText('dub.srt_original_file')).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'common.clear: translated.srt' }));
  expect(screen.getByLabelText('dub.srt_original_file')).not.toBeDisabled();
  expect(screen.getByLabelText('dub.srt_translated_file')).not.toBeDisabled();
  const original = pick(container, 'srt');
  expect(dubInputSelection.state).toMatchObject({
    captions: original, subtitlesInTarget: false, srtLanguageChosen: true,
  });
  expect(onSubtitles).not.toHaveBeenCalled();
});
it('keeps a dropped SRT as the original when its translation is picked next', () => {
  const { container } = setup();
  pick(container, 'media');
  const dropped = new File(['a cue'], 'dropped.srt');
  fireEvent.drop(container.querySelector('[data-slot="dub-source-panel"]')!, {
    dataTransfer: { files: [dropped] },
  });
  // The drop stages the file before the user confirms its role.
  expect(dubInputSelection.state).toMatchObject({ captions: dropped, srtLanguageChosen: false });
  const translated = pick(container, 'translated');
  expect(dubInputSelection.state.captions).toBe(dropped);
  expect(dubInputSelection.state.translatedCaptions).toBe(translated);
});

it('explains the two SRT roles before either file is selected', () => {
  setup();
  expect(screen.getByLabelText('dub.srt_original_file')).toHaveAccessibleDescription('dub.srt_source_hint');
  expect(screen.getByLabelText('dub.srt_translated_file')).toHaveAccessibleDescription('dub.srt_target_hint');
});
