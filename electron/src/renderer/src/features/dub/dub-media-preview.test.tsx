import { afterEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { DubMediaPreview } from './dub-media-preview';
import {
  getAppliedPlaybackSeekId,
  getPlaybackSeek,
  getPlaybackSeekId,
  publishPlaybackClock,
  requestPlaybackRange,
  requestPlaybackSeek,
  resetPlaybackClock,
  usePlaybackClock,
} from '@/lib/audio/playback-clock';
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
afterEach(cleanup);
it('attaches the playable URL immediately and surfaces failures with a retry', () => {
  const { container } = render(
    <DubMediaPreview src="/api/dub/preview-video/job?lang=en" kind="video" />,
  );
  const video = container.querySelector('video')!;
  expect(video.getAttribute('src')).toContain('lang=en');
  expect(video.controls).toBe(true);
  expect(video.preload).toBe('metadata');
  fireEvent.error(video);
  expect(screen.getByRole('alert')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'common.retry' })).toBeTruthy();
});
it('plays the complete audio directly without creating another dub', () => {
  const { container } = render(
    <DubMediaPreview src="/api/dub/download-audio/job?lang=en&preserve_bg=false" kind="audio" />,
  );
  expect(container.querySelector('audio')?.getAttribute('src')).toContain('preserve_bg=false');
  expect(container.querySelector('video')).toBeNull();
});
it('keeps playback exclusive between the video and the complete dub', () => {
  const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  const { container } = render(
    <>
      <DubMediaPreview src="/video" kind="video" />
      <DubMediaPreview src="/audio" kind="audio" sourceKey="dub-complete" />
    </>,
  );
  fireEvent.play(container.querySelector('video')!);
  fireEvent.play(container.querySelector('audio')!);
  expect(pause).toHaveBeenCalledTimes(1);
  pause.mockRestore();
});
it('seeks to a transcript range and stops at its end', async () => {
  const { requestPlaybackRange } = await import('@/lib/audio/playback-clock');
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  const { container } = render(<DubMediaPreview src="/video" kind="video" />);
  const video = container.querySelector('video')!;
  Object.defineProperty(video, 'readyState', { value: 4 });
  Object.defineProperty(video, 'duration', { value: 100 });
  const { act, waitFor } = await import('@testing-library/react');
  act(() => requestPlaybackRange('dub-preview', 7, 9));
  await waitFor(() => expect(video.currentTime).toBe(7));
  expect(play).toHaveBeenCalled();
  video.currentTime = 9.1;
  fireEvent.timeUpdate(video);
  expect(pause).toHaveBeenCalled();
  play.mockRestore();
  pause.mockRestore();
});

it('keeps an unapplied seek through a second track switch in the same project', () => {
  const sourceKey = 'project-preview';
  const onPlaybackPosition = vi.fn();
  const preview = (src: string, key = sourceKey) =>
    <DubMediaPreview src={src} kind="video" sourceKey={key} onPlaybackPosition={onPlaybackPosition} />;
  const { container, rerender } = render(preview('/original'));
  rerender(preview('/spanish'));
  act(() => requestPlaybackSeek(sourceKey, 10));
  const requestId = getPlaybackSeekId(sourceKey);
  expect(requestId).toBeGreaterThan(0);
  rerender(preview('/french'));
  const video = container.querySelector('video')!;
  Object.defineProperty(video, 'readyState', { value: 1, configurable: true });
  Object.defineProperty(video, 'duration', { value: 30 });
  fireEvent.loadedMetadata(video);
  expect(video.currentTime).toBe(10);
  expect(onPlaybackPosition).toHaveBeenCalledWith(video, expect.objectContaining({ id: requestId }));
  expect(getPlaybackSeek(sourceKey)).toBeUndefined();
  expect(getAppliedPlaybackSeekId(sourceKey)).toBe(requestId);
  Object.defineProperty(video, 'readyState', { value: 0 });
  act(() => requestPlaybackSeek(sourceKey, 12));
  rerender(preview('/other-project', 'new-project-preview'));
  Object.defineProperty(video, 'readyState', { value: 1 });
  fireEvent.loadedMetadata(video);
  expect(video.currentTime).toBe(10);
  expect(getPlaybackSeekId(sourceKey)).toBe(0);
});

