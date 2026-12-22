import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import '@/i18n';

const fetchMock = vi.hoisted(() => vi.fn());
const apiJsonMock = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/client', async (original) => ({
  ...(await original<object>()),
  apiFetch: fetchMock,
  apiJson: apiJsonMock,
}));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children, className }: { to: string; children: unknown; className?: string }) => (
    <a href={to} className={className}>
      {children as never}
    </a>
  ),
}));

import {
  editLongform,
  longformSession,
  renderLongform,
  stopLongform,
  useLongformSession,
} from './longform-session';
import { GeneratePanel } from './generate-panel';
import { RenderRecovery, recoveriesFor } from './render-recovery';
import { longformActivity } from '@/lib/longform-activity';

function Panel({ mode }: { mode: 'stories' | 'audiobook' }) {
  const session = useLongformSession();
  return (
    <GeneratePanel
      mode={mode}
      session={session}
      blocker={session.active && session.active !== mode ? 'busy' : null}
      onGenerate={vi.fn()}
      onStop={stopLongform}
    />
  );
}

/** A render that stays mid-book until the test stops it. */
function startHangingRender() {
  const encoder = new TextEncoder();
  fetchMock.mockImplementation(
    (_url: string, options: { signal: AbortSignal }) =>
      new Response(
        new ReadableStream({
          start(stream) {
            for (const event of [
              { type: 'started', job_id: 'job1', chapters: 4 },
              { type: 'chapter', index: 0, title: 'One', duration_s: 1 },
              { type: 'chapter', index: 1, title: 'Two', duration_s: 1 },
            ])
              stream.enqueue(encoder.encode('data: ' + JSON.stringify(event) + '\n\n'));
            options.signal.addEventListener('abort', () =>
              stream.error(new DOMException('Stopped', 'AbortError')),
            );
          },
        }),
      ),
  );
  editLongform('stories', {
    title: 'My tale',
    voice: 'v',
    lines: [{ id: 'a', text: 'Hello', profileId: null }],
  });
  return renderLongform('stories');
}

beforeEach(() => {
  fetchMock.mockReset();
  apiJsonMock.mockReset();
});
afterEach(() => {
  cleanup();
  stopLongform();
});

