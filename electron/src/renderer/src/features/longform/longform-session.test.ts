import { beforeEach, expect, it, vi } from 'vitest';
const fetchMock = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/client', async (original) => ({
  ...(await original<object>()),
  apiFetch: fetchMock,
}));
import {
  editLongform,
  longformSession,
  renderLongform,
  renderBody,
  chapterPreviewBody,
  clearLongformDraftForReset,
  stopLongform,
} from './longform-session';
const eventResponse = (events: object[]) =>
  new Response(events.map((e) => 'data: ' + JSON.stringify(e) + '\n\n').join(''));
beforeEach(async () => {
  editLongform('audiobook', { script: 'Hello', voice: 'voice', output: '' });
  fetchMock.mockResolvedValue(eventResponse([{ type: 'done', output: 'old.m4b' }]));
  await renderLongform('audiobook');
  fetchMock.mockReset();
});
it('preserves the last output when the stream ends without completion', async () => {
  fetchMock.mockResolvedValue(eventResponse([{ type: 'started', chapters: 2 }]));
  await renderLongform('audiobook');
  expect(longformSession.state.error).toContain('before completion');
  expect(longformSession.state.drafts.audiobook.output).toBe('old.m4b');
  expect(longformSession.state.active).toBeNull();
});
it('resumes a manifest without submitting edited script and accepts only terminal output', async () => {
  fetchMock.mockResolvedValue(
    eventResponse([
      { type: 'started', chapters: 1 },
      { type: 'chapter', index: 0 },
      { type: 'done', output: 'new.m4b', failed_chapters: [0] },
    ]),
  );
  await renderLongform('audiobook', 'manifest');
  expect(fetchMock.mock.calls[0][0]).toBe('/audiobook/resume/manifest');
  expect(fetchMock.mock.calls[0][1].body).toBeUndefined();
  expect(longformSession.state.drafts.audiobook.output).toBe('new.m4b');
  expect(longformSession.state.failed).toBe(1);
});
it('stores exact timing on delivered chapters and leaves errors untimed', async () => {
  fetchMock.mockResolvedValue(
    eventResponse([
      { type: 'started', chapters: 3 },
      { type: 'chapter', index: 0, title: 'Ember', duration_s: 2.71, duration_ms: 2718 },
      { type: 'chapter_error', index: 1, title: 'Ash', error: 'synthesis stopped' },
      { type: 'chapter', index: 2, title: 'Flame', duration_s: 0.75, cached: true },
      { type: 'done', output: 'edition.m4b', failed_chapters: [1] },
    ]),
  );
  await renderLongform('audiobook');
  expect(longformSession.state.drafts.audiobook.outputChapters).toEqual([
    { title: 'Ember', status: 'done', duration_s: 2.71, duration_ms: 2718 },
    { title: 'Ash', status: 'failed', error: 'synthesis stopped' },
    { title: 'Flame', status: 'cached', duration_s: 0.75 },
  ]);
});

it('maps progress telemetry and timestamps the most recent activity', async () => {
  fetchMock.mockResolvedValue(
    eventResponse([
      { type: 'started', chapters: 1 },
      { type: 'progress', fraction: 0.625, eta_s: 19, rtf: 0.82, chunk_s: 3.125 },
      { type: 'done', output: 'edition.m4b', failed_chapters: [] },
    ]),
  );
  await renderLongform('audiobook');
  expect(longformSession.state.progress).toMatchObject({
    fraction: 0.625,
    etaS: 19,
    rtf: 0.82,
    chunkS: 3.125,
  });
  expect(longformSession.state.startedAt).toEqual(expect.any(Number));
  expect(longformSession.state.lastActivityAt).toBe(longformSession.state.progress?.receivedAt);
});
it('stop aborts the network request and blocks duplicate renders', async () => {
  fetchMock.mockImplementation(
    (_url, options) =>
      new Promise((_resolve, reject) =>
        options.signal.addEventListener('abort', () =>
          reject(new DOMException('Stopped', 'AbortError')),
        ),
      ),
  );
  const running = renderLongform('audiobook');
  await renderLongform('stories');
  expect(fetchMock).toHaveBeenCalledTimes(1);
  stopLongform();
  await running;
  expect(fetchMock.mock.calls[0][1].signal.aborted).toBe(true);
  expect(longformSession.state.error).toBeNull();
});
it('compiles Stories through the shared chapter and pause parser', () => {
  const draft = {
    ...longformSession.state.drafts.stories,
    voice: 'narrator',
    lines: [
      { id: '1', text: '# Opening', profileId: null },
      { id: '2', text: 'Hello [pause 0.5s]', profileId: 'actor' },
    ],
  };
  const body = renderBody('stories', draft);
  expect(body).toMatchObject({
    default_voice: 'narrator',
    chapters: [
      { title: 'Opening', spans: [{ voice_id: 'actor', text: 'Hello', pause_ms_after: 500 }] },
    ],
  });
});

it('passes book identity and pronunciation to audiobook and shared output options to Stories', () => {
  const draft = {
    ...longformSession.state.drafts.audiobook,
    title: 'Book',
    metadata: { author: 'Writer' },
    loudness: 'acx' as const,
    cover: { path: '/covers/fixture.png', name: 'cover.png' },
    lexicon: [{ word: ' SQL ', pronunciation: ' sequel ' }],
  };
  expect(renderBody('audiobook', draft)).toMatchObject({
    metadata: { title: 'Book', author: 'Writer' },
    loudness: 'acx',
    cover_path: '/covers/fixture.png',
    lexicon: { SQL: 'sequel' },
  });
  expect(renderBody('stories', draft)).not.toHaveProperty('lexicon');
});