it('ignores the zero-position reset on a loading track and reports a real seek to zero', () => {
  const sourceKey = 'preview-switch';
  const onPlaybackPosition = vi.fn();
  const props = { kind: 'video' as const, sourceKey, onPlaybackPosition };
  const { container, rerender } = render(<DubMediaPreview src="/old" {...props} />);
  const video = container.querySelector('video')!;
  const clock = renderHook(() => usePlaybackClock(sourceKey));
  Object.defineProperty(video, 'duration', { value: 50 });
  Object.defineProperty(video, 'readyState', { value: 1, configurable: true });
  video.currentTime = 42;
  fireEvent.timeUpdate(video);
  expect(clock.result.current.time).toBe(42);
  onPlaybackPosition.mockClear();
  Object.defineProperty(video, 'readyState', { value: 0, configurable: true });
  rerender(<DubMediaPreview src="/new" {...props} />);
  video.currentTime = 0;
  fireEvent.pause(video);
  fireEvent.timeUpdate(video);
  expect(clock.result.current.time).toBe(42);
  expect(onPlaybackPosition).not.toHaveBeenCalled();
  Object.defineProperty(video, 'readyState', { value: 1 });
  fireEvent.timeUpdate(video);
  expect(clock.result.current.time).toBe(0);
  expect(onPlaybackPosition).toHaveBeenCalledWith(video);
});

it('drops a queued cue range when the preview switches languages', () => {
  const sourceKey = 'project-preview';
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  const preview = (track: string) => (
    <DubMediaPreview src={`/video?lang=${track}`} kind="video" sourceKey={sourceKey} track={track} />
  );
  try {
    const { container, rerender } = render(preview('fr'));
    act(() => requestPlaybackRange(sourceKey, 12, 14, 'fr'));
    rerender(preview('es'));
    const video = container.querySelector('video')!;
    Object.defineProperty(video, 'readyState', { value: 1 });
    Object.defineProperty(video, 'duration', { value: 30 });
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(0);
    expect(play).not.toHaveBeenCalled();
    expect(getPlaybackSeekId(sourceKey, 'fr')).toBe(0);
  } finally {
    play.mockRestore();
  }
});

it('keeps the observed playhead until a deferred seek reaches a ready player', () => {
  const sourceKey = 'deferred-playback';
  try {
    const clock = renderHook(() => usePlaybackClock(sourceKey));
    act(() => publishPlaybackClock(sourceKey, 2, 6));
    act(() => requestPlaybackSeek(sourceKey, 9, { track: 'es', deferClamping: true }));
    expect(clock.result.current.time).toBe(2);
    expect(clock.result.current.seek?.time).toBe(9);
  } finally {
    act(() => resetPlaybackClock(sourceKey));
  }
});

it('drops same-track cue ranges from an older publication', () => {
  const sourceKey = 'republished-range';
  const first = '/video?lang=es&publication=first';
  const second = '/video?lang=es&publication=second';
  const preview = (src: string) => <DubMediaPreview src={src} kind="video" sourceKey={sourceKey} track="es" />;
  const { container, rerender } = render(preview(first));
  act(() => requestPlaybackRange(sourceKey, 12, 14, 'es', first));
  rerender(preview(second));
  const video = container.querySelector('video')!;
  Object.defineProperties(video, { duration: { value: 30 }, readyState: { value: 1 } });
  fireEvent.loadedMetadata(video);
  expect(video.currentTime).toBe(0);
  expect(getPlaybackSeekId(sourceKey, 'es')).toBe(0);
});

it('drops a queued cue if its preview could not be verified while loading', () => {
  const sourceKey = 'unverified-range';
  const src = '/video?lang=es';
  const preview = (verified: boolean) => (
    <DubMediaPreview src={src} kind="video" sourceKey={sourceKey} track="es" allowCueSeeks={verified} />
  );
  const { container, rerender } = render(preview(true));
  act(() => requestPlaybackRange(sourceKey, 12, 14, 'es', src));
  rerender(preview(false));
  expect(getPlaybackSeek(sourceKey)).toBeUndefined();
  const video = container.querySelector('video')!;
  Object.defineProperties(video, { duration: { value: 30 }, readyState: { value: 1 } });
  fireEvent.loadedMetadata(video);
  expect(video.currentTime).toBe(0);
  expect(getPlaybackSeekId(sourceKey, 'es')).toBe(0);
});

it('uses the committed player clock if a seek arrives just before metadata', () => {
  const sourceKey = 'fresh-metadata-seek';
  const { container } = render(<DubMediaPreview src="/video" kind="video" sourceKey={sourceKey} />);
  const video = container.querySelector('video')!;
  Object.defineProperties(video, { duration: { value: 30 }, readyState: { value: 1 } });
  act(() => {
    requestPlaybackSeek(sourceKey, 12);
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(12);
  });
});

