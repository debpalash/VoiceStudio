import { setRecordingBusy } from '@/lib/store/reference';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { throttle } from '@tanstack/react-pacer';
import { toast } from 'sonner';
import {
  acquireSystemAudioStream,
  buildAudioInputConstraints,
  describeMicError,
  describeSystemAudioError,
  extensionForMime,
  listAudioInputs,
  startInputLevelMonitor,
  loadSystemAudioSupport,
  startSupportedMediaRecorder,
  type CaptureSource,
  type ChannelMode,
  type SystemAudioSupport,
} from '@/lib/audio/recorder';
import { tr } from '@/lib/i18n-text';
import { beginAppActivity } from '@/lib/app-activity';

export type { CaptureSource, ChannelMode, SystemAudioSupport } from '@/lib/audio/recorder';

/** Below this the blob is a click, not speech — MediaRecorder headers alone are a few hundred bytes. */
const MIN_RECORDING_BYTES = 1000;
const TIMER_TICK_MS = 100;
const LEVEL_THROTTLE_MS = 50;
const LIMIT_MARGIN_S = 1;

export interface UseRecording {
  isRecording: boolean;
  isStarting: boolean;
  seconds: number;
  /** Microphone by default; system audio only when chosen and supported (#4707). */
  captureSource: CaptureSource;
  setCaptureSource: (source: CaptureSource) => void;
  /** `off`, `supported`, or why system audio is unavailable on this computer. */
  systemAudio: SystemAudioSupport;
  inputs: MediaDeviceInfo[];
  selectedInputId: string;
  setSelectedInputId: (id: string) => void;
  channelMode: ChannelMode;
  setChannelMode: (mode: ChannelMode) => void;
  /** Audio input RMS level, 0..1. */
  level: number;
  start(): Promise<void>;
  stop(): void;
}

/**
 * Microphone recording → `onRecorded(file)`, delivered as captured. A recording
 * is a reference like an imported file: generation's "Clean reference noise"
 * setting treats both alike, so recordings are not separately denoised or
 * resampled here (#4728).
 */
