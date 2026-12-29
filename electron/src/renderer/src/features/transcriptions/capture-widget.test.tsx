import { act, fireEvent, render, screen } from '@testing-library/react';
import { useSyncExternalStore } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CaptureWidget } from './capture-widget';
import i18n from '@/i18n';
import { addTranscription } from '@shared/utils/transcriptionsStore';

// A real external store, not a plain object read: without a subscription the
// component never re-renders on a stage change, and these assertions would
// pass even against the bug they exist to catch.
const backendStore = vi.hoisted(() => {
  const listeners = new Set<() => void>();
  // Closure state, not `this`: these are handed to React as bare callbacks,
  // where `this` is undefined in a strict-mode module.
  let stage = 'unresponsive';
  return {
    reset: () => {
      stage = 'unresponsive';
    },
    set: (next: string) => {
      if (stage === next) return;
      stage = next;
      for (const listener of listeners) listener();
    },
    get: () => stage,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
});

// The real predicate is deliberately NOT stubbed: whether a busy backend counts
// as reachable is exactly what this test pins down.
vi.mock('@/hooks/use-backend-status', () => ({
  useBackendStatus: () => {
    // Subscribing is what makes a stage change re-render the widget, which is
    // the entire mechanism the regression depended on.
    useSyncExternalStore(backendStore.subscribe, backendStore.get, backendStore.get);
    return { stage: backendStore.get(), baseUrl: 'http://127.0.0.1:3900' };
  },
}));

const capture = vi.hoisted(() => ({
  accept: vi.fn(async () => {}),
  cancel: vi.fn(async () => {}),
  deliver: vi.fn(async () => 'copied'),
  onEvent: vi.fn(),
  phase: vi.fn(async () => {}),
  ready: vi.fn(async () => {}),
  expand: vi.fn(async () => {}),
}));

const dictation = vi.hoisted(() => {
  // `useSyncExternalStore` compares snapshots with Object.is, so this must be
  // one stable object — a fresh literal per call loops React forever.
  const snapshot = {
    stage: 'recording',
    text: '',
    paused: false,
    issue: undefined as string | undefined,
  };
  return {
    snapshot,
    cancel: vi.fn(),
    disconnected: vi.fn(),
    pause: vi.fn(),
    start: vi.fn(async () => {}),
    stop: vi.fn(async () => {}),
    getSnapshot: () => snapshot,
    subscribe: () => () => {},
    onLevel: () => () => {},
  };
});

// `CaptureWidget` does `new LiveDictation()`, so the mock must be a real
// constructor whose instances share the spies above.
vi.mock('./live-dictation', () => ({
  LiveDictation: class {
    cancel = dictation.cancel;
    disconnected = dictation.disconnected;
    pause = dictation.pause;
    start = dictation.start;
    stop = dictation.stop;
    getSnapshot = dictation.getSnapshot;
    subscribe = dictation.subscribe;
    onLevel = dictation.onLevel;
  },
}));
vi.mock('@shared/utils/transcriptionsStore', () => ({ addTranscription: vi.fn() }));

/** Let the effect subscribe, then push a `start`-shaped capture event into it. */
async function mountAndStartSession(compact?: boolean): Promise<void> {
  const onEvent = capture.onEvent.mock.calls.at(-1)?.[0] as ((e: unknown) => void) | undefined;
  if (!onEvent) throw new Error('capture widget never subscribed to native events');
  await act(async () => {
    onEvent({ action: 'start', session: 7, compact });
  });
}

beforeEach(() => {
  backendStore.reset();
  dictation.snapshot.stage = 'recording';
  dictation.snapshot.text = '';
  dictation.snapshot.issue = undefined;
  for (const target of [capture, dictation]) {
    for (const value of Object.values(target)) {
      if (typeof value === 'function' && 'mockClear' in value) value.mockClear();
    }
  }
  capture.onEvent.mockReturnValue(() => {});
  vi.stubGlobal('voicestudio', { capture });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

it('saves the unfinished words before a lost engine closes the recorder', async () => {
  render(<CaptureWidget />);
  await mountAndStartSession();
  const cutOff = (dictation.start.mock.calls.at(-1) as unknown[])[2] as (text: string) => void;
  cutOff('Half a thought');
  expect(addTranscription).toHaveBeenCalledWith({ text: 'Half a thought' });
  expect(capture.deliver).not.toHaveBeenCalled();
  await act(async () => backendStore.set('error'));
  expect(dictation.disconnected).toHaveBeenCalledTimes(1);
  expect(dictation.disconnected.mock.invocationCallOrder[0]).toBeLessThan(
    dictation.cancel.mock.invocationCallOrder[0]!,
  );
});

it('keeps words that could not be saved open to copy', async () => {
  render(<CaptureWidget />);
  await mountAndStartSession();
  dictation.snapshot.issue = 'storage';
  await act(async () => backendStore.set('error'));
  expect(dictation.disconnected).toHaveBeenCalledTimes(1);
  expect(dictation.cancel).not.toHaveBeenCalled();
  expect(capture.cancel).not.toHaveBeenCalled();
});

// #2430 — a busy backend is a live backend, so dictation may start during the
// busy window. The regression this pins: subscribing on `unresponsive` while
// still listing `backend.stage` as an effect dependency meant the very next
// successful health probe flipped the stage to `ready`, re-ran the effect, and
// ran its cleanup — which cancels the recording and tells main to drop the
// session. The dictation died on recovery, before transcription could finish.
describe('native dictation survives a busy backend recovering (#2430)', () => {
  it('keeps the accepted session when a health probe restores ready', async () => {
    render(<CaptureWidget />);
    await mountAndStartSession();
    expect(capture.accept).toHaveBeenCalledWith(7);

    // The supervisor retires `unresponsive` back to `ready` on the next probe.
    await act(async () => backendStore.set('ready'));
    await act(async () => {});

    expect(dictation.cancel).not.toHaveBeenCalled();
    expect(capture.cancel).not.toHaveBeenCalled();
  });

  it('also survives a second busy window without resubscribing', async () => {
    render(<CaptureWidget />);
    await mountAndStartSession();
    const subscriptions = capture.onEvent.mock.calls.length;

    for (const stage of ['ready', 'unresponsive', 'ready', 'unresponsive']) {
      await act(async () => backendStore.set(stage));
    }

    expect(dictation.cancel).not.toHaveBeenCalled();
    expect(capture.cancel).not.toHaveBeenCalled();
    // A stable subscription, not one torn down and rebuilt per stage change.
    expect(capture.onEvent).toHaveBeenCalledTimes(subscriptions);
  });

  it('still tears the session down when the backend is genuinely lost', async () => {
    render(<CaptureWidget />);
    await mountAndStartSession();

    await act(async () => backendStore.set('crashed'));

    expect(capture.cancel).toHaveBeenCalledWith(7);
    expect(dictation.cancel).toHaveBeenCalled();
  });
});

describe('compact push-to-talk overlay', () => {
  it('renders only the meter and timer when main marks the session compact', async () => {
    render(<CaptureWidget />);
    await mountAndStartSession(true);
    expect(screen.getByTestId('compact-overlay')).toBeTruthy();
    expect(screen.queryByRole('status')).toBeNull();
    expect(capture.expand).not.toHaveBeenCalled();
  });

  it('restores the full recorder when dictation ends with no speech', async () => {
    dictation.snapshot.stage = 'done';
    render(<CaptureWidget />);
    await mountAndStartSession(true);
    expect(screen.queryByTestId('compact-overlay')).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent(i18n.t('capture.no_speech'));
    expect(capture.expand).toHaveBeenCalled();
  });

  it('keeps the full recorder when the session is not compact', async () => {
    render(<CaptureWidget />);
    await mountAndStartSession(false);
    expect(screen.queryByTestId('compact-overlay')).toBeNull();
    expect(screen.getByRole('status')).toBeTruthy();
  });

  it('dismisses the language picker with Escape without cancelling dictation', async () => {
    render(<CaptureWidget />);
    await mountAndStartSession(false);
    const globe = screen.getByRole('button', { name: /interface.*English/ });
    fireEvent.click(globe);
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Escape' });
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(globe).toHaveFocus();
    expect(capture.cancel).not.toHaveBeenCalled();
    fireEvent.keyDown(globe, { key: 'Escape' });
    expect(capture.cancel).toHaveBeenCalledWith(7);
  });
});
