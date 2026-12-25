import type { Profile } from '@/lib/api/types';
import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import { CLONE_MAX_SECONDS, REF_HARD_MAX_SECONDS } from '@/lib/api/generate';
import { probeAudioDuration } from '@/lib/audio/probe';
import { createObjectUrl, revokeObjectUrl } from '@/lib/audio/object-url';
import { patchCloneSettings } from './clone-settings';

export interface ReferenceState {
  pending?: boolean;
  removeHum?: boolean;
  variants?: Record<'original' | 'cleaned', { file: File; durationSeconds: number | null }>;
  file: File | null;
  durationSeconds: number | null;
  objectUrl: string | null;
}

export interface SetReferenceResult {
  /** False when the clip was rejected (longer than REF_HARD_MAX_SECONDS). */
  ok: boolean;
  durationSeconds: number | null;
  /** Longer than the CLONE_MAX_SECONDS recommendation: accepted; the UI says what the engine uses. */
  tooLong: boolean;
}

const EMPTY: ReferenceState = { file: null, durationSeconds: null, objectUrl: null };

export const recordingBusyStore = new Store(false);
export function setRecordingBusy(busy: boolean) {
  recordingBusyStore.setState(() => busy);
}

export const referenceStore = new Store<ReferenceState>(EMPTY);

// Monotonic token so a slow probe for an older pick can never overwrite a
// newer one (drop two files quickly, or clear while a probe is in flight).
let latestPick = 0;

export function useReference(): ReferenceState {
  return useStore(referenceStore);
}

function replaceState(next: ReferenceState): void {
  revokeObjectUrl(referenceStore.state.objectUrl);
  referenceStore.setState(() => next);
}

export function clearReference(): void {
  latestPick += 1;
  replaceState(EMPTY);
}

export interface ReferenceReservation {
  /** False once any later pick, clear or saved voice took over. */
  isCurrent(): boolean;
  /** Give the claim up without choosing a clip. */
  release(): void;
}

/**
 * Claim the reference for a clip still being checked or trimmed. It counts as
 * pending until committed or released, so nothing generates with the old voice.
 */
export function reserveReference(): ReferenceReservation {
  const pick = ++latestPick;
  referenceStore.setState((state) => ({ ...state, pending: true }));
  const isCurrent = () => pick === latestPick;
  return {
    isCurrent,
    release() {
      if (!isCurrent()) return;
      latestPick += 1;
      referenceStore.setState(({ pending: _pending, ...state }) => state);
    },
  };
}

/** Reference identity is independent of the script's output language. */
export function selectCloneProfile(
  profile: Pick<Profile, 'id' | 'ref_text' | 'instruct' | 'language'>,
): void {
  clearReference();
  patchCloneSettings({
    selectedProfileId: profile.id,
    blendProfileId: '',
    refText: profile.ref_text ?? '',
    instruct: profile.instruct ?? '',
  });
}

/**
 * Set (or clear) the reference clip. Probes the duration first: clips over
 * REF_HARD_MAX_SECONDS are rejected outright (automatic passage selection
 * stops there); clips over CLONE_MAX_SECONDS are accepted with `tooLong`, and
 * the engine keeps as much of them as it can use (#2281). Picking a file
 * deselects any saved voice — exactly one of the two feeds `/generate`.
 * Pass `knownSeconds` for a clip already probed: it is then committed
 * synchronously, so no later pick can slip in between.
 */
export async function setReferenceFile(
  file: File | null,
  knownSeconds?: number | null,
): Promise<SetReferenceResult> {
  const pick = ++latestPick;
  if (!file) {
    replaceState(EMPTY);
    return { ok: true, durationSeconds: null, tooLong: false };
  }
  referenceStore.setState((state) => ({ ...state, pending: true }));
  let durationSeconds: number | null;
  try {
    durationSeconds =
      knownSeconds === undefined
        ? await probeAudioDuration(file, REF_HARD_MAX_SECONDS)
        : knownSeconds;
  } finally {
    if (pick === latestPick) referenceStore.setState(({ pending: _pending, ...state }) => state);
  }
  const superseded = pick !== latestPick;
  if (durationSeconds !== null && durationSeconds > REF_HARD_MAX_SECONDS) {
    return { ok: false, durationSeconds, tooLong: true };
  }
  const tooLong = durationSeconds !== null && durationSeconds > CLONE_MAX_SECONDS;
  if (!superseded) {
    // A new raw recording/upload is a new voice identity. Do not silently
    // carry the previous saved profile's transcript or delivery direction into
    // it. Output language belongs to the script and must survive voice changes.
    patchCloneSettings({
      selectedProfileId: null,
      blendProfileId: '',
      refText: '',
      instruct: '',
    });
    replaceState({ file, durationSeconds, objectUrl: createObjectUrl(file) });
  }
  return { ok: true, durationSeconds, tooLong };
}

export function selectReferenceVariant(choice: 'original' | 'cleaned'): void {
  const { variants, file, pending, removeHum } = referenceStore.state;
  if (!variants || pending || variants[choice].file === file) return;
  const next = variants[choice];
  replaceState({ ...next, variants, removeHum, objectUrl: createObjectUrl(next.file) });
}

/** A different cleanup configuration must be rendered from the original recording. */
export function setReferenceRemoveHum(removeHum: boolean): void {
  const state = referenceStore.state;
  if (!state.file || state.pending || !!state.removeHum === removeHum) return;
  if (state.variants) {
    const original = state.variants.original;
    replaceState({ ...original, removeHum, objectUrl: createObjectUrl(original.file) });
  } else {
    referenceStore.setState((current) => ({ ...current, removeHum }));
  }
}

export async function cleanReference(
  load: (file: File, removeHum: boolean) => Promise<Blob>,
  signal: AbortSignal,
) {
  const { file, durationSeconds, pending, variants, removeHum = false } = referenceStore.state;
  if (!file || pending || variants) return;
  const pick = ++latestPick;
  referenceStore.setState((state) => ({ ...state, pending: true }));
  try {
    const blob = await load(file, removeHum);
    if (signal.aborted || pick !== latestPick) return;
    const wav = new File([blob], file.name.replace(/\.[^.]+$/, '') + '-cleanup.wav', {
      type: 'audio/wav',
    });
    const duration = await probeAudioDuration(wav, REF_HARD_MAX_SECONDS);
    if (signal.aborted || pick !== latestPick) return;
    if (!wav.size || !duration || duration > REF_HARD_MAX_SECONDS) throw new Error('Invalid WAV');
    const cleaned = { file: wav, durationSeconds: duration };
    replaceState({
      ...cleaned,
      removeHum,
      variants: { original: { file, durationSeconds }, cleaned },
      objectUrl: createObjectUrl(wav),
    });
  } finally {
    if (pick === latestPick && referenceStore.state.pending)
      referenceStore.setState(({ pending: _pending, ...state }) => state);
  }
}