export function useRecording(
  /** May resolve false when the take was not loaded (yet): no success toast then. */
  onRecorded: (file: File) => void | Promise<boolean>,
  trackReference = true,
  /**
   * Stop by itself at this length. A clone reference over the hard cap was
   * rejected after recording and the take was lost (#4732); stopping at the cap
   * keeps every take usable.
   */
  maxSeconds?: number,
): UseRecording {
  const onRecordedRef = useRef(onRecorded);
  useEffect(() => {
    onRecordedRef.current = onRecorded;
  }, [onRecorded]);

  const [isRecording, setIsRecording] = useState(false);
  const [isStarting, setIsStarting] = useState(false);
  const finishActivity = useRef<(() => void) | null>(null);
  useEffect(() => {
    const busy = isRecording || isStarting;
    if (busy && !finishActivity.current) finishActivity.current = beginAppActivity('recording');
    if (!busy && finishActivity.current) {
      finishActivity.current();
      finishActivity.current = null;
    }
  }, [isRecording, isStarting]);
  useEffect(
    () => () => {
      finishActivity.current?.();
      finishActivity.current = null;
    },
    [],
  );
  useEffect(() => {
    if (!trackReference) return;
    setRecordingBusy(isRecording || isStarting);
    return () => setRecordingBusy(false);
  }, [isRecording, isStarting, trackReference]);
  const [seconds, setSeconds] = useState(0);
  const [requestedSource, setCaptureSource] = useState<CaptureSource>('microphone');
  const [systemAudio, setSystemAudio] = useState<SystemAudioSupport>('off');
  // A choice that is not available here records the microphone.
  const captureSource: CaptureSource =
    requestedSource === 'system' && systemAudio === 'supported' ? 'system' : 'microphone';
  const [inputs, setInputs] = useState<MediaDeviceInfo[]>([]);
  const [selectedInputId, setSelectedInputId] = useState('');
  const [channelMode, setChannelMode] = useState<ChannelMode>('auto');
  const [level, setLevel] = useState(0);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const stopLevelRef = useRef<(() => void) | null>(null);
  const startingRef = useRef(false);
  const lifecycle = useRef(0);

  // 60 fps analyser samples would re-render the whole form; ~20 fps is plenty for a meter.
  const publishLevel = useMemo(
    () => throttle((value: number) => setLevel(value), { wait: LEVEL_THROTTLE_MS }),
    [],
  );

  const refreshInputs = useCallback(async () => {
    try {
      const devices = await listAudioInputs();
      setInputs(devices);
      setSelectedInputId((current) =>
        current && !devices.some((device) => device.deviceId === current) ? '' : current,
      );
    } catch {
      setInputs([]);
    }
  }, []);

  const stopLevelMonitor = useCallback(() => {
    stopLevelRef.current?.();
    stopLevelRef.current = null;
    setLevel(0);
  }, []);

  const clearTimer = useCallback(() => {
    if (timerRef.current) clearInterval(timerRef.current);
    timerRef.current = null;
  }, []);

  const releaseStream = useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
  }, []);

  useEffect(() => {
    void refreshInputs();
    const mediaDevices = typeof navigator === 'undefined' ? undefined : navigator.mediaDevices;
    const onChange = (): void => void refreshInputs();
    mediaDevices?.addEventListener?.('devicechange', onChange);
    return () => {
      lifecycle.current++;
      const recorder = recorderRef.current;
      recorderRef.current = null;
      if (recorder && recorder.state !== 'inactive') recorder.stop();
      mediaDevices?.removeEventListener?.('devicechange', onChange);
      stopLevelRef.current?.();
      clearTimer();
      releaseStream();
    };
  }, [refreshInputs, clearTimer, releaseStream]);

  useEffect(() => {
    let live = true;
    void loadSystemAudioSupport().then((support) => {
      if (live) setSystemAudio(support);
    });
    return () => {
      live = false;
    };
  }, []);

  const finishRecording = useCallback(
    (blob: Blob, extension: string) => {
      clearTimer();
      stopLevelMonitor();
      releaseStream();
      recorderRef.current = null;
      setIsRecording(false);
      if (blob.size < MIN_RECORDING_BYTES) {
        toast.error(tr('recording.too_short'));
        return;
      }
      const loaded = onRecordedRef.current(
        new File([blob], `recording.${extension}`, { type: blob.type }),
      );
      const announce = (accepted = true) => {
        if (accepted) toast.success(tr('recording.loaded'));
      };
      if (loaded) void loaded.then(announce);
      else announce();
    },
    [clearTimer, stopLevelMonitor, releaseStream],
  );

  const start = useCallback(async () => {
    if (startingRef.current || recorderRef.current) return;
    const generation = lifecycle.current;
    startingRef.current = true;
    setIsStarting(true);
    try {
      const stream =
        captureSource === 'system'
          ? await acquireSystemAudioStream(() => generation === lifecycle.current)
          : await navigator.mediaDevices.getUserMedia(
              buildAudioInputConstraints(selectedInputId, channelMode),
            );
      if (generation !== lifecycle.current) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;
      if (captureSource === 'microphone') {
        // Labels are only populated once a stream has been granted.
        void refreshInputs();
      }
      stopLevelMonitor();
      try {
        stopLevelRef.current = startInputLevelMonitor(stream, publishLevel);
      } catch {
        // The meter is optional; recording must still work without Web Audio.
        stopLevelRef.current = null;
      }

      const chunks: Blob[] = [];
      let format = { mimeType: 'audio/webm', extension: 'webm' };
      const started = startSupportedMediaRecorder(stream, {
        onData: (chunk) => {
          if (chunk.type)
            format = { mimeType: chunk.type, extension: extensionForMime(chunk.type) };
          chunks.push(chunk);
        },
        onStop: () => {
          if (generation !== lifecycle.current) return;
          finishRecording(new Blob(chunks, { type: format.mimeType }), format.extension);
        },
      });
      if (!started) {
        stopLevelMonitor();
        releaseStream();
        toast.error(tr('recording.recorder_unsupported'));
        return;
      }
      format = { mimeType: started.mimeType, extension: started.extension };
      recorderRef.current = started.recorder;
      if (captureSource === 'system' && typeof stream.getAudioTracks === 'function') {
        for (const track of stream.getAudioTracks()) {
          track.onended = () => {
            if (recorderRef.current === started.recorder && started.recorder.state !== 'inactive') {
              started.recorder.stop();
            }
          };
        }
      }
      setSeconds(0);
      setIsRecording(true);
      const startedAt = Date.now();
      timerRef.current = setInterval(() => {
        const elapsed = Math.round((Date.now() - startedAt) / TIMER_TICK_MS) / 10;
        setSeconds(elapsed);
        const recorder = recorderRef.current;
        // A second early: the encoded clip runs slightly past the timer, and a
        // clip over the cap is still rejected when it is loaded.
        const stopAt = maxSeconds ? maxSeconds - LIMIT_MARGIN_S : 0;
        if (stopAt > 0 && elapsed >= stopAt && recorder && recorder.state !== 'inactive') {
          clearTimer();
          recorder.stop(); // onstop → finishRecording
          toast.info(tr('recording.limit_reached', { seconds: maxSeconds }));
        }
      }, TIMER_TICK_MS);
    } catch (err) {
      if (generation !== lifecycle.current) return;
      stopLevelMonitor();
      releaseStream();
      const { key, params } =
        captureSource === 'system' ? describeSystemAudioError(err) : describeMicError(err);
      toast.error(tr(key, params), { duration: 6000 });
    } finally {
      startingRef.current = false;
      if (generation === lifecycle.current) setIsStarting(false);
    }
  }, [
    captureSource,
    selectedInputId,
    channelMode,
    refreshInputs,
    stopLevelMonitor,
    releaseStream,
    publishLevel,
    finishRecording,
    clearTimer,
    maxSeconds,
  ]);

  const stop = useCallback(() => {
    const recorder = recorderRef.current;
    if (recorder) {
      // onstop → finishRecording, which ends the busy state once the take is
      // delivered: nothing else can be picked in between.
      // A repeated stop finds it inactive and keeps waiting.
      if (recorder.state !== 'inactive') recorder.stop();
      stopLevelMonitor();
      return;
    }
    clearTimer();
    releaseStream();
    stopLevelMonitor();
    setIsRecording(false);
  }, [clearTimer, releaseStream, stopLevelMonitor]);

  return {
    isRecording,
    isStarting,
    seconds,
    captureSource,
    setCaptureSource,
    systemAudio,
    inputs,
    selectedInputId,
    setSelectedInputId,
    channelMode,
    setChannelMode,
    level,
    start,
    stop,
  };
}
