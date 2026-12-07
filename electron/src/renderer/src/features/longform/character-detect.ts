import { Store } from '@tanstack/store';
import { getBridge } from '@/components/bridge';
import {
  batchPassages,
  castBatches,
  mergeFound,
  splitDialogue,
  type CastBatch,
  type FoundCharacter,
  type Span,
} from './character-voices';
import type { RepairAgentId } from '../../../../preload/index.d';

/** The quotes most recently given a speaker, newest last: what the run looks like while it works. */
const RECENT = 4;

export interface Detection {
  /**
   * `paused` is a run that stopped early, by the user or by a failure, with
   * what it had found kept; `review` is a finished run waiting to be added.
   */
  status: 'idle' | 'running' | 'paused' | 'review';
  agent: RepairAgentId | null;
  /** The text this run is casting; a different text in the box makes it stale. */
  source: string;
  describeIn: string;
  spans: Span[];
  batches: CastBatch[];
  /** Batches answered so far. */
  done: number;
  /** Quote id to character name, or "Narrator". */
  speakers: Record<string, string>;
  characters: FoundCharacter[];
  recent: Array<{ id: string; name: string; text: string }>;
  startedAt: number;
  endedAt?: number;
  /** Milliseconds earlier attempts of this run spent, so the total survives a resume. */
  spent: number;
  /** Batches already answered when this attempt began, so pace counts only its own work. */
  resumedAt: number;
  error?: string;
}

const IDLE: Detection = {
  status: 'idle',
  agent: null,
  source: '',
  describeIn: '',
  spans: [],
  batches: [],
  done: 0,
  speakers: {},
  characters: [],
  recent: [],
  startedAt: 0,
  spent: 0,
  resumedAt: 0,
};

export const detection = new Store<Detection>(IDLE);

/** Bumped whenever a run is started, stopped or dropped, so a late answer from an old one is ignored. */
let generation = 0;

/** Quotes in a text, without running anything: what Detect would work through. */
export function quoteCount(text: string): number {
  return splitDialogue(text).filter((span) => span.kind === 'quote').length;
}

async function work(mine: number) {
  const bridge = getBridge();
  for (;;) {
    const state = detection.state;
    if (mine !== generation || state.status !== 'running') return;
    const batch = state.batches[state.done];
    if (!batch) {
      detection.setState((s) => ({ ...s, status: 'review', endedAt: Date.now() }));
      return;
    }
    try {
      if (!bridge || !state.agent) throw new Error('Agents need the desktop app');
      const answer = await bridge.repair.cast({
        agent: state.agent,
        describeIn: state.describeIn || undefined,
        knownCharacters: state.characters
          .slice(0, 80)
          .map(({ name, about }) => ({ name: name.slice(0, 80), ...(about ? { about } : {}) })),
        passages: batchPassages(state.spans, batch, state.speakers),
      });
      if (mine !== generation) return;
      detection.setState((s) => {
        const merged = mergeFound(s.characters, s.spans, answer);
        const text = new Map(s.spans.map((span) => [span.id, span.text]));
        const spoken = answer.speakers
          .filter(({ id }) => merged.speakers[id] !== 'Narrator')
          .map(({ id }) => ({ id, name: merged.speakers[id], text: text.get(id) ?? '' }));
        return {
          ...s,
          done: s.done + 1,
          characters: merged.characters,
          speakers: { ...s.speakers, ...merged.speakers },
          recent: [...s.recent, ...spoken].slice(-RECENT),
        };
      });
    } catch (error) {
      if (mine !== generation) return;
      detection.setState((s) => ({
        ...s,
        status: 'paused',
        endedAt: Date.now(),
        error: error instanceof Error ? error.message : String(error),
      }));
      return;
    }
  }
}

/** Starts finding who speaks in `text`. Returns false when it holds no dialogue to cast. */
export function startDetection(text: string, agent: RepairAgentId, describeIn: string): boolean {
  const spans = splitDialogue(text);
  const batches = castBatches(spans);
  if (!batches.length) return false;
  generation += 1;
  detection.setState(() => ({
    ...IDLE,
    status: 'running',
    agent,
    source: text,
    describeIn,
    spans,
    batches,
    startedAt: Date.now(),
  }));
  void work(generation);
  return true;
}

/** Carries a paused run on from the first batch it has no answer for. */
export function resumeDetection(agent?: RepairAgentId) {
  if (detection.state.status !== 'paused') return;
  generation += 1;
  detection.setState((s) => ({
    ...s,
    status: 'running',
    agent: agent ?? s.agent,
    error: undefined,
    endedAt: undefined,
    spent: s.spent + Math.max(0, (s.endedAt ?? s.startedAt) - s.startedAt),
    startedAt: Date.now(),
    resumedAt: s.done,
  }));
  void work(generation);
}

/** Stops the agent and keeps what it found, to resume, use as it is, or discard. */
export function pauseDetection() {
  if (detection.state.status !== 'running') return;
  generation += 1;
  detection.setState((s) => ({ ...s, status: 'paused', endedAt: Date.now(), error: undefined }));
  void getBridge()?.repair.stopTranslation();
}

/** Drops the run and everything it found. */
export function clearDetection() {
  const running = detection.state.status === 'running';
  generation += 1;
  detection.setState(() => IDLE);
  if (running) void getBridge()?.repair.stopTranslation();
}