it('only sends narration verification on opt-in and attaches review to the finished audio', async () => {
  const verification = {
    checked: 2,
    flagged: 1,
    replaced: 0,
    skipped: 0,
    examples: [{ expected: 'Meet at six', heard: 'Meet at ten', start_s: 3 }],
  };
  fetchMock.mockResolvedValue(
    eventResponse([
      { type: 'started', chapters: 1 },
      { type: 'chapter', index: 0, verification },
      { type: 'done', output: 'checked.m4b' },
    ]),
  );
  await renderLongform('audiobook', undefined, 'check');
  expect(JSON.parse(fetchMock.mock.calls[0][1].body).verification).toBe('check');
  expect(longformSession.state.drafts.audiobook.outputChapters[0].verification).toEqual(
    verification,
  );
  fetchMock.mockResolvedValue(eventResponse([{ type: 'done', output: 'ordinary.m4b' }]));
  await renderLongform('audiobook');
  expect(JSON.parse(fetchMock.mock.calls[1][1].body)).not.toHaveProperty('verification');
});

it('sends only the chosen takes and preserves the export if a clip expired', async () => {
  const source = 'b'.repeat(64);
  fetchMock.mockResolvedValueOnce(
    eventResponse([
      { type: 'started', chapters: 1 },
      { type: 'chapter', index: 0, verification: { source } },
      { type: 'done', output: 'review.m4b' },
    ]),
  );
  await renderLongform('audiobook', undefined, 'review');
  fetchMock.mockReset();
  const takes = { 0: { 2: 'a'.repeat(64) } };
  fetchMock.mockResolvedValue(
    eventResponse([{ type: 'error', error: 'Expired clip', review_expired: true }]),
  );
  await renderLongform('audiobook', undefined, 'off', takes);
  const body = JSON.parse(fetchMock.mock.calls[0][1].body);
  expect(body.selected_takes).toEqual(takes);
  expect(body.review_sources).toEqual([source]);
  expect(body).not.toHaveProperty('verification');
  expect(longformSession.state.drafts.audiobook.output).toBe('review.m4b');
  expect(longformSession.state.failedRender).toBeUndefined();
});

it('only sends cast assignments used by the current script', () => {
  const draft = {
    ...longformSession.state.drafts.audiobook,
    script: '[voice:Mara] Hello [voice:] Goodbye',
    voiceCast: { Mara: 'actor', Removed: 'old-profile' },
  };
  expect(renderBody('audiobook', draft)).toMatchObject({ voice_map: { Mara: 'actor' } });
});

it('treats object-property names as ordinary unmapped cast names', () => {
  const draft = {
    ...longformSession.state.drafts.audiobook,
    script: '[voice:constructor] Hello [voice:__proto__] Goodbye',
    voiceCast: {},
  };
  expect(renderBody('audiobook', draft)).toHaveProperty('voice_map', {});
});

it('chapter preview uses the same synthesis inputs as the full book', () => {
  const draft = {
    ...longformSession.state.drafts.audiobook,
    script: '[voice:Mara] SQL',
    voiceCast: { Mara: 'actor' },
    language: 'English',
    lexicon: [{ word: 'SQL', pronunciation: 'sequel' }],
  };
  const full = renderBody('audiobook', draft);
  const preview = chapterPreviewBody(draft, 2);
  expect(preview).toMatchObject({
    chapter_index: 2,
    text: draft.script,
    voice_map: full.voice_map,
    default_voice: full.default_voice,
    language: full.language,
    lexicon: { SQL: 'sequel' },
  });
  expect(preview).not.toHaveProperty('cover_path');
});

it('sends identical explicit production overrides to preview and full render', () => {
  const draft = {
    ...longformSession.state.drafts.audiobook,
    overrides: {
      ...longformSession.state.drafts.audiobook.overrides,
      numStep: 24,
      seed: 0,
      postprocess: false,
      varyRepeats: true,
    },
  };
  for (const body of [
    renderBody('audiobook', draft),
    chapterPreviewBody(draft, 0),
    renderBody('stories', draft),
  ]) {
    expect(body).toMatchObject({
      num_step: 24,
      seed: 0,
      postprocess_output: false,
      vary_repeats: true,
    });
  }
});

it.each([
  ['full render', (d: Parameters<typeof renderBody>[1]) => renderBody('audiobook', d)],
  ['chapter preview', (d: Parameters<typeof renderBody>[1]) => chapterPreviewBody(d, 1)],
])('%s: join knobs appear on the wire only after being set', (_name, build) => {
  const pristine = longformSession.state.drafts.audiobook;
  const untouched = build(pristine) as Record<string, unknown>;
  expect(['line_gap_ms', 'paragraph_gap_ms', 'trim_edges'].filter((k) => k in untouched)).toEqual(
    [],
  );
  const tuned = build({
    ...pristine,
    overrides: { ...pristine.overrides, lineGapMs: 200, paragraphGapMs: 0, trimEdges: true },
  }) as Record<string, unknown>;
  expect(tuned).toMatchObject({ line_gap_ms: 200, paragraph_gap_ms: 0, trim_edges: true });
});

it('does not recreate a cleared draft during pagehide persistence', async () => {
  editLongform('stories', { script: 'Must stay deleted' });
  localStorage.setItem('voicestudio.longform.v1', 'old');
  clearLongformDraftForReset();
  window.dispatchEvent(new Event('pagehide'));
  await new Promise((resolve) => setTimeout(resolve, 300));
  expect(localStorage.getItem('voicestudio.longform.v1')).toBeNull();
});
