import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { LoaderCircleIcon, PauseIcon, PlayIcon, SquareIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { formatElapsed, nextBars, rmsToLevel } from './level-meter';
import type { DictationState, LiveDictation } from './live-dictation';
import type { useRecording } from '@/hooks/use-recording';

function Signal({
  live,
  state,
  recording,
}: {
  live: LiveDictation;
  state: DictationState;
  recording: ReturnType<typeof useRecording>;
}) {
  const level = useRef(0);
  const [bars, setBars] = useState<number[]>(() => Array(41).fill(0));
  const [elapsed, setElapsed] = useState(0);
  const active = !state.paused && (recording.isRecording || state.stage === 'recording');
  useEffect(() => {
    if (recording.isRecording) level.current = rmsToLevel(recording.level);
  }, [recording.level, recording.isRecording]);
  useEffect(() => {
    if (!active) return;
    const unsubscribe = recording.isRecording
      ? undefined
      : live.onLevel((value) => {
          level.current = value;
        });
    let last = performance.now();
    const timer = window.setInterval(() => {
      const now = performance.now();
      const delta = now - last;
      last = now;
      setElapsed((previous) => previous + delta);
      setBars((previous) => nextBars(previous, level.current));
    }, 70);
    return () => {
      clearInterval(timer);
      unsubscribe?.();
      level.current = 0;
    };
  }, [active, live, recording.isRecording]);
  return (
    <div className="flex flex-col items-center gap-5">
      <div aria-hidden className="flex h-16 items-center gap-1 text-primary">
        {bars.map((bar, i) => (
          <span
            key={i}
            className="w-0.5 rounded-full bg-current motion-safe:transition-[height] duration-75"
            style={{ height: 4 + bar * 56, opacity: active ? 0.3 + i / 60 : 0.35 }}
          />
        ))}
      </div>
      <span role="timer" className="text-4xl font-medium tracking-tight tabular-nums">
        {formatElapsed(recording.isRecording ? recording.seconds * 1000 : elapsed)}
      </span>
    </div>
  );
}

export function CaptureSession({
  live,
  state,
  recording,
  busy,
  file,
  cancelJob,
}: {
  live: LiveDictation;
  state: DictationState;
  recording: ReturnType<typeof useRecording>;
  busy: boolean;
  file: File | null;
  cancelJob: () => void;
}) {
  const { t } = useTranslation();
  const reading = useRef<HTMLParagraphElement>(null);
  const follow = useRef(true);
  useEffect(() => {
    const node = reading.current;
    if (node && follow.current) node.scrollTop = node.scrollHeight;
  }, [state.text]);
  const recordingFile = recording.isRecording || recording.isStarting;
  const listening = state.stage === 'recording';
  const status = busy
    ? 'referenceAsr.busy'
    : recording.isStarting
      ? 'clone.starting_recording'
      : recording.isRecording
        ? 'capture.listening_label'
        : listening
          ? state.paused
            ? 'common.paused'
            : 'capture.listening_label'
          : state.modelStage === 'downloading'
            ? 'capture.model_downloading'
            : state.modelStage
              ? 'capture.model_loading'
              : state.stage === 'transcribing'
                ? 'capture.transcribing_label'
                : 'common.loading';
  return (
    <section className="studio-scrollbar flex min-h-0 flex-1 flex-col overflow-y-auto px-5 py-8">
      <div className="mx-auto my-auto flex w-full max-w-2xl flex-col items-center gap-6">
        {listening || recording.isRecording ? (
          <Signal live={live} state={state} recording={recording} />
        ) : (
          <LoaderCircleIcon aria-hidden className="size-8 text-primary motion-safe:animate-spin" />
        )}
        <div role="status" className="text-sm font-medium text-muted-foreground">
          {t(status)}
        </div>
        {busy && file && <p className="max-w-full truncate text-lg">{file.name}</p>}
        {!busy && !recordingFile && (
          <p
            ref={reading}
            dir="auto"
            aria-live="polite"
            onScroll={(event) => {
              const node = event.currentTarget;
              follow.current = node.scrollHeight - node.clientHeight - node.scrollTop < 36;
            }}
            className="studio-scrollbar max-h-[38dvh] min-h-12 w-full select-text overflow-y-auto px-3 text-center text-xl leading-relaxed whitespace-pre-wrap [overflow-wrap:anywhere]"
          >
            {state.text}
          </p>
        )}
        <div className="flex flex-wrap items-center justify-center gap-2 rounded-2xl border border-border/60 bg-muted/25 p-2 empty:hidden">
          {listening && (
            <Button variant="ghost" onClick={() => live.pause()}>
              {state.paused ? <PlayIcon /> : <PauseIcon />}
              {t(state.paused ? 'common.resume' : 'common.pause')}
            </Button>
          )}
          {(listening || recording.isRecording) && (
            <Button onClick={() => (recording.isRecording ? recording.stop() : void live.stop())}>
              <SquareIcon />
              {t(recording.isRecording ? 'clone.stop_recording' : 'common.stop')}
            </Button>
          )}
          {!recordingFile && (
            <Button variant="ghost" onClick={() => (busy ? cancelJob() : live.cancel())}>
              {t('common.cancel')}
            </Button>
          )}
        </div>
      </div>
    </section>
  );
}
