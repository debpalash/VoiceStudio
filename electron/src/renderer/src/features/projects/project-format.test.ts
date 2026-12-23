import { expect, it } from 'vitest';
import { projectDisplayName, projectSession, projectPayload } from './project-format';
import type { DubSession } from '../dub/dub-session';
const defaults: DubSession = {
  jobId: null,
  taskId: null,
  filename: '',
  inputType: 'video',
  phase: 'idle',
  segments: [],
  sourceLang: '',
  tracks: [],
  event: null,
  error: null,
  recovery: null,
  target: 'Spanish',
  quality: 'fast',
};
it('opens legacy projects and preserves unexposed options when saving edits', () => {
  const project = {
    id: 'project',
    name: 'Legacy',
    audio_path: '/audio.wav',
    duration: 3,
    state: {
      dubJobId: 'job',
      dubFilename: 'clip.mp4',
      dubLang: 'French',
      translateQuality: 'cinematic',
      translationInstructions: 'Preserve humor.',
      fitOptions: { allow_video_retime: false, audio_rate_cap: 1.3 },
      dubStep: 'generating',
      dubSegments: [{ id: 7, start: 0, end: 2, text: 'Bonjour', translations: { fr: 'Bonjour' } }],
      preserveBg: false,
      multiLangs: [{ lang: 'French', code: 'fr' }],
      exportTracks: { original: false },
    },
  };
  const session = projectSession(project, defaults);
  expect(session.quality).toBe('cinematic');
  expect(session.translationInstructions).toBe('Preserve humor.');
  expect(session.exportOptions).toMatchObject({ preserveBg: false, excluded: ['original'] });
  expect(session.fitOptions).toEqual({ allow_video_retime: false, audio_rate_cap: 1.3 });
  expect(session.phase).toBe('editing');
  expect(session.taskId).toBeNull();
  expect(session.segments[0]).toMatchObject({ id: '7', text_original: 'Bonjour' });
  const payload = projectPayload({ ...session, target: 'Spanish' }, ' Renamed ');
  expect(payload.state.translationInstructions).toBe('Preserve humor.');
  expect(payload).toMatchObject({
    name: 'Renamed',
    audio_path: '/audio.wav',
    duration: 3,
    state: {
      dubLangCode: 'es',
      translateQuality: 'cinematic',
      fitOptions: { allow_video_retime: false, audio_rate_cap: 1.3 },
      preserveBg: false,
      multiLangs: project.state.multiLangs,
      exportTracks: project.state.exportTracks,
    },
  });
  expect(payload.state.dubSegments[0]).toHaveProperty('translations.fr', 'Bonjour');
});
it('discards malformed segments without inventing active tasks', () => {
  const session = projectSession(
    { id: 'x', name: 'x', state: { dubSegments: [null, { start: -1, end: 3, text: 'bad' }] } },
    defaults,
  );
  expect(session.segments).toEqual([]);
  expect(session.recovery).toBeNull();
});

it('reopens audio-only legacy projects without a saved input type or filename', () => {
  const project = {
    id: 'audio',
    name: 'Audio dub',
    audio_path: '/media/interview.wav',
    state: { dubJobId: 'audio-job' },
  };
  expect(projectSession(project, defaults)).toMatchObject({
    inputType: 'audio',
    filename: '/media/interview.wav',
  });
  expect(
    projectSession({ ...project, video_path: '/media/interview.mp4' }, defaults),
  ).toMatchObject({
    inputType: 'video',
    filename: '/media/interview.mp4',
  });
});

it('saves and restores the full source duration when the last cue ends early', () => {
  const session: DubSession = {
    ...defaults,
    duration: 12,
    segments: [{ id: 'a', start: 2, end: 5, text: 'Dialogue', text_original: 'Dialogue' }],
  };
  const saved = projectPayload(session, 'Clip with a quiet ending');
  expect(saved.duration).toBe(12);
  expect(projectSession({ id: 'saved', ...saved }, defaults).duration).toBe(12);
  expect(projectPayload({ ...session, duration: undefined }, 'Legacy draft').duration).toBe(5);
});

it('round-trips published playback revisions for saved tracks', () => {
  const session = {
    ...defaults,
    tracks: ['es', 'fr'],
    publishedRevisionByLang: { es: 'spanish-mix', fr: 'french-mix', de: 'removed-mix' },
  };
  const saved = projectPayload(session, 'Two published tracks');
  expect(projectSession({ id: 'saved', ...saved }, defaults).publishedRevisionByLang).toEqual({
    es: 'spanish-mix',
    fr: 'french-mix',
  });
});

it('opens projects that only store modern export preferences', () => {
  const exportOptions = {
    preserveBg: false,
    track: 'fr',
    excluded: ['original'],
    burn: true,
    dual: true,
    karaoke: false,
  };
  const session = projectSession(
    { id: 'saved', name: 'Export setup', state: { exportOptions } },
    defaults,
  );
  expect(session.exportOptions).toMatchObject(exportOptions);
  const saved = projectPayload(session, 'Updated');
  expect(projectSession({ id: 'saved', ...saved }, defaults).exportOptions).toMatchObject(
    exportOptions,
  );
});

it.each([{ excluded: undefined }, { excluded: [] }, { excluded: ['original'] }])(
  'round-trips the MP4 exclusion preference $excluded',
  ({ excluded }) => {
    const session = { ...defaults, jobId: 'job', tracks: ['fr'], exportOptions: { excluded } };
    const saved = JSON.parse(JSON.stringify(projectPayload(session, 'Dub')));
    expect(projectSession({ ...saved, id: 'job' }, defaults).exportOptions?.excluded).toEqual(
      excluded,
    );
  },
);

it('shortens YouTube source URLs without disguising lookalike hosts or custom titles', () => {
  expect(projectDisplayName('https://www.youtube.com/watch?v=pf5tXJZM1Rw')).toBe(
    'YouTube · pf5tXJZM1Rw',
  );
  expect(projectDisplayName('https://youtu.be/pf5tXJZM1Rw')).toBe('YouTube · pf5tXJZM1Rw');
  for (const name of [
    'My edit',
    'https://notyoutube.com/watch?v=pf5tXJZM1Rw',
    'https://youtube.com/playlist?list=foo',
  ]) {
    expect(projectDisplayName(name)).toBe(name);
  }
});

it.each([true, false])(
  'restores saved speech review (%s) and uses it for generation',
  async (verifySpeech) => {
    const { dubGenerationRequest } = await import('../dub/dub-generation-request');
    const session = {
      ...defaults,
      verifySpeech,
      project: { id: 'existing', name: 'Existing', state: { verifySpeech: !verifySpeech } },
    };
    const saved = JSON.parse(JSON.stringify(projectPayload(session, 'Saved dub')));
    expect(saved.state.verifySpeech).toBe(verifySpeech);
    const reopened = projectSession(
      { id: 'saved', ...saved },
      { ...defaults, verifySpeech: !verifySpeech },
    );
    expect(reopened.verifySpeech).toBe(verifySpeech);
    const request = dubGenerationRequest(reopened, 'Spanish', 'es');
    if (verifySpeech) expect(request).toHaveProperty('verify_speech', true);
    else expect(request).not.toHaveProperty('verify_speech');
  },
);

it('keeps speech review opt-in when opening a legacy project without the setting', () => {
  const session = projectSession(
    { id: 'old', name: 'Legacy dub', state: {} },
    { ...defaults, verifySpeech: true },
  );
  expect(session.verifySpeech).toBe(false);
});
