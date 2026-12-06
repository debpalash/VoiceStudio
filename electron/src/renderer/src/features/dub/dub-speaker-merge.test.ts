import { expect, it } from 'vitest';
import { dubSession, mergeDubSpeakers, undoDubEdit, type DubSegment } from './dub-session';

const line = (id: string, speaker: string, extra: Partial<DubSegment> = {}): DubSegment => ({
  id,
  start: 0,
  end: 1,
  text: id,
  text_original: id,
  speaker_id: speaker,
  profile_id: `auto:${speaker}`,
  ...extra,
});

// Diarization sometimes splits one voice in two; merging folds it back.
it('moves a speaker into another with that voice, as one undo step', () => {
  const prior = dubSession.state;
  try {
    const kept = line('a', 'Speaker 1', { fit_status: { status: 'fits' } });
    dubSession.setState((state) => ({
      ...state,
      jobId: 'merge',
      phase: 'editing',
      recovery: null,
      segments: [
        kept,
        line('b', 'Speaker 2', { fit_status: { status: 'fits' } }),
        line('c', 'Speaker 2', { profile_id: 'auto:Speaker 1', fit_status: { status: 'fits' } }),
      ],
    }));
    mergeDubSpeakers('Speaker 2', 'Speaker 1');
    const [a, b, c] = dubSession.state.segments;
    expect(a).toBe(kept);
    expect([b.speaker_id, b.profile_id]).toEqual(['Speaker 1', 'auto:Speaker 1']);
    // A recast line needs a new take; one already in that voice keeps its own.
    expect(b.fit_status).toBeUndefined();
    expect(c.speaker_id).toBe('Speaker 1');
    expect(c.fit_status).toEqual({ status: 'fits' });
    undoDubEdit();
    expect(dubSession.state.segments.map((item) => item.speaker_id)).toEqual([
      'Speaker 1',
      'Speaker 2',
      'Speaker 2',
    ]);
    mergeDubSpeakers('Speaker 1', 'Speaker 1');
    expect(dubSession.state.segments[0].speaker_id).toBe('Speaker 1');
  } finally {
    dubSession.setState(() => prior);
  }
});

it('moves the removed speaker out of a merged line’s parts, edited and original', () => {
  const prior = dubSession.state;
  try {
    const part = (speaker: string, textStart: number, textEnd: number) => ({
      speaker_id: speaker,
      profile_id: `auto:${speaker}`,
      textStart,
      textEnd,
    });
    const parts = [part('Speaker 1', 0, 3), part('Speaker 2', 4, 8)];
    dubSession.setState((state) => ({
      ...state,
      jobId: 'merge',
      phase: 'editing',
      recovery: null,
      segments: [
        line('a', 'Speaker 1', { merge_parts: parts, merge_parts_original: parts }),
        line('b', 'Speaker 2'),
      ],
    }));
    mergeDubSpeakers('Speaker 2', 'Speaker 1');
    const [a] = dubSession.state.segments;
    for (const list of [a.merge_parts, a.merge_parts_original])
      expect(list?.map((item) => [item.speaker_id, item.profile_id])).toEqual([
        ['Speaker 1', 'auto:Speaker 1'],
        ['Speaker 1', 'auto:Speaker 1'],
      ]);
  } finally {
    dubSession.setState(() => prior);
  }
});

it('gives merged lines the kept speaker’s Default voice, not their old one', () => {
  const prior = dubSession.state;
  try {
    const part = {
      speaker_id: 'Speaker 2',
      profile_id: 'auto:Speaker 2',
      textStart: 0,
      textEnd: 1,
    };
    dubSession.setState((state) => ({
      ...state,
      jobId: 'merge-default',
      phase: 'editing',
      recovery: null,
      segments: [
        line('a', 'Speaker 1', { profile_id: '' }),
        line('b', 'Speaker 2', { fit_status: { status: 'fits' }, merge_parts: [part] }),
      ],
    }));
    mergeDubSpeakers('Speaker 2', 'Speaker 1');
    const b = dubSession.state.segments[1];
    expect([b.speaker_id, b.profile_id]).toEqual(['Speaker 1', '']);
    expect(b.merge_parts?.[0]).toMatchObject({ speaker_id: 'Speaker 1', profile_id: '' });
    expect(b.fit_status).toBeUndefined();
  } finally {
    dubSession.setState(() => prior);
  }
});