it('shows the live render again after its page unmounts and remounts', async () => {
  const running = startHangingRender();
  await waitFor(() => expect(longformSession.state.completed).toBe(2));
  const first = render(<Panel mode="stories" />);
  expect(screen.getByText('Chapter 3')).toBeVisible();
  first.unmount(); // the user opens Settings…
  render(<Panel mode="stories" />); // …and comes back
  expect(screen.getByText('Synthesizing 3 of 4 chapters')).toBeVisible();
  expect(screen.getByText('Two')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
  await running;
});

it('turns the other page refusal into the running render with Show progress and Stop', async () => {
  const running = startHangingRender();
  await waitFor(() => expect(longformSession.state.completed).toBe(2));
  expect(longformActivity.state).toMatchObject({
    mode: 'stories',
    title: 'My tale',
    completed: 2,
    total: 4,
    percent: 50,
  });
  render(<Panel mode="audiobook" />);
  expect(screen.getByText(/already rendering/i)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Create audiobook' })).toBeDisabled();
  expect(screen.getByRole('link', { name: /Show progress/ })).toHaveAttribute('href', '/stories');
  expect(screen.getByText(/My tale/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
  await running;
  expect(longformSession.state.active).toBeNull();
  expect(longformSession.state.stopped).toBe(true);
  expect(longformActivity.state).toBeNull();
});

it('offers interrupted Stories renders, which the backend files as "story"', async () => {
  const jobs = [
    { job_id: 's1', type: 'story', title: 'Tale', chapters_done: 3, total_chapters: 8 },
    { job_id: 'a1', type: 'audiobook', title: 'Book', chapters_done: 1, total_chapters: 2 },
  ];
  expect(recoveriesFor('stories', jobs).map((job) => job.job_id)).toEqual(['s1']);
  expect(recoveriesFor('audiobook', jobs).map((job) => job.job_id)).toEqual(['a1']);

  apiJsonMock.mockResolvedValue({ jobs });
  const onResume = vi.fn();
  const view = render(
    <QueryClientProvider client={new QueryClient()}>
      <RenderRecovery mode="stories" active={false} disabled={false} onResume={onResume} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('Tale')).toBeVisible();
  expect(screen.queryByText('Book')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Resume' }));
  expect(onResume).toHaveBeenCalledWith('s1');
  // While a render runs its own manifest is not "interrupted".
  view.rerender(
    <QueryClientProvider client={new QueryClient()}>
      <RenderRecovery mode="stories" active disabled onResume={onResume} />
    </QueryClientProvider>,
  );
  expect(screen.queryByText('Tale')).toBeNull();
});

it('says when interrupted renders cannot be checked and retries on request', async () => {
  apiJsonMock.mockRejectedValueOnce(new Error('backend offline'));
  apiJsonMock.mockResolvedValue({
    jobs: [{ job_id: 's1', type: 'story', title: 'Tale', chapters_done: 3, total_chapters: 8 }],
  });
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RenderRecovery mode="stories" active={false} disabled={false} onResume={vi.fn()} />
    </QueryClientProvider>,
  );
  expect(await screen.findByRole('alert')).toHaveTextContent(
    "Couldn't check for interrupted renders.",
  );
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Tale')).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
});

it('shows one card per interrupted project, explains a disabled Resume and can be dismissed', async () => {
  localStorage.clear();
  const jobs = [
    {
      job_id: 'old',
      plan_key: 'plan-one',
      type: 'audiobook',
      title: 'Book',
      chapters_done: 0,
      total_chapters: 2,
      created_at: 1,
    },
    {
      job_id: 'new',
      plan_key: 'plan-one',
      type: 'audiobook',
      title: 'Book',
      chapters_done: 0,
      total_chapters: 2,
      created_at: 2,
    },
    {
      job_id: 's1',
      type: 'story',
      title: 'Tale',
      chapters_done: 1,
      total_chapters: 3,
      created_at: 3,
    },
  ];
  expect(recoveriesFor('audiobook', jobs).map((job) => job.job_id)).toEqual(['new']);
  expect(recoveriesFor('audiobook', jobs, ['new']).map((job) => job.job_id)).toEqual(['old']);

  apiJsonMock.mockResolvedValue({ jobs });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RenderRecovery
        mode="audiobook"
        active={false}
        disabled
        disabledReason="Text-to-speech is not ready"
        onResume={vi.fn()}
      />
    </QueryClientProvider>,
  );
  expect(await screen.findAllByText('Book')).toHaveLength(1);
  expect(screen.queryByText('Tale')).toBeNull();
  const resume = screen.getByRole('button', { name: 'Resume' });
  expect(resume).toBeDisabled();
  expect(resume).toHaveAccessibleDescription('Text-to-speech is not ready');
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  // Every manifest of that book goes with it.
  await waitFor(() => expect(screen.queryByText('Book')).toBeNull());
  expect(JSON.parse(localStorage.getItem('voicestudio.longform.dismissed-recoveries')!)).toEqual([
    'old',
    'new',
  ]);
});

/** A render whose connection drops right after the last chapter, before `done` arrives. */
function startDroppedRender(chapters = 1, verification?: unknown) {
  const encoder = new TextEncoder();
  fetchMock.mockImplementation(
    () =>
      new Response(
        new ReadableStream({
          start(stream) {
            for (const event of [
              { type: 'started', job_id: 'job9', chapters },
              { type: 'chapter', index: 0, title: 'One', duration_s: 1, verification },
              { type: 'assembling' },
            ])
              stream.enqueue(encoder.encode('data: ' + JSON.stringify(event) + '\n\n'));
          },
          pull(stream) {
            stream.error(new TypeError('network error'));
          },
        }),
      ),
  );
  editLongform('stories', {
    title: 'Long tale',
    voice: 'v',
    lines: [{ id: 'a', text: 'Hello', profileId: null }],
  });
  return renderLongform('stories');
}

it('attaches the finished result the backend recorded when the stream drops before done (#4090)', async () => {
  const done = { type: 'done', output: 'story_job9.m4b', cached_chapters: 0, failed_chapters: 0 };
  apiJsonMock.mockResolvedValue({
    job: { status: 'done' },
    events: [{ seq: 4, payload: JSON.stringify(done) }],
    event_watermark: { seq: 4 },
  });
  await startDroppedRender();
  expect(apiJsonMock.mock.calls[0][0]).toContain('/jobs/job9/events');
  expect(longformSession.state.error).toBeNull();
  expect(longformSession.state.drafts.stories.output).toBe('story_job9.m4b');
});

it('attaches a stored done even while the job row still reads running (#4090)', async () => {
  const done = { type: 'done', output: 'story_job9.m4b', cached_chapters: 0, failed_chapters: 0 };
  apiJsonMock.mockResolvedValue({
    job: { status: 'running' },
    events: [{ seq: 4, payload: JSON.stringify(done) }],
    event_watermark: { seq: 4 },
  });
  await startDroppedRender();
  expect(longformSession.state.error).toBeNull();
  expect(longformSession.state.drafts.stories.output).toBe('story_job9.m4b');
});

it('keeps the stream error while a running job has not stored done yet', async () => {
  apiJsonMock.mockResolvedValue({
    job: { status: 'running' },
    events: [
      {
        seq: 2,
        payload: JSON.stringify({ type: 'chapter', index: 0, title: 'One', duration_s: 1 }),
      },
    ],
    event_watermark: { seq: 2 },
  });
  await startDroppedRender();
  expect(longformSession.state.error).toBe('network error');
});

it('keeps the stream error when the backend has no finished result for the dropped render', async () => {
  apiJsonMock.mockResolvedValue({
    job: { status: 'cancelled' },
    events: [],
    event_watermark: { seq: 3 },
  });
  await startDroppedRender();
  expect(longformSession.state.error).toBe('network error');
  expect(apiJsonMock).toHaveBeenCalledTimes(1);
});

it('restores chapter results lost with done, so cue timings stay complete (#4090)', async () => {
  const lost = { type: 'chapter', index: 1, title: 'Two', duration_s: 2 };
  const done = { type: 'done', output: 'story_job9.m4b', cached_chapters: 0, failed_chapters: 0 };
  apiJsonMock.mockResolvedValue({
    job: { status: 'done' },
    events: [
      {
        seq: 2,
        payload: JSON.stringify({ type: 'chapter', index: 0, title: 'One', duration_s: 1 }),
      },
      { seq: 3, payload: JSON.stringify(lost) },
      { seq: 5, payload: JSON.stringify(done) },
    ],
    event_watermark: { seq: 5 },
  });
  await startDroppedRender(2);
  expect(longformSession.state.error).toBeNull();
  expect(longformSession.state.drafts.stories.outputChapters.map((c) => c.title)).toEqual([
    'One',
    'Two',
  ]);
});

it('shows distinct interrupted renders with the same title and chapter count', () => {
  const common = { type: 'audiobook', title: 'Untitled', chapters_done: 1, total_chapters: 2 };
  const jobs = [
    { ...common, job_id: 'earlier', plan_key: 'one', created_at: 1 },
    { ...common, job_id: 'latest-retry', plan_key: 'one', created_at: 2 },
    { ...common, job_id: 'separate', plan_key: 'two', created_at: 3 },
    { ...common, job_id: 'legacy', created_at: 4 },
  ];
  expect(recoveriesFor('audiobook', jobs).map((job) => job.job_id)).toEqual([
    'legacy',
    'separate',
    'latest-retry',
  ]);
});

it('preserves live retake choices when history replays only counts', async () => {
  const counts = { checked: 1, flagged: 1, skipped: 0, replaced: 0 };
  const live = { ...counts, examples: [{ take: 'a'.repeat(64), span: 0 }] };
  apiJsonMock.mockResolvedValue({
    job: { status: 'done' },
    events: [
      { seq: 1, payload: JSON.stringify({ type: 'chapter', index: 0, verification: counts }) },
      { seq: 2, payload: JSON.stringify({ type: 'done', output: 'story_job9.m4b' }) },
    ],
    event_watermark: { seq: 2 },
  });
  await startDroppedRender(1, live);
  expect(longformSession.state.drafts.stories.outputChapters[0].verification).toEqual(live);
});
