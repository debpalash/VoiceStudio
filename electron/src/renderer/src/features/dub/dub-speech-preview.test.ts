import { expect, it } from 'vitest';
import { segmentAuditionRequest, speechPreviewKey } from './dub-speech-preview';
import { dubGenerationKey } from './dub-generation-request';
import { dubSession, editDubCueText } from './dub-session';
import type { DubSession } from './dub-session';

const segment = {
  id: 'a',
  start: 1,
  end: 3,
  text: 'Hello',
  text_original: 'Hola',
  profile_id: 'voice',
};
const session = {
  jobId: 'job',
  target: 'English',
  timingStrategy: 'strict_slot',
  segments: [segment],
} as DubSession;
const base = { jobId: 'job', segment, session, index: 0, code: 'en' };

it('auditions a line with no saved take instead of asking for a missing file', () => {
  const request = segmentAuditionRequest({ ...base, saved: false });
  expect(request.synthesizes).toBe(true);
  expect(request.path).toBe('/dub/preview-segment/job');
  expect(request.init.method).toBe('POST');
  expect(JSON.parse(request.init.body as string)).toMatchObject({
    segment_id: 'a',
    text: 'Hello',
    profile_id: 'voice',
    language: 'en',
    duration: 2,
  });
});

it('reads saved takes back without synthesizing', () => {
  expect(segmentAuditionRequest({ ...base, saved: true })).toEqual({
    path: '/dub/preview/job/0?lang=en',
    init: {},
    synthesizes: false,
  });
  expect(
    segmentAuditionRequest({ ...base, saved: true, savedUrl: '/dub/speech-preview/x' }).path,
  ).toBe('/dub/speech-preview/x');
});

it('keeps audio ready when only edge whitespace changes (#4617)', () => {
  const spaced = { ...segment, text: ' Hello ' };
  const edited = { ...session, segments: [spaced] };
  expect(speechPreviewKey(spaced, edited)).toBe(speechPreviewKey(segment, session));
  expect(dubGenerationKey(edited, 'English', 'en')).toBe(
    dubGenerationKey(session, 'English', 'en'),
  );
  const changed = { ...segment, text: 'Hello there' };
  expect(speechPreviewKey(changed, session)).not.toBe(speechPreviewKey(segment, session));
  expect(dubGenerationKey({ ...session, segments: [changed] }, 'English', 'en')).not.toBe(
    dubGenerationKey(session, 'English', 'en'),
  );
});

it('keeps an imported cue current after typing an edge space (#4617)', () => {
  const source = { id: 'c1', text: 'Hello' };
  const imported = { ...segment, text_original: 'Hello', cue_source_id: 'c1', srt_source: source };
  const before = {
    ...dubSession.state,
    ...session,
    phase: 'editing',
    recovery: null,
    sourceLanguage: 'en',
    sourceLang: 'en',
    tracks: [],
    segments: [imported],
  } as unknown as DubSession;
  dubSession.setState(() => before);
  editDubCueText('a', 'Hello ');
  // The edit must land, or the key comparison below proves nothing.
  expect(dubSession.state.segments[0]).toMatchObject({ text: 'Hello ', cue_source_id: 'c1' });
  expect(dubGenerationKey(dubSession.state, 'English', 'en')).toBe(
    dubGenerationKey(before, 'English', 'en'),
  );
});


it('sends and fingerprints the edited source window in Source slice mode', () => {
  const exact = { ...session, voiceMatch: 'source_slice' } as DubSession;
  const edited = { ...segment, start: 2, end: 6 };
  const request = segmentAuditionRequest({ ...base, segment: edited, session: exact, saved: false });
  expect(JSON.parse(request.init.body as string)).toMatchObject({
    segment_id: 'a',
    voice_match: 'source_slice',
    start: 2,
    end: 6,
  });
  expect(speechPreviewKey(edited, exact)).not.toBe(speechPreviewKey(segment, exact));
});