it('can scrub the current mix without cue metadata', () => {
  const sourceKey = 'unverified-scrub';
  const src = '/video?lang=es&publication=current';
  const { container } = render(
    <DubMediaPreview src={src} kind="video" sourceKey={sourceKey} track="es" allowCueSeeks={false} />,
  );
  const video = container.querySelector('video')!;
  Object.defineProperties(video, { duration: { value: 30 }, readyState: { value: 1 } });
  act(() => requestPlaybackSeek(sourceKey, 8, { track: 'es', mediaSource: src, deferClamping: true }));
  expect(video.currentTime).toBe(8);
  act(() => requestPlaybackSeek(sourceKey, 12, {
    track: 'es', mediaSource: '/video?lang=es&publication=older', deferClamping: true,
  }));
  expect(video.currentTime).toBe(8);
});

it('reports play failures only for the current media load', async () => {
  const sourceKey = 'republished-error';
  let reject!: (reason: unknown) => void;
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play')
    .mockImplementationOnce(() => new Promise<void>((_, fail) => { reject = fail; }))
    .mockRejectedValueOnce(new DOMException('Interrupted', 'AbortError'))
    .mockRejectedValueOnce(new Error('Playback failed'));
  try {
    const preview = (src: string) => <DubMediaPreview src={src} kind="video" sourceKey={sourceKey} />;
    const { container, rerender } = render(preview('/first'));
    const video = container.querySelector('video')!;
    Object.defineProperties(video, { duration: { value: 30 }, readyState: { value: 1 } });
    act(() => requestPlaybackRange(sourceKey, 12, 14));
    rerender(preview('/second'));
    await act(async () => { reject(new Error('Failed before the media changed')); });
    await act(async () => requestPlaybackRange(sourceKey, 12, 14));
    expect(screen.queryByRole('alert')).toBeNull();
    await act(async () => requestPlaybackRange(sourceKey, 12, 14));
    expect(screen.getByRole('alert')).toBeTruthy();
  } finally {
    play.mockRestore();
  }
});

it('uses the destination duration for a queued cue and skips a range beyond it', () => {
  const sourceKey = 'project-preview';
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  try {
    const { container } = render(
      <DubMediaPreview src="/video?lang=fr" kind="video" sourceKey={sourceKey} track="fr" />,
    );
    act(() => publishPlaybackClock(sourceKey, 0, 6));
    const clock = renderHook(() => usePlaybackClock(sourceKey));
    act(() => requestPlaybackRange(sourceKey, 8, 9, 'fr'));
    expect(clock.result.current.time).toBe(0);
    const video = container.querySelector('video')!;
    Object.defineProperty(video, 'readyState', { value: 1 });
    Object.defineProperty(video, 'duration', { value: 12 });
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(8);
    expect(play).toHaveBeenCalledOnce();
    const appliedId = getPlaybackSeekId(sourceKey, 'fr');
    act(() => requestPlaybackRange(sourceKey, 13, 14, 'fr'));
    expect(getPlaybackSeekId(sourceKey, 'fr')).toBe(appliedId);
    expect(video.currentTime).toBe(8);
    expect(clock.result.current.time).toBe(8);
    expect(play).toHaveBeenCalledOnce();
  } finally {
    play.mockRestore();
  }
});

it('keeps active playback exclusive when saving changes the project key', () => {
  const preview = (sourceKey: string) => (
    <>
      <DubMediaPreview src="/video" kind="video" sourceKey={sourceKey} />
      <DubMediaPreview src="/audio" kind="audio" sourceKey="other-preview" />
    </>
  );
  const { container, rerender } = render(preview('unsaved'));
  const video = container.querySelector('video')!;
  const pause = vi.spyOn(video, 'pause').mockImplementation(() => {});
  try {
    fireEvent.play(video);
    rerender(preview('saved'));
    expect(pause).not.toHaveBeenCalled();
    fireEvent.play(container.querySelector('audio')!);
    expect(pause).toHaveBeenCalledTimes(1);
  } finally {
    pause.mockRestore();
  }
});

it('stops at the active cue end even when saving changes the project key', () => {
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  const { container, rerender } = render(
    <DubMediaPreview src="/video" kind="video" sourceKey="unsaved" />,
  );
  const video = container.querySelector('video')!;
  const pause = vi.spyOn(video, 'pause').mockImplementation(() => {});
  try {
    Object.defineProperty(video, 'readyState', { value: 4 });
    Object.defineProperty(video, 'duration', { value: 30 });
    act(() => requestPlaybackRange('unsaved', 12, 14));
    expect(video.currentTime).toBe(12);
    rerender(<DubMediaPreview src="/video" kind="video" sourceKey="saved" />);
    video.currentTime = 13.99;
    fireEvent.timeUpdate(video);
    expect(pause).not.toHaveBeenCalled();
    video.currentTime = 14;
    fireEvent.timeUpdate(video);
    expect(pause).toHaveBeenCalledOnce();
  } finally {
    play.mockRestore();
    pause.mockRestore();
  }
});
