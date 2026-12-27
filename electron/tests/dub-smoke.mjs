import { readFileSync } from 'node:fs';
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { wave } from './test-wave.mjs';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

/**
 * A 4-second 16:9 MP4 so the video transport and layout checks run in CI, not
 * only when VOICESTUDIO_TEST_VIDEO names a local file. VP9 and Opus, because
 * Playwright's Chromium has no H.264 or AAC. Without ffmpeg they are skipped.
 */
function generatedVideo() {
  const dir = mkdtempSync(join(tmpdir(), 'dub-smoke-video-'));
  const file = join(dir, 'fixture.mp4');
  try {
    execFileSync('ffmpeg', [
      '-nostdin', '-loglevel', 'error',
      '-f', 'lavfi', '-i', 'testsrc=size=640x360:rate=25:duration=4',
      '-f', 'lavfi', '-i', 'sine=duration=4',
      '-c:v', 'libvpx-vp9', '-deadline', 'realtime', '-b:v', '200k', '-c:a', 'libopus', '-shortest',
      file,
    ], { stdio: ['ignore', 'ignore', 'pipe'] });
    return readFileSync(file);
  } catch (error) {
    // Only a missing ffmpeg skips the video checks; a failed encode is a failure.
    if (error?.code !== 'ENOENT') throw error;
    console.warn('dub smoke: no ffmpeg, so the video checks are skipped');
    return null;
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}
const browser = await chromium.launch({
  ...(process.env.PLAYWRIGHT_EXECUTABLE_PATH
    ? { executablePath: process.env.PLAYWRIGHT_EXECUTABLE_PATH }
    : { channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge' }),
  headless: true,
});
try {
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
  page.setDefaultTimeout(12000);
  const startMedia = (element) => element.evaluate(async (media) => {
    let timer;
    try {
      await Promise.race([
        media.play(),
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(new Error('Media did not start playing')), 10000);
        }),
      ]);
    } finally {
      clearTimeout(timer);
    }
  });
  const settleArgosPacks = () => page.evaluate(async () => {
    const { queryClient } = await import('/src/lib/query.ts');
    while (queryClient.isFetching({ queryKey: ['argos-language-packs'] }) > 0) {
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    // Let React commit the settled query result before the DOM is read.
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });
  const seekMonitorVideo = async (video, time) => {
    await video.evaluate((media, target) => {
      media.pause();
      media.currentTime = target;
    }, time);
    await page.waitForFunction((target) => {
      const media = document.querySelector('[data-slot="dub-monitor"] video');
      return media && !media.seeking && Math.abs(media.currentTime - target) < 0.05;
    }, time);
    return video.evaluate((media) => media.currentTime);
  };
  const observedVideo = (video) => video.evaluate(async (media) => {
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    return { time: media.currentTime, paused: media.paused };
  });
  const segmentRows = page.locator('article[data-dub-row-id]');
  const editSegment = async (index) => {
    const row = segmentRows.nth(index);
    const editor = row.locator('textarea[data-segment-id]');
    if (!(await editor.count())) await row.locator('button[data-segment-id]').click();
    await editor.waitFor();
    return editor;
  };
  // The transcript's Timeline view draws the same rows to time; its blocks
  // select and seek, and their edges drag to retime a line.
  const showTranscript = async (view) => {
    const toggle = page.getByRole('button', {
      name: view === 'timeline' ? 'Timeline view' : 'List view',
      exact: true,
    });
    // An accessible name alone does not make the view discoverable visually.
    assert.equal(
      (await toggle.innerText()).trim(),
      view === 'timeline' ? 'Timeline view' : 'List view',
    );
    if ((await toggle.getAttribute('aria-pressed')) !== 'true') await toggle.click();
    assert.equal(await toggle.getAttribute('aria-pressed'), 'true');
    const timingRows = page.locator('[data-slot="dub-timing-row"]');
    if (view === 'timeline') await timingRows.first().waitFor();
    else await page.waitForFunction(() => !document.querySelector('[data-slot="dub-timing-row"]'));
  };
  const timingCue = (id) =>
    page.locator(`[data-slot="dub-timing-row"] [data-slot="timing-block"] button[data-segment-id${id === undefined ? '' : `="${id}"`}]`);
  const dragTiming = async (id, edge, pixels) => {
    const handle = page.locator(`[data-slot="dub-timing-row"][data-dub-row-id="${id}"] [data-timing-edge="${edge}"]`);
    await handle.scrollIntoViewIfNeeded();
    const box = await handle.boundingBox();
    const x = box.x + box.width / 2;
    const y = box.y + box.height / 2;
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x, y + pixels / 2);
    await page.mouse.move(x, y + pixels);
    await page.mouse.up();
  };
  const waitForSegmentText = (index, text) =>
    page.waitForFunction(
      ({ index, text }) => {
        const row = document.querySelectorAll('article[data-dub-row-id]')[index];
        const field = row?.querySelector('[data-segment-id]');
        const value = field instanceof HTMLTextAreaElement ? field.value : field?.textContent;
        return value?.trim() === text;
      },
      { index, text },
    );
  await page.addInitScript(() => {
    localStorage.setItem('voicestudio.setup.complete.v1', '1');
    localStorage.setItem('voicestudio.locale', 'en');
    localStorage.setItem('voicestudio.setup.analytics-consent.v1', JSON.stringify({ enabled: false }));
    globalThis.__dubAgentRequests = [];
    globalThis.__nativeSaveRequests = [];
    globalThis.__nativeSavedBodies = [];
    const bridge = {
      app: {
        platform: 'win32',
        version: 'test',
        onNavigate: () => () => {},
      },
      repair: {
        list: async () => [
          { id: 'codex', label: 'Codex', available: true, version: 'codex-cli test' },
        ],
        getState: async () => ({ status: 'idle', output: '', workspaceAvailable: true }),
        onEvent: () => () => {},
        translate: async (request) => {
          globalThis.__dubAgentRequests.push(request);
          return {
            agent: request.agent,
            translations: request.segments.map((segment) => ({
              id: segment.id,
              text: `Agent: ${segment.sourceText}`,
            })),
          };
        },
        stopTranslation: async () => {},
      },
      files: {
        saveAudio: async (request) => {
          const response = await fetch(request.url);
          if (!response.ok) throw new Error('Export failed');
          globalThis.__nativeSavedBodies.push(
            Array.from(new Uint8Array(await response.arrayBuffer())),
          );
          globalThis.__nativeSaveRequests.push(request);
          return { canceled: false, path: `C:\\Exports\\${request.suggestedName}` };
        },
      },
    };
    Object.defineProperty(window, 'voicestudio', {
      configurable: true,
      value: bridge,
    });
    if (sessionStorage.getItem('voicestudio.test.reset-dub') === '1') {
      localStorage.removeItem('voicestudio.dub.session.v1');
      sessionStorage.removeItem('voicestudio.test.reset-dub');
    }
    const timelineDraft = sessionStorage.getItem('voicestudio.test.timeline-draft');
    if (timelineDraft) {
      localStorage.setItem('voicestudio.dub.session.v1', timelineDraft);
      sessionStorage.removeItem('voicestudio.test.timeline-draft');
    }
  });
  const video = process.env.VOICESTUDIO_TEST_VIDEO
    ? readFileSync(process.env.VOICESTUDIO_TEST_VIDEO)
    : generatedVideo();
  const errors = [];
  const vidstackWarnings = [];
  let mediaHeadRequests = 0;
  let releaseVideo;
  let frenchPreview;
  let publishedServerTracks = {};
  let publishedLookupFails = false;
  const videoReady = new Promise((resolve) => {
    releaseVideo = resolve;
  });
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'warning' && message.text().includes('[vidstack]'))
      vidstackWarnings.push(message.text());
  });
  await page.route('**/api/setup/status', (route) =>
    route.fulfill({ json: { models_ready: true, missing: [] } }),
  );
  await page.route('**/api/models/install/status', (route) =>
    route.fulfill({ json: { jobs: [] } }),
  );
  await page.route('**/api/engines', (route) =>
    route.fulfill({
      json: {
        tts: {
          active: 'omnivoice',
          active_model: 'dub-playback-model',
          backends: [{ id: 'omnivoice', name: 'OmniVoice', available: true }],
        },
      },
    }),
  );
  await page.route('**/api/models', (route) =>
    route.fulfill({
      json: {
        target: 'local',
        models: [
          {
            repo_id: 'dub-playback-model',
            label: 'Dubbing playback model',
            role: 'tts',
            size_gb: 1,
            installed: true,
            supported: true,
          },
        ],
      },
    }),
  );
  await page.route('**/api/engines/translation', (route) =>
    route.fulfill({
      json: {
        active: 'argos',
        engines: [{ id: 'argos', display_name: 'Argos', installed: true, category: 'offline' }],
      },
    }),
  );
  const missingArgosPacks = new Set();
  await page.route('**/api/engines/translation/argos/packs/status', (route) => {
    const { target_langs, source_lang } = route.request().postDataJSON();
    const targets = target_langs.map((code) => code === 'cmn-Hans' ? 'zh' : code);
    return route.fulfill({ json: { source_lang, pairs: targets.map((target_lang) => ({
      source_lang, target_lang, installed: !missingArgosPacks.has(target_lang),
    })) } });
  });
  await page.route('**/api/glossary/fixture', (route) =>
    route.fulfill({ json: [{ source: 'VoiceStudio', target: 'VoiceStudio' }] }),
  );
  await page.route('**/api/settings/llm-skills', (route) =>
    route.fulfill({
      json: {
        skills: [
          { id: 'cinematic_translation', enabled: true, ready: false },
          { id: 'slot_fitting', enabled: true, ready: false },
        ],
      },
    }),
  );
  let rejectNoAudio = true;
  await page.route('**/api/dub/upload', (route) => {
    if (!rejectNoAudio)
      return route.fulfill({ json: { job_id: 'fixture', task_id: 'prep-fixture' } });
    rejectNoAudio = false;
    return route.fulfill({
      status: 422,
      json: {
        detail: {
          code: 'no_audio_track',
          docs_topic: 'NO_AUDIO_TRACK',
          message: 'This file has no audio track.',
          hint: 'Check that the file plays with sound.',
        },
      },
    });
  });
  await page.route('**/api/tasks/stream/prep-fixture', (route) =>
    route.fulfill({
      contentType: 'text/event-stream',
      body: 'data: {"type":"ready","duration":6}\n\n',
    }),
  );
  let failTranscription = false;
  let transcriptionCalls = 0;
  await page.route('**/api/dub/transcribe-stream/fixture*', (route) => {
    transcriptionCalls++;
    if (transcriptionCalls === 1)
      assert.equal(new URL(route.request().url()).searchParams.get('num_speakers'), '2');
    return route.fulfill({
      contentType: 'text/event-stream',
      body: failTranscription
        ? ': disconnected\n\n'
        : 'event: final\ndata: {"segments":[{"id":"1","start":0,"end":2,"text":"Hello there","speaker_id":"SPEAKER_00"},{"id":"2","start":3.004,"end":5,"text":"Second line","speaker_id":"SPEAKER_01"}],"source_lang":"en","cast_sources":{"SPEAKER_00":{},"SPEAKER_01":{}}}\n\nevent: done\ndata: {}\n\n',
    });
  });
  if (video) {
    const serveVideo = (route) => {
      const [, first, last] = /^bytes=(\d+)-(\d*)$/.exec(route.request().headers().range || '') || [];
      if (first === undefined)
        return route.fulfill({ contentType: 'video/mp4', body: video });
      const start = Number(first);
      const end = last ? Math.min(Number(last), video.length - 1) : video.length - 1;
      if (start > end)
        return route.fulfill({
          status: 416,
          headers: { 'accept-ranges': 'bytes', 'content-range': `bytes */${video.length}` },
        });
      return route.fulfill({
        status: 206,
        contentType: 'video/mp4',
        headers: { 'accept-ranges': 'bytes', 'content-range': `bytes ${start}-${end}/${video.length}` },
        body: video.subarray(start, end + 1),
      });
    };
    await page.route('**/api/dub/thumb/fixture', (route) =>
      route.fulfill({
        contentType: 'image/svg+xml',
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180"><rect width="320" height="180" fill="teal"/></svg>',
      }),
    );
    await page.route('**/api/dub/media/fixture', async (route) => {
      await videoReady;
      if (route.request().method() === 'HEAD') mediaHeadRequests++;
      return serveVideo(route);
    });
    await page.route('**/api/dub/preview-video/fixture*', async (route) => {
      if (new URL(route.request().url()).searchParams.get('lang') === 'fr') await frenchPreview;
      if (route.request().method() === 'HEAD') mediaHeadRequests++;
      return serveVideo(route);
    });
  }
  await page.route('**/api/dub/audio/fixture', (route) =>
    route.fulfill({ contentType: 'audio/wav', body: wave }),
  );
  await page.route('**/api/dub/download-audio/fixture?*', (route) =>
    route.fulfill({ contentType: 'audio/wav', body: wave }),
  );
  const translations = [];
  let fallback = false;
  await page.route('**/api/dub/translate', (route) => {
    translations.push(route.request().postDataJSON());
    return route.fulfill({
      json: {
        translated: [{ id: '1', text: 'Hola' }],
        cinematic_skipped: fallback ? 'no-llm-configured' : undefined,
      },
    });
  });
  await page.route('**/api/dub/import-srt/fixture', (route) =>
    route.fulfill({
      json: {
        segments: [
          { id: '1', start: 0.5, end: 2, text: 'Imported subtitle', profile_id: 'auto:speaker00' },
        ],
        stats: { imported: 1, skipped_malformed: 2, dropped_overlap: 0, clamped_to_duration: 0 },
      },
    }),
  );
  let urlRequest;
  await page.route('**/api/dub/ingest-url', (route) => {
    urlRequest = route.request().postDataJSON();
    return route.fulfill({ json: { job_id: 'fixture', task_id: 'prep-fixture' } });
  });
  await page.route(/\/api\/dub\/tracks\/[^/?]+\?playback=true$/, (route) =>
    route.fulfill(publishedLookupFails
      ? { status: 503, json: { detail: 'Playback metadata unavailable' } }
      : { json: { tracks: publishedServerTracks, source_voices: ['SPEAKER_00', 'SPEAKER_01'] } }),
  );
  let generation;
  let generationFailure = null;
  let generationPause = Promise.resolve();
  // Generation first shows what it will create and reuse.
  await page.route('**/api/dub/plan/fixture', (route) =>
    route.fulfill({ json: { total: 2, synthesize: 2, reuse: 0, silence: 0, forced: 0 } }),
  );
  await page.route('**/api/dub/generate/fixture', (route) => {
    generation = route.request().postDataJSON();
    return route.fulfill({ json: { task_id: 'generation-fixture' } });
  });
  await page.route('**/api/tasks/stream/generation-fixture', async (route) => {
    await generationPause;
    return route.fulfill({
      contentType: 'text/event-stream',
      body: generationFailure
        ? `data: ${JSON.stringify({ type: 'error', stage: 'generate', ...generationFailure })}\n\n`
        : 'data: {"type":"progress","current":0,"total":1}\n\ndata: {"type":"done","language_code":"es","tracks":["es"]}\n\n',
    });
  });
  await page.goto(
    new URL('/#/dub', process.env.VOICESTUDIO_UI_URL || 'http://localhost:3902').href,
  );
  // Choosing a file starts nothing: the user transcribes it, picks the spoken
  // language and speaker count, then reviews and prepares the project.
  const sourcePanel = page.locator('[data-slot="dub-source-panel"]');
  const prepareSource = async (file, { pickLanguage = false } = {}) => {
    await page.locator('input[type=file]').first().setInputFiles(file);
    await page.locator('input[type=radio][name=srt][value=false]').check();
    if (pickLanguage) {
      await page.getByRole('button', { name: /^Spoken language\b/ }).click();
      await page.getByRole('combobox', { name: 'Spoken language', exact: true }).fill('French');
      await page.getByRole('option', { name: 'French', exact: true }).click();
      await page.getByRole('spinbutton', { name: 'Speakers', exact: true }).fill('2');
    }
    for (const step of ['Continue', 'Continue', 'Review preparation', 'Prepare project'])
      await sourcePanel.getByRole('button', { name: step, exact: true }).click();
  };

  // A file without sound is a choose-another-file prompt on the file row, not a failure banner.
  await prepareSource(
    { name: 'Screen Recording.mov', mimeType: 'video/quicktime', buffer: wave },
    { pickLanguage: true },
  );
  // A rejected file keeps the selection to fix; the main pane names the problem.
  await page
    .locator('[data-slot="dub-source-status"]')
    .getByText('No audio track — choose a video or audio file with sound', { exact: true })
    .waitFor();
  assert.equal(await page.getByRole('alert').count(), 0);
  assert.equal(await page.getByRole('button', { name: 'Copy diagnostic' }).count(), 0);
  assert.equal(await page.getByText('Video dubbing studio', { exact: true }).count(), 0);
  await page
    .locator('[data-slot="dub-source-status"]')
    .getByRole('button', { name: 'Change file', exact: true })
    .waitFor();

  await prepareSource(
    video
      ? { name: 'sample.mp4', mimeType: 'video/mp4', buffer: video }
      : { name: 'sample.wav', mimeType: 'audio/wav', buffer: wave },
  );
  await segmentRows.first().waitFor();
  // The translator picker names the chosen translator beside the Translate
  // button; its drop-up lists every translator with its typical accuracy.
  const translate = page.locator('[data-slot="translate-with-agent"]');
  await translate.waitFor();
  assert.equal((await translate.innerText()).replace(/\s+/g, ' ').trim(), 'Translate');
  assert.equal(await translate.isEnabled(), true);
  const picker = page.locator('[data-slot="translator-picker"]');
  // A narrow transcript pane shows the picker as its icon and accuracy dot; its name says the rest.
  assert.equal(
    await picker.getAttribute('aria-label'),
    'Translator, Argos: Basic, about 65% accurate',
  );
  await picker.click();
  await page.getByRole('menuitemradio', { name: /^Codex: Best/ }).waitFor();
  const argosItem = page.getByRole('menuitemradio', { name: /^Argos: Basic/ });
  assert.equal(await argosItem.getAttribute('aria-checked'), 'true');
  if (process.env.VOICESTUDIO_TRANSLATOR_SCREENSHOT) {
    await page.waitForTimeout(400);
    await page.screenshot({ path: process.env.VOICESTUDIO_TRANSLATOR_SCREENSHOT });
  }
  await page.keyboard.press('Escape');
  let script = await editSegment(0);
  if (video) {
    const player = page.locator('video[poster*="/dub/thumb/fixture"]');
    await player.waitFor({ state: 'visible' });
    assert.equal(await player.evaluate((media) => media.controls), true);
    releaseVideo();
    await startMedia(player);
    await page.waitForFunction(() => document.querySelector('video')?.currentTime > 0.1);
    await player.evaluate((media) => media.pause());
    // The preview mode is a switch in the Export button's dropdown.
    const exportButton = page
      .locator('[data-slot="dub-monitor"]')
      .getByRole('button', { name: 'Export', exact: true });
    await exportButton.click();
    const audioOnly = page.getByRole('switch', { name: 'Audio only', exact: true });
    await audioOnly.click();
    await page.locator('audio[src*="/dub/audio/fixture"]').waitFor();
    await audioOnly.click();
    await player.waitFor({ state: 'visible' });
    await page.keyboard.press('Escape');
    await page.locator('[data-slot="dub-export-popover"]').waitFor({ state: 'hidden' });
    // A narrow editor beside the open sidebar: the picture spans the frame's
    // width rather than a fixed height that pillarboxes it, and Translate stays
    // whole at the end of the transcript's toolbar.
    await page.setViewportSize({ width: 956, height: 1430 });
    await page.getByRole('button', { name: /project setup/i }).first().click();
    await page.waitForFunction(() => {
      const layout = document.querySelector('.dub-workspace-layout');
      const video = layout?.querySelector('[data-slot="dub-monitor-picture"] video');
      const pane = document.querySelector('.dub-script-pane');
      const agent = pane?.querySelector('[data-slot="dub-translate-float"] [data-slot="translate-with-agent"]');
      if (!layout || !video || !pane || !agent) return false;
      const width = layout.getBoundingClientRect().width;
      const height = video.getBoundingClientRect().height;
      const box = agent.getBoundingClientRect();
      const frame = pane.getBoundingClientRect();
      return (
        Math.abs(height - Math.min(width * 0.5625, layout.parentElement.clientHeight * 0.4)) <= 2 &&
        box.right <= frame.right && box.bottom <= frame.bottom && box.bottom > frame.bottom - 64
      );
    });
    // Below 64rem the editor keeps its own grid. With setup closed the picture
    // sits beside the script behind a divider, and a tall editor stacks them.
    await page.getByRole('button', { name: /project setup/i }).first().click();
    await page.setViewportSize({ width: 1000, height: 2000 });
    await page.waitForFunction(() => {
      const layout = document.querySelector('.dub-workspace-layout[data-split]');
      const monitor = layout?.querySelector(':scope > [data-slot="dub-monitor"]');
      const picture = monitor?.querySelector('[data-slot="dub-monitor-picture"]');
      const script = layout?.querySelector('.dub-script-pane');
      if (!layout || !monitor || !picture || !script) return false;
      const box = (node) => node.getBoundingClientRect();
      const editor = box(layout);
      return (
        Math.abs(box(monitor).width - editor.width) <= 1 &&
        box(script).top >= box(monitor).bottom - 1 &&
        box(picture).height <= editor.width * 0.5625 + 1 &&
        box(script).height > box(picture).height &&
        getComputedStyle(layout.querySelector('.dub-monitor-divider')).display === 'none'
      );
    });
    if (process.env.VOICESTUDIO_TALL_SCREENSHOT)
      await page.screenshot({ path: process.env.VOICESTUDIO_TALL_SCREENSHOT });
    await page.setViewportSize({ width: 1000, height: 700 });
    const resizePreview = page.locator('.dub-monitor-divider');
    await resizePreview.waitFor({ state: 'visible' });
    // Read the default once the resized layout has settled.
    let responsiveWidth = await resizePreview.getAttribute('aria-valuenow');
    for (let settled = 0; settled < 3; ) {
      await page.waitForTimeout(150);
      const now = await resizePreview.getAttribute('aria-valuenow');
      settled = now === responsiveWidth ? settled + 1 : 0;
      responsiveWidth = now;
    }
    // The press returns before the new width is on screen.
    const widthIs = (same) =>
      page.waitForFunction(
        ({ width, same }) => {
          const now = document.querySelector('.dub-monitor-divider')?.getAttribute('aria-valuenow');
          return now != null && (now === width) === same;
        },
        { width: responsiveWidth, same },
      );
    await resizePreview.press('ArrowRight');
    await widthIs(false);
    await resizePreview.press('Home');
    await widthIs(true);
    assert.equal(await page.evaluate(() => localStorage.getItem('voicestudio.dub.monitorWidth')), null);
    // A wide window docks the workspace: setup, cast, picture, script and review
    // are panels, and the picture fills whatever height its panel has.
    await page.getByRole('button', { name: /project setup/i }).first().click();
    await page.setViewportSize({ width: 1400, height: 600 });
    const slot = (id) => page.locator(`[data-dock-slot="${id}"]`);
    await page.getByRole('button', { name: 'Layout', exact: true }).click();
    await page.getByRole('menuitemcheckbox', { name: 'Review' }).click();
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => {
      const picture = document.querySelector('[data-dock-panel="preview"] [data-slot="dub-monitor-picture"]');
      const video = picture?.querySelector('video');
      return ['setup', 'cast', 'preview', 'transcript', 'review'].every((id) =>
        document.querySelector(`[data-dock-slot="${id}"]`)) &&
        picture && video && picture.clientHeight > 102 &&
        Math.abs(video.getBoundingClientRect().height - picture.clientHeight) <= 1;
    });
    await page.setViewportSize({ width: 1400, height: 900 });
    const box = async (id) => slot(id).boundingBox();
    // A wide video starts with its picture across the top and the script below,
    // the cast above setup and Review down the right.
    await page.waitForFunction(() => {
      const at = (id) => document.querySelector(`[data-dock-slot="${id}"]`)?.getBoundingClientRect();
      return at('setup').right <= at('preview').left + 8 && at('preview').bottom <= at('transcript').top + 8 &&
        at('setup').top >= at('cast').bottom - 8 && at('review').left >= at('transcript').right - 8;
    });
    // Review lists what is left: a chosen line opens in the transcript.
    const review = page.locator('[data-dock-panel="review"] [data-slot="dub-review"]');
    await review.locator('[data-review-filter="unchecked"]').click();
    await review.locator('[data-review-line]').nth(1).click();
    await page.locator('[data-dock-panel="transcript"] [aria-current="true"]').first().waitFor();
    // The cast is a panel of its own, so setup no longer has a Cast tab.
    assert.equal(await page.locator('[data-dock-panel="setup"] [data-slot="dub-cast"]').count(), 0);
    await page.locator('[data-dock-panel="cast"] [data-slot="dub-cast"]').waitFor();
    // The guide stays at the top of setup while the panes scroll underneath it.
    const guideTop = await page.evaluate(() => {
      const guide = document.querySelector('[data-dock-panel="setup"] [data-slot="dub-guide"]');
      const scroller = guide.parentElement;
      // Inside the inspector, so its own sticky tab bar stays in play too.
      const spacer = (scroller.querySelector('[data-slot="dub-inspector"]') ?? scroller).appendChild(document.createElement('div'));
      spacer.style.cssText = 'flex: none; height: 2000px';
      scroller.scrollTop = 600;
      const top = guide.getBoundingClientRect().top - scroller.getBoundingClientRect().top;
      const scrolled = scroller.scrollTop > 0;
      // The setup tabs stick under the guide instead of covering it.
      const tabs = scroller.querySelector('[role="tablist"]')?.getBoundingClientRect();
      const tabsClear = !tabs || tabs.top >= guide.getBoundingClientRect().bottom - 1;
      spacer.remove();
      scroller.scrollTop = 0;
      return { top, scrolled, tabsClear };
    });
    assert.ok(guideTop.scrolled && Math.abs(guideTop.top) <= 1, `the guide stays on top (${guideTop.top})`);
    assert.ok(guideTop.tabsClear, 'the setup tabs stick below the guide, not over it');
    // A gutter resizes the panels on each side, from the keyboard too.
    const before = await box('review');
    const gutter = slot('review').locator('xpath=../preceding-sibling::*[@data-slot="dock-gutter"][1]');
    await gutter.focus();
    await gutter.press('ArrowLeft');
    assert(Math.abs((await box('review')).width - (before.width + 16)) <= 3, 'the gutter steps the panels');
    // Dragging a panel by its header onto another panel's left edge puts it there.
    // The toolbar's own padding is header, not a control.
    const grab = await page.locator('[data-slot="dub-transcript-toolbar"]').boundingBox();
    const preview = await box('preview');
    await page.mouse.move(grab.x + 3, grab.y + grab.height / 2);
    await page.mouse.down();
    await page.mouse.move(grab.x + 40, grab.y + 40, { steps: 4 });
    await page.mouse.move(preview.x + preview.width * 0.08, preview.y + preview.height / 2, { steps: 6 });
    await page.locator('[data-slot="dock-drop-zone"][data-drop="left"]').waitFor();
    await page.mouse.up();
    await page.waitForFunction(() => {
      const at = (id) => document.querySelector(`[data-dock-slot="${id}"]`)?.getBoundingClientRect();
      return at('transcript') && at('preview') && at('transcript').right <= at('preview').left + 8;
    });
    // The video kept playing state and its element: panels move, never remount.
    await page.locator('[data-dock-panel="preview"] video').waitFor();
    // Its centre trades places; Alt+Shift+Arrow moves a panel from the keyboard.
    const reviewBox = await box('review');
    const setupGrab = await page.locator('[data-dock-panel="setup"] [data-dock-handle] [role="status"]').boundingBox();
    await page.mouse.move(setupGrab.x + 4, setupGrab.y + setupGrab.height / 2);
    await page.mouse.down();
    await page.mouse.move(reviewBox.x + reviewBox.width / 2, reviewBox.y + reviewBox.height / 2, { steps: 8 });
    await page.locator('[data-slot="dock-drop-zone"][data-drop="center"]').waitFor();
    await page.mouse.up();
    await page.waitForFunction(() => {
      const at = (id) => document.querySelector(`[data-dock-slot="${id}"]`)?.getBoundingClientRect();
      return at('review').right <= at('transcript').left + 8 && at('setup').left >= at('preview').right - 8;
    });
    await page.locator('[data-slot="dub-live-preview-toggle"]').focus();
    await page.keyboard.press('Alt+Shift+ArrowDown');
    await page.waitForFunction(() => {
      const at = (id) => document.querySelector(`[data-dock-slot="${id}"]`)?.getBoundingClientRect();
      const root = document.querySelector('[data-slot="dock-layout"]').getBoundingClientRect();
      return Math.abs(at('transcript').bottom - root.bottom) <= 2 && Math.abs(at('transcript').width - root.width) <= 2;
    });
    assert.ok(await page.evaluate(() => localStorage.getItem('voicestudio.dub-dock.v1')));
    // The title bar's Layout menu holds every arrangement: Script first puts the
    // script in the middle with the picture over Review on the right.
    const layoutMenu = page.getByRole('button', { name: 'Layout', exact: true });
    await layoutMenu.click();
    await page.getByRole('menuitemradio', { name: 'Script first', exact: true }).click();
    await page.waitForFunction(() => {
      const at = (id) => document.querySelector(`[data-dock-slot="${id}"]`)?.getBoundingClientRect();
      return at('setup').right <= at('transcript').left + 8 && at('transcript').right <= at('preview').left + 8 &&
        at('preview').bottom <= at('review').top + 8;
    });
    assert.equal(await page.evaluate(() => localStorage.getItem('voicestudio.dub-dock.preset')), 'script');
    await layoutMenu.click();
    if (process.env.VOICESTUDIO_DOCK_SCREENSHOT) {
      await page.locator('[data-slot="dub-layout-menu"]').waitFor();
      await page.waitForTimeout(300);
      await page.screenshot({ path: process.env.VOICESTUDIO_DOCK_SCREENSHOT });
    }
    // Match the video returns the wide video's arrangement and forgets the choice.
    await page.getByRole('menuitemradio', { name: 'Match the video', exact: true }).click();
    await page.waitForFunction(() => {
      const at = (id) => document.querySelector(`[data-dock-slot="${id}"]`)?.getBoundingClientRect();
      return at('setup').right <= at('preview').left + 8 && at('preview').bottom <= at('transcript').top + 8 &&
        at('review').left >= at('transcript').right - 8;
    });
    assert.equal(await page.evaluate(() => localStorage.getItem('voicestudio.dub-dock.v1')), null);
    assert.equal(await page.evaluate(() => localStorage.getItem('voicestudio.dub-dock.preset')), null);
    // Full screen: Translate floats whole in the transcript's bottom-right corner.
    await page.setViewportSize({ width: 2560, height: 1440 });
    await page.waitForFunction(() => {
      const pane = document.querySelector('.dub-script-pane');
      const agent = pane?.querySelector('[data-slot="translate-with-agent"]');
      if (!agent) return false;
      const box = agent.getBoundingClientRect();
      const frame = pane.getBoundingClientRect();
      return box.right <= frame.right - 4 && box.right > frame.right - 64 && box.bottom > frame.bottom - 64;
    });
    if (process.env.VOICESTUDIO_WIDE_SCREENSHOT)
      await page.screenshot({ path: process.env.VOICESTUDIO_WIDE_SCREENSHOT });
    await page.setViewportSize({ width: 1400, height: 900 });
  }
  script = await editSegment(0);
  assert.equal(await script.inputValue(), 'Hello there');
  await script.press('Escape');
  await page.waitForFunction(() =>
    document.activeElement?.matches('button[data-segment-id="1"]'),
  );
  await editSegment(1);
  // The Timeline view: a block per line, the speaker named where it changes,
  // and the silence between lines drawn to scale.
  await showTranscript('timeline');
  assert.equal(await timingCue().count(), 2);
  assert.equal(await page.locator('[data-slot="timing-gap"]').count() >= 1, true);
  const blockHeights = await page.locator('[data-slot="timing-block"]').evaluateAll((blocks) =>
    blocks.map((block) => block.getBoundingClientRect().height));
  assert(blockHeights.every((height) => height >= 29), `blocks keep a readable height (${blockHeights})`);
  // Dragging a line's top edge 7px later (half a second at 14px a second) retimes its start.
  await dragTiming(await segmentRows.first().getAttribute('data-dub-row-id'), 'start', 7);
  await page.waitForFunction(async () => {
    const { dubSession } = await import('/src/features/dub/dub-session.ts');
    return Math.abs(dubSession.state.segments[0].start - 0.5) < 0.001;
  });
  await showTranscript('list');
  await segmentRows.first().locator('[data-segment-options-trigger]').click();
  assert.equal(
    await segmentRows.first().getByRole('spinbutton', { name: 'Start', exact: true }).inputValue(),
    '0.50',
  );
  await segmentRows.first().locator('[data-segment-options-trigger]').click();
  await segmentRows.nth(1).locator('[data-segment-options-trigger]').click();
  const secondStart = segmentRows.nth(1).getByRole('spinbutton', { name: 'Start', exact: true });
  // 3.004 shows as 3.00; tabbing through the untouched field must not commit
  // that rounding, so Undo still reverts the nudge above.
  await secondStart.focus();
  await secondStart.dispatchEvent('keydown', { key: 'Enter', isComposing: true });
  assert.equal(await secondStart.evaluate((field) => document.activeElement === field), true);
  await secondStart.press('Tab');
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await segmentRows.first().locator('[data-segment-options-trigger]').click();
  assert.equal(
    await segmentRows.first().getByRole('spinbutton', { name: 'Start', exact: true }).inputValue(),
    '0.00',
  );
  await segmentRows.first().locator('[data-segment-options-trigger]').click();
  await page.getByRole('button', { name: 'Redo', exact: true }).click();
  await segmentRows.nth(1).locator('[data-segment-options-trigger]').click();
  await secondStart.fill('1.9');
  const startBeforeCommit = await page.evaluate(async () => {
    const { dubSession } = await import('/src/features/dub/dub-session.ts');
    return dubSession.state.segments[1].start;
  });
  // Composing Enter must neither move focus nor commit the dirty value.
  await secondStart.dispatchEvent('keydown', { key: 'Enter', isComposing: true });
  assert.equal(await secondStart.evaluate((field) => document.activeElement === field), true);
  assert.equal(
    await page.evaluate(async () => {
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      return dubSession.state.segments[1].start;
    }),
    startBeforeCommit,
  );
  await secondStart.press('Tab');
  assert.equal(await secondStart.inputValue(), '2.00');
  // Touching lines are not an overlap: the Timeline view draws no warning between them.
  await showTranscript('timeline');
  assert.equal(await page.locator('[data-slot="timing-overlap"]').count(), 0);
  await showTranscript('list');
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await segmentRows.nth(1).locator('[data-segment-options-trigger]').click();
  await segmentRows.first().getByRole('button', { name: 'More actions', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Insert line below', exact: true }).click();
  assert.equal(await segmentRows.count(), 3);
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  assert.equal(await segmentRows.count(), 2);
  await page.getByRole('button', { name: 'Redo', exact: true }).click();
  assert.equal(await segmentRows.count(), 3);
  await segmentRows.first().locator('[data-segment-options-trigger]').click();
  await segmentRows
    .first()
    .getByRole('spinbutton', { name: 'Start', exact: true })
    .press('Control+z');
  assert.equal(await segmentRows.count(), 3);
  await segmentRows.first().locator('[data-segment-options-trigger]').click();
  await segmentRows.nth(1).getByRole('button', { name: 'Delete', exact: true }).click();
  assert.equal(await segmentRows.count(), 2);
  await segmentRows.first().getByRole('button', { name: 'More actions', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Merge with next', exact: true }).click();
  assert.equal(await segmentRows.count(), 1);
  script = await editSegment(0);
  assert.equal(await script.inputValue(), 'Hello there Second line');
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  script = await editSegment(0);
  await script.evaluate((element) => {
    element.focus();
    element.setSelectionRange(5, 5);
  });
  await segmentRows.first().getByRole('button', { name: 'More actions', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Split at cursor', exact: true }).click();
  assert.equal(await segmentRows.count(), 3);
  assert.equal(await (await editSegment(0)).inputValue(), 'Hello');
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  assert.equal(await segmentRows.count(), 2);
  // Replacing the subtitles lives in the inspector's Source pane.
  await page.getByRole('tab', { name: 'Source', exact: true }).click();
  await sourcePanel.locator('[data-slot="dub-source-tools"] summary').click();
  const originalSrt = sourcePanel.getByLabel('Original SRT', { exact: true });
  const translatedSrt = sourcePanel.getByLabel('Translated SRT', { exact: true });
  await originalSrt.waitFor({ state: 'visible' });
  await translatedSrt.waitFor({ state: 'visible' });
  assert.equal(await originalSrt.count(), 1);
  assert.equal(await translatedSrt.count(), 1);
  await originalSrt.setInputFiles({
    name: 'captions.srt',
    mimeType: 'application/x-subrip',
    buffer: Buffer.from('1\n00:00:00,500 --> 00:00:02,000\nImported subtitle'),
  });
  // The chosen field establishes the role, without replacing anything until confirmation.
  assert.equal(await sourcePanel.locator('input[type=radio][name=srtLanguage]').count(), 0);
  await waitForSegmentText(0, 'Hello there');
  for (const step of ['Continue', 'Review preparation', 'Prepare project'])
    await sourcePanel.getByRole('button', { name: step, exact: true }).click();
  await waitForSegmentText(0, 'Imported subtitle');
  await page.getByText('2 skipped (malformed)', { exact: true }).waitFor();
  // The translator picker chooses; choosing starts nothing. The engine's
  // style choices sit in the same drop-up.
  const translatorMenu = () => page.locator('[data-slot="translator-picker"]').click();
  const chooseTranslator = async (name) => {
    await translatorMenu();
    await page.getByRole('menuitemradio', { name }).click();
  };
  const chooseStyle = async (name) => {
    await translatorMenu();
    await page.getByRole('menuitemradio', { name, exact: true }).click();
    await page.keyboard.press('Escape');
  };
  // The translator and quality choices sit open in the inspector's Text pane.
  await page.getByRole('tab', { name: 'Dub into', exact: true }).click();
  await chooseTranslator(/Codex/);
  await page.getByRole('button', { name: 'Translate, Codex', exact: true }).click();
  await waitForSegmentText(0, 'Agent: Imported subtitle');
  const agentRequest = await page.evaluate(() => globalThis.__dubAgentRequests.at(-1));
  assert.equal(agentRequest.agent, 'codex');
  assert.equal(agentRequest.purpose, 'translate');
  // The user picked French under Spoken language before transcribing, and a
  // deliberate choice wins over the transcript's detected 'en' (#3442).
  assert.equal(agentRequest.sourceLanguage, 'fr');
  assert.equal(agentRequest.targetLanguage, 'Spanish');
  assert.deepEqual(agentRequest.glossary, [{ source: 'VoiceStudio', target: 'VoiceStudio' }]);
  assert.deepEqual(agentRequest.segments, [
    {
      id: '1',
      sourceText: 'Imported subtitle',
      start: 0.5,
      end: 2,
    },
  ]);
  assert.equal(generation, undefined, 'translation must remain reviewable before generation');
  await chooseTranslator(/^Argos\b/);
  await chooseStyle('Cinematic');
  // Every line already has a translation, so the same button now retranslates.
  await page.getByRole('button', { name: /^Translate all again\b/ }).click();
  await waitForSegmentText(0, 'Hola');
  assert.equal(translations[0].quality, 'cinematic');
  await page.getByRole('tab', { name: 'Timing', exact: true }).click();
  await page.getByRole('button', { name: 'Stretch Video', exact: true }).click();
  // Voice match is one of Timing's folded options.
  const consistent = page.getByRole('button', { name: 'Consistent', exact: true });
  await page.locator('[data-slot="dub-more"]:has(button[aria-label="Consistent"]) > summary').click();
  await consistent.click();
  await page.getByRole('tab', { name: 'Voice controls', exact: true }).click();
  await page.getByRole('slider', { name: 'Steps', exact: true }).press('End');
  await page.getByRole('slider', { name: 'CFG', exact: true }).press('Home');
  await page.getByRole('slider', { name: 'Speed', exact: true }).press('Home');
  await page.getByRole('textbox', { name: 'Voice style', exact: true }).fill('calm narrator');
  await page.locator('[data-segment-options-trigger]').first().click();
  const gain = page.getByRole('spinbutton', { name: 'Volume', exact: true });
  await gain.clear();
  assert.equal(await gain.inputValue(), '');
  await gain.press('Tab');
  assert.equal(await gain.inputValue(), '1');
  await gain.fill('0');
  await page.getByRole('spinbutton', { name: 'Speed', exact: true }).fill('1.2');
  await page.getByRole('textbox', { name: 'Direction', exact: true }).fill('whispered');
  script = await editSegment(0);
  await script.fill('Hola mundo');
  await page.waitForTimeout(300);
  await page.reload();
  script = await editSegment(0);
  assert.equal(await script.inputValue(), 'Hola mundo');
  // The quality choice survives a reload.
  await translatorMenu();
  assert.equal(
    await page
      .getByRole('menuitemradio', { name: 'Cinematic', exact: true })
      .getAttribute('aria-checked'),
    'true',
  );
  await page.keyboard.press('Escape');
  await page.getByRole('tab', { name: 'Timing', exact: true }).click();
  assert.equal(
    await page
      .getByRole('button', { name: 'Stretch Video', exact: true })
      .getAttribute('aria-pressed'),
    'true',
  );
  assert.equal(
    await page
      .getByRole('button', { name: 'Consistent', exact: true })
      .getAttribute('aria-pressed'),
    'true',
  );
  fallback = true;
  await page.getByRole('tab', { name: 'Dub into', exact: true }).click();
  await chooseStyle('Autofit');
  await page.getByRole('button', { name: /^Translate all again\b/ }).click();
  await translatorMenu();
  await page
    .getByRole('menuitemradio', { name: 'Fast', exact: true })
    .and(page.locator('[aria-checked="true"]'))
    .waitFor();
  await page.keyboard.press('Escape');
  assert.equal(translations[1].quality, 'autofit');
  await page
    .getByText('This quality needs an LLM provider. Configure one in LLM Providers to continue.', {
      exact: true,
    })
    .waitFor();
  assert.match(
    await page.getByRole('status').getByRole('link').getAttribute('href'),
    /\/settings\/models\/llm$/,
  );
  const switchProject = page.getByRole('button', { name: 'Switch project', exact: true });
  let finishGeneration;
  generationPause = new Promise((resolve) => { finishGeneration = resolve; });
  try {
    await Promise.all([
      page.waitForRequest((request) => request.url().endsWith('/api/tasks/stream/generation-fixture')),
      page.getByRole('button', { name: 'Generate dubbing · 2 new clips', exact: true }).click(),
    ]);
    await page.waitForFunction(async () => {
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      return dubSession.state.phase === 'generating';
    });
    await switchProject.click();
    assert.equal(await switchProject.getAttribute('aria-expanded'), 'true');
  } finally {
    finishGeneration();
  }
  const monitor = page.locator('[data-slot="dub-monitor"]');
  const dubbedPreview = monitor.getByRole('button', { name: 'Spanish', exact: true });
  await dubbedPreview.waitFor();
  assert.equal(await switchProject.getAttribute('aria-expanded'), 'true');
  await switchProject.click();
  if (video) {
    await monitor.getByRole('button', { name: 'Original', exact: true }).click();
    await page.waitForFunction(() => document.querySelector('video')?.currentSrc.includes('/media/fixture') && document.querySelector('video').readyState >= 2);
    await page.evaluate(async () => {
      const media = document.querySelector('video');
      if (!media) throw new Error('missing Dubbing preview video');
      media.currentTime = 0.75;
      await media.play();
    });
    await page.evaluate(() => {
      globalThis.__firstDubbedPosition = undefined;
      const capture = (event) => {
        if (!event.target.currentSrc?.includes('/preview-video/fixture')) return;
        document.removeEventListener('playing', capture, true);
        globalThis.__firstDubbedPosition = event.target.currentTime;
      };
      document.addEventListener('playing', capture, true);
    });
    await dubbedPreview.evaluate((button) => button.addEventListener('click', () => {
      globalThis.__outgoingDubPosition = document.querySelector('video').currentTime;
    }, { capture: true, once: true }));
    await dubbedPreview.click();
    await page.waitForFunction(() => globalThis.__firstDubbedPosition !== undefined);
    const start = await page.evaluate(() => globalThis.__firstDubbedPosition);
    const outgoing = await page.evaluate(() => globalThis.__outgoingDubPosition);
    assert.ok(Math.abs(start - outgoing) < 0.3, `Dubbed video started at ${start} after leaving ${outgoing}`);
    await page.waitForFunction((position) => {
      const media = document.querySelector('video');
      return media && !media.paused && media.currentTime > position + 0.1;
    }, start);
    await page.evaluate(() => {
      globalThis.__originalScrubStart = undefined;
      const original = (event) => event.target.currentSrc?.includes('/dub/media/fixture');
      const capture = (event) => {
        if (!original(event)) return;
        document.removeEventListener('playing', capture, true);
        globalThis.__originalScrubStart = event.target.currentTime;
      };
      const scrub = (event) => {
        if (!original(event)) return;
        document.removeEventListener('loadedmetadata', scrub, true);
        event.target.currentTime = 0.2;
      };
      document.addEventListener('loadedmetadata', scrub, true);
      document.addEventListener('playing', capture, true);
    });
    await monitor.getByRole('button', { name: 'Original', exact: true }).click();
    await page.waitForFunction(() => globalThis.__originalScrubStart !== undefined);
    const scrubbed = await page.evaluate(() => globalThis.__originalScrubStart);
    assert.ok(scrubbed < 0.5 && scrubbed >= 0.15, `Original video resumed at ${scrubbed} after scrubbing`);
    await dubbedPreview.click();
  }
  assert.equal(generation.segments[0].text, 'Hola');
  assert.equal(generation.segments[0].gain, 0);
  assert.equal(generation.segments[0].speed, 1.2);
  assert.equal(generation.segments[0].direction, 'whispered');
  assert.equal(generation.segments[0].profile_id, 'auto:speaker00');
  assert.equal(generation.language_code, 'es');
  assert.equal(generation.timing_strategy, 'stretch_video');
  assert.equal(generation.voice_match, 'consistent');
  assert.equal(generation.num_step, 64);
  assert.equal(generation.guidance_scale, 0);
  assert.equal(generation.speed, 0.5);
  assert.equal(generation.instruct, 'calm narrator');
  // Playing a saved dub does not need a synthesis engine. Generating new dubs does.
  const savedEngines = await page.evaluate(async () => {
    const { queryClient, queryKeys } = await import('/src/lib/query.ts');
    const { setDubMultiTargets } = await import('/src/features/dub/dub-session.ts');
    const engines = queryClient.getQueryData(queryKeys.engines);
    queryClient.setQueryData(queryKeys.engines, { tts: { active: null, backends: [] } });
    setDubMultiTargets([{ lang: 'French', code: 'fr' }]);
    return engines;
  });
  // Docked, Project setup is a panel; narrower windows open it from the title bar.
  const setup = page.getByRole('button', { name: 'Project setup', exact: true });
  if ((await setup.count()) && (await setup.getAttribute('aria-expanded')) !== 'true') await setup.click();
  assert.equal(await page.getByRole('button', { name: 'Generate 2 dubs' }).isDisabled(), true);
  assert.equal(await page.getByRole('navigation', { name: 'Project guide' })
    .getByRole('button', { name: /^Generate audio\b/ }).isDisabled(), true);
  assert.equal(await dubbedPreview.isEnabled(), true);
  const liveToggle = page.locator('[data-slot="dub-live-preview-toggle"]');
  const cueHeadphones = segmentRows.first().getByRole('button', { name: 'Live preview', exact: true });
  const savedTakeUrl = /\/api\/dub\/preview\/fixture\/0\?lang=es$/;
  const serveSavedTake = (route) => route.fulfill({ contentType: 'audio/wav', body: wave });
  await page.route(savedTakeUrl, serveSavedTake);
  try {
    await liveToggle.click();
    await Promise.all([
      page.waitForResponse((response) => savedTakeUrl.test(response.url()) && response.ok()),
      cueHeadphones.click(),
    ]);
    const editLanguage = page.locator('[data-slot="dub-transcript-toolbar"]')
      .getByRole('button', { name: /^Dub into\b/ });
    await editLanguage.click();
    await page.getByRole('option', { name: 'French', exact: true }).click();
    assert.equal(await cueHeadphones.isDisabled(), true);
    assert.ok(await cueHeadphones.getAttribute('aria-describedby'));
    await editLanguage.click();
    await page.getByRole('option', { name: 'Spanish', exact: true }).click();
    await liveToggle.click();
  } finally {
    await page.unroute(savedTakeUrl, serveSavedTake);
  }
  await dubbedPreview.click();
  const rendered = monitor.locator(video ? 'video' : 'audio');
  await startMedia(rendered);
  const playbackUrl = new URL(await rendered.evaluate((media) => media.currentSrc));
  assert.equal(playbackUrl.searchParams.get('lang'), 'es');
  assert.equal(playbackUrl.searchParams.get('v'), 'generation-fixture');
  assert.match(playbackUrl.pathname, /\/dub\/(preview-video|download-audio)\/fixture$/);
  await rendered.evaluate((media) => media.pause());
  await page.evaluate(async (engines) => {
    const { queryClient, queryKeys } = await import('/src/lib/query.ts');
    const { setDubMultiTargets } = await import('/src/features/dub/dub-session.ts');
    setDubMultiTargets([]);
    queryClient.setQueryData(queryKeys.engines, engines);
  }, savedEngines);

  const priorBatch = await page.evaluate(async () => {
    const { dubSession } = await import('/src/features/dub/dub-session.ts');
    const { multiTargets, segments, sourceLanguage, sourceLang, subtitleTargetLang } = dubSession.state;
    dubSession.setState((state) => ({
      ...state,
      multiTargets: [{ lang: 'French', code: 'fr' }],
      sourceLanguage: 'en', sourceLang: 'en', subtitleTargetLang: undefined,
      segments: segments.map((cue, index) => ({
        ...cue,
        text: index ? 'Hola' : '',
        text_original: 'Source speech',
        translations: { es: index ? 'Hola' : '', fr: 'Bonjour' },
        silentTranslationLanguages: index ? undefined : ['es'],
      })),
    }));
    return { multiTargets, segments, sourceLanguage, sourceLang, subtitleTargetLang };
  });
  const batch = page.getByRole('button', { name: 'Generate 2 dubs', exact: true });
  try {
    await segmentRows.first().getByRole('button', { name: 'Script 1', exact: true }).waitFor();
    assert.equal(await batch.isEnabled(), true);
    missingArgosPacks.add('es');
    missingArgosPacks.add('zh');
    await page.evaluate(async () => {
      const { queryClient } = await import('/src/lib/query.ts');
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      dubSession.setState((state) => ({
        ...state,
        segments: state.segments.map((cue) => ({
          ...cue, text: 'Hola', translations: { es: 'Hola' }, silentTranslationLanguages: undefined,
        })),
      }));
      await queryClient.invalidateQueries({ queryKey: ['argos-language-packs'] });
    });
    await page.waitForFunction(() =>
      [...document.querySelectorAll('button')].some((button) =>
        !button.disabled && button.textContent?.trim() === 'Generate 2 dubs'));
    assert.equal(await batch.isEnabled(), true, 'a completed language needs no Argos pack for batch generation');
    await Promise.all([
      page.waitForResponse((response) => {
        if (!response.url().endsWith('/argos/packs/status')) return false;
        const { target_langs } = response.request().postDataJSON();
        return target_langs.length === 1 && target_langs[0] === 'cmn-Hans';
      }),
      page.evaluate(async () => {
        const { dubSession } = await import('/src/features/dub/dub-session.ts');
        dubSession.setState((state) => ({
          ...state,
          multiTargets: [{ lang: 'Chinese (Simplified)', code: 'cmn-Hans' }],
        }));
      }),
    ]);
    await page.waitForFunction(async () => {
      const { queryClient } = await import('/src/lib/query.ts');
      return queryClient.getQueriesData({ queryKey: ['argos-language-packs'] }).some(([key, data]) =>
        key.slice(3).join() === 'cmn-Hans' &&
        data?.pairs.some((pair) => pair.target_lang === 'zh' && !pair.installed));
    });
    await settleArgosPacks();
    assert.equal(await batch.isDisabled(), true, 'a pending Chinese translation needs its normalized zh pack');
    await page.evaluate(async () => {
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      dubSession.setState((state) => ({
        ...state,
        multiTargets: [{ lang: 'French', code: 'fr' }],
        segments: state.segments.map((cue, index) => ({
          ...cue, text: index ? 'Hola' : '', translations: { es: index ? 'Hola' : '', fr: 'Bonjour' },
        })),
      }));
    });
    await settleArgosPacks();
    await page.waitForFunction(() =>
      [...document.querySelectorAll('button')].some((button) =>
        button.disabled && button.textContent?.trim() === 'Generate 2 dubs'));
    assert.equal(await batch.isDisabled(), true);
  } finally {
    missingArgosPacks.clear();
    await page.evaluate(async (prior) => {
      const { queryClient } = await import('/src/lib/query.ts');
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      dubSession.setState((state) => ({ ...state, ...prior }));
      await queryClient.invalidateQueries({ queryKey: ['argos-language-packs'] });
    }, priorBatch);
  }

  // A stale recommendation from one language must not be offered for the next.
  let finishFrenchPlan;
  const frenchPlan = new Promise((resolve) => { finishFrenchPlan = resolve; });
  const planRoute = async (route) => {
    const { lang } = route.request().postDataJSON();
    if (lang === 'fr') await frenchPlan;
    await route.fulfill({ json: { stale: ['1'], fresh: ['2'] } });
  };
  await page.route('**/api/tools/incremental', planRoute);
  const priorPlanState = await page.evaluate(async () => {
    const { dubSession } = await import('/src/features/dub/dub-session.ts');
    const { target, segments, fingerprintsByLang, steps, guidance } = dubSession.state;
    dubSession.setState((state) => ({
      ...state,
      fingerprintsByLang: { es: { '1': 'es-hash' }, fr: { '1': 'fr-hash' } },
    }));
    return { target, segments, fingerprintsByLang, steps, guidance };
  });
  try {
    const regenerateChanged = page.getByRole('button', { name: 'Regenerate 1 changed segments' });
    await regenerateChanged.waitFor();
    for (const setting of [{ steps: 16 }, { guidance: 3 }]) {
      const request = page.waitForRequest((request) => {
        if (!request.url().endsWith('/api/tools/incremental')) return false;
        const [cue] = request.postDataJSON().segments;
        return setting.steps ? cue.num_step === setting.steps : cue.guidance_scale === setting.guidance;
      });
      await page.evaluate(async (value) => {
        const { setDubProduction } = await import('/src/features/dub/dub-session.ts');
        setDubProduction(value);
      }, setting);
      await request;
      await regenerateChanged.waitFor();
    }
    const partialPlan = page.waitForRequest((request) =>
      request.url().endsWith('/api/dub/plan/fixture'));
    await regenerateChanged.click();
    const partial = (await partialPlan).postDataJSON();
    assert.deepEqual(partial.regen_only, ['1']);
    assert.equal(partial.num_step, 16);
    assert.equal(partial.guidance_scale, 3);
    assert.equal(partial.preview, false);
    const review = page.getByRole('dialog');
    await review.waitFor();
    await page.evaluate(async () => {
      const { dubSession, editDubCueText } = await import('/src/features/dub/dub-session.ts');
      const cue = dubSession.state.segments[0];
      editDubCueText(cue.id, cue.text + ' updated');
    });
    await review.waitFor({ state: 'hidden' });
    await regenerateChanged.waitFor();
    await Promise.all([
      page.waitForRequest((request) => request.url().endsWith('/api/tools/incremental') &&
        request.postDataJSON().lang === 'fr'),
      page.evaluate(async () => {
        const { setDubTarget } = await import('/src/features/dub/dub-session.ts');
        setDubTarget('French', 'fr');
      }),
    ]);
    await regenerateChanged.waitFor({ state: 'hidden', timeout: 5000 });
    // The French plan is still held: the Spanish recommendation must stay hidden.
    await page.waitForTimeout(300);
    assert.equal(await regenerateChanged.count(), 0);
  } finally {
    await page.evaluate(async (prior) => {
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      dubSession.setState((state) => ({ ...state, ...prior, fingerprintsByLang: prior.fingerprintsByLang }));
    }, priorPlanState);
    finishFrenchPlan();
    await page.unroute('**/api/tools/incremental', planRoute);
  }

  // Cleanup must expose progress and Cancel even with a finished dub and setup closed.
  // (Docked, setup is a panel with no toggle and the footer stays in the transcript.)
  if (await setup.count()) {
    if ((await setup.getAttribute('aria-expanded')) !== 'true') await setup.click();
    await setup.press('Enter');
    assert.equal(await setup.evaluate((button) => button === document.activeElement), true);
    assert.equal(await setup.getAttribute('aria-expanded'), 'false');
  }
  let finishCleanup;
  const pendingCleanup = new Promise((resolve) => { finishCleanup = resolve; });
  await page.route('**/api/dub/cleanup-segments/fixture', async (route) => {
    await pendingCleanup;
    return route.fulfill({ json: route.request().postDataJSON() });
  });
  const toolbar = page.locator('[data-slot="dub-transcript-toolbar"]');
  await toolbar.getByRole('button', { name: 'More actions', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Clean Up', exact: true }).click();
  const runningCleanup = page.locator('[data-slot="dub-transcript"] footer')
    .filter({ hasText: 'Clean Up' });
  try {
    await runningCleanup.getByRole('status').waitFor();
    assert.equal(await runningCleanup.getByRole('button', { name: 'Cancel', exact: true }).isEnabled(), true);
  } finally {
    finishCleanup();
  }
  await runningCleanup.waitFor({ state: 'hidden' });

  await monitor.getByRole('button', { name: 'Export', exact: true }).click();
  assert.equal(await page.getByRole('button', { name: 'Save…', exact: true }).isEnabled(), true);
  if (process.env.VOICESTUDIO_EXPORT_SCREENSHOT) {
    await page.waitForFunction(() =>
      document.querySelector('[data-slot="dub-export-popover"]')?.getAnimations().every((a) => a.playState === 'finished'),
    );
    await page.screenshot({ path: process.env.VOICESTUDIO_EXPORT_SCREENSHOT });
  }
  if (video) {
    assert.equal(
      await page.getByRole('switch', { name: 'Burn into video', exact: true }).isDisabled(),
      true,
    );
    // The reason sits in the row's info tip, named by its text.
    await page
      .getByRole('button', { name: 'Stretch Video: export subtitles separately.', exact: true })
      .waitFor();
  }
  const exportRequests = [];
  let rejectExport = false;
  await page.route('**/api/dub/download-mp3/fixture?*', (route) => {
    exportRequests.push(new URL(route.request().url()));
    return route.fulfill(
      rejectExport
        ? { status: 500, body: 'private backend trace' }
        : { contentType: 'audio/mpeg', body: wave },
    );
  });
  await page.route('**/api/export/record', (route) => route.fulfill({ json: { ok: true } }));
  await page.getByRole('button', { name: 'MP3 · compressed', exact: true }).click();
  await page.getByRole('button', { name: '320 kbps', exact: true }).click();
  // #2964: the background bed level reaches the export while the background is mixed in.
  const bedLevel = page.getByRole('slider', { name: 'Background volume', exact: true });
  await bedLevel.focus();
  await bedLevel.press('ArrowRight');
  await page.getByText('110%', { exact: true }).waitFor();
  rejectExport = true;
  await page.getByRole('button', { name: 'Save…', exact: true }).click();
  const exportOptions = page.locator('[data-slot="dub-export"]');
  await exportOptions.getByRole('alert').waitFor();
  assert.equal(await page.getByText('private backend trace').count(), 0);
  assert.equal(exportRequests.at(-1).searchParams.get('preserve_bg'), 'true');
  assert.equal(exportRequests.at(-1).searchParams.get('bed_level'), '1.1');
  await page.getByRole('switch', { name: 'Background audio', exact: true }).click();
  await bedLevel.waitFor({ state: 'hidden' });
  rejectExport = false;
  await page.getByRole('button', { name: 'Save…', exact: true }).click();
  await page.waitForFunction(() => globalThis.__nativeSaveRequests.length === 1);
  let savedExport = await page.evaluate(() => globalThis.__nativeSaveRequests.at(-1));
  assert.match(savedExport.suggestedName, /-es-mp3\.mp3$/);
  assert.equal(exportRequests.at(-1).searchParams.get('lang'), 'es');
  assert.equal(exportRequests.at(-1).searchParams.get('bitrate'), '320k');
  assert.equal(exportRequests.at(-1).searchParams.get('preserve_bg'), 'false');
  assert.equal(exportRequests.at(-1).searchParams.get('bed_level'), null);
  let subtitleRequest;
  await page.route('**/api/dub/srt/fixture?*', (route) => {
    subtitleRequest = new URL(route.request().url());
    return route.fulfill({
      contentType: 'application/x-subrip',
      body: '1\n00:00:00,000 --> 00:00:02,000\nHola',
    });
  });
  await page.getByRole('button', { name: 'SRT', exact: true }).click();
  await page.getByRole('switch', { name: 'Translation + original', exact: true }).click();
  await page.getByRole('button', { name: 'Save…', exact: true }).click();
  await page.waitForFunction(() => globalThis.__nativeSaveRequests.length === 2);
  savedExport = await page.evaluate(() => globalThis.__nativeSaveRequests.at(-1));
  assert.match(savedExport.suggestedName, /-es-srt\.srt$/);
  assert.equal(subtitleRequest.searchParams.get('dual'), 'true');
  assert.equal(subtitleRequest.searchParams.get('lang'), 'es');
  await page.reload();
  if (video) {
    await monitor.getByRole('button', { name: 'Original', exact: true }).click();
    await dubbedPreview.click();
    const edited = await editSegment(0);
    const priorText = await edited.inputValue();
    const picture = monitor.locator('video');
    await page.waitForFunction(() => {
      const media = document.querySelector('[data-slot="dub-monitor"] video');
      return media?.currentSrc.includes('/preview-video/fixture') && media.readyState >= 2;
    });
    await startMedia(picture);
    await page.waitForFunction(() => {
      const media = document.querySelector('[data-slot="dub-monitor"] video');
      return media && media.currentTime > 0.5;
    });
    const playhead = await picture.evaluate((media) => {
      media.pause();
      return media.currentTime;
    });
    await edited.fill(priorText + ' reviewed');
    assert.equal(await dubbedPreview.getAttribute('aria-pressed'), 'true');
    assert.ok(await picture.evaluate((media, time) => Math.abs(media.currentTime - time) < 0.05, playhead));
    await edited.fill(priorText);

    const tracks = await page.evaluate(async () => {
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      const tracks = dubSession.state.tracks;
      dubSession.setState((state) => ({ ...state, tracks: [] }));
      return tracks;
    });
    await page.waitForFunction((time) => {
      const media = document.querySelector('[data-slot="dub-monitor"] video');
      return media?.currentSrc.includes('/media/fixture') &&
        media.paused && Math.abs(media.currentTime - time) < 0.05;
    }, playhead);
    await page.evaluate(async (tracks) => {
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      dubSession.setState((state) => ({ ...state, tracks }));
    }, tracks);
    await page.waitForFunction(() => {
      const media = document.querySelector('[data-slot="dub-monitor"] video');
      return media?.currentSrc.includes('/preview-video/fixture?lang=es') && media.readyState >= 2;
    });
    // The restored Spanish video must sit at the paused playhead, not at zero.
    await page.waitForFunction((time) => {
      const media = document.querySelector('[data-slot="dub-monitor"] video');
      return media?.paused && Math.abs(media.currentTime - time) < 0.1;
    }, playhead);
    const stablePosition = await seekMonitorVideo(picture, 1.5);
    const frenchCueId = await page.evaluate(async () => {
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      return dubSession.state.segments[0].id;
    });
    publishedServerTracks = { fr: { revision: 'french-mix', cues: { [frenchCueId]: { start: 2.4, end: 2.8 } } } };
    const priorFrenchState = await page.evaluate(async () => {
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      const {
        cuePlaybackByLang, publishedRevisionByLang, multiTargets, target, segments, project,
        sourceLang, sourceLanguage, subtitleTargetLang,
      } = dubSession.state;
      const id = segments[0].id;
      dubSession.setState((state) => ({
        ...state,
        tracks: [...state.tracks, 'fr'],
        sourceLang: 'en', sourceLanguage: 'en', subtitleTargetLang: undefined,
        publishedRevisionByLang: { ...publishedRevisionByLang, fr: 'french-mix' },
        cuePlaybackByLang: { ...cuePlaybackByLang, fr: { [id]: { start: 2.4, end: 2.8 } } },
        segments: segments.map((cue) => cue.id === id
          ? { ...cue, translations: { ...cue.translations, fr: 'Bonjour du moniteur' } }
          : cue),
      }));
      return {
        cuePlaybackByLang, publishedRevisionByLang, multiTargets, target, segments, project,
        sourceLang, sourceLanguage, subtitleTargetLang,
      };
    });
    const french = monitor.getByRole('button', { name: 'French', exact: true });
    const requestedFrench = () =>
      page.waitForRequest((request) =>
        request.url().includes('/preview-video/fixture?lang=fr'),
      );
    let finishFrench;
    frenchPreview = new Promise((resolve) => { finishFrench = resolve; });
    try {
      await Promise.all([requestedFrench(), french.click()]);
      await dubbedPreview.click();
      await page.waitForFunction((time) => {
        const media = document.querySelector('[data-slot="dub-monitor"] video');
        return media?.currentSrc.includes('/preview-video/fixture?lang=es') &&
          media.readyState >= 2 && Math.abs(media.currentTime - time) < 0.05;
      }, stablePosition, { timeout: 7000 }).catch(async (error) => {
        const position = await picture.evaluate((media) => ({
          src: media.currentSrc,
          time: media.currentTime,
          readyState: media.readyState,
          paused: media.paused,
        }));
        throw new Error(`Spanish preview did not return to ${stablePosition}: ${JSON.stringify(position)}`, { cause: error });
      });
      // Let the superseded French response settle while Spanish stays selected;
      // it must not replace the Spanish video once it arrives.
      finishFrench();
      await page.waitForTimeout(500);
      assert.equal(await dubbedPreview.getAttribute('aria-pressed'), 'true');
      assert.ok(await picture.evaluate((media) => media.currentSrc.includes('/preview-video/fixture?lang=es')));
      frenchPreview = new Promise((resolve) => { finishFrench = resolve; });
      await Promise.all([requestedFrench(), french.click()]);
      // Clicking a Timeline block seeks the French picture to where that line
      // starts in its mix (2.4s), not where the line starts in the source (3.0s).
      await showTranscript('timeline');
      await timingCue().first().click();
      await page.evaluate(async () => {
        const { attachDubProject, dubSession } = await import('/src/features/dub/dub-session.ts');
        attachDubProject(dubSession.state, { id: 'saved-during-seek', name: 'Saved dub', state: {} });
      });
      await picture.evaluate((media) => {
        globalThis.__frenchCueStart = undefined;
        media.addEventListener('seeking', () => {
          globalThis.__frenchCueStart = media.currentTime;
        }, { once: true });
      });
    } finally {
      finishFrench();
    }
    await page.waitForFunction(() => {
      const media = document.querySelector('[data-slot="dub-monitor"] video');
      return media?.currentSrc.includes('/preview-video/fixture?lang=fr') &&
        media.paused && !media.seeking && Math.abs(media.currentTime - 2.4) < 0.05;
    }, undefined, { timeout: 8000 });
    await showTranscript('list');
    assert.ok(Math.abs(await page.evaluate(() => globalThis.__frenchCueStart) - 2.4) < 0.05);
    await picture.evaluate((media) => {
      media.currentTime = 2.5;
      media.dispatchEvent(new Event('timeupdate'));
    });
    const editMonitorCue = monitor.locator('[data-slot="dub-monitor-cue"]')
      .getByRole('button', { name: 'Edit', exact: true });
    const auditionUrl = /\/api\/dub\/(?:preview\/fixture\/0\?lang=es|preview-segment\/fixture)$/;
    let finishAudition;
    const auditionResponse = new Promise((resolve) => { finishAudition = resolve; });
    const auditionRoute = async (route) => {
      await auditionResponse;
      await route.fulfill({ contentType: 'audio/wav', body: wave }).catch(() => {});
    };
    await page.route(auditionUrl, auditionRoute);
    try {
      await Promise.all([
        page.waitForRequest((request) => auditionUrl.test(request.url())),
        segmentRows.first().getByRole('button', { name: 'Live preview', exact: true }).click(),
      ]);
      await Promise.all([
        page.waitForEvent('requestfailed', (request) => auditionUrl.test(request.url())),
        editMonitorCue.click(),
      ]);
    } finally {
      finishAudition();
      await page.unroute(auditionUrl, auditionRoute);
    }
    const frenchEditor = segmentRows.first().locator('textarea[data-segment-id]');
    await frenchEditor.waitFor();
    assert.equal(await frenchEditor.inputValue(), 'Bonjour du moniteur');
    await frenchEditor.fill('Bonjour corrigé');
    await frenchEditor.press('Escape');
    const cueTranslations = await page.evaluate(async () => {
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      return dubSession.state.segments[0].translations;
    });
    assert.equal(cueTranslations.fr, 'Bonjour corrigé');
    assert.equal(cueTranslations.es, priorFrenchState.segments[0].translations.es);
    await page.evaluate(async ({ tracks, priorFrenchState }) => {
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      dubSession.setState((state) => ({ ...state, ...priorFrenchState, tracks }));
    }, { tracks, priorFrenchState });
    publishedServerTracks = {};

    publishedLookupFails = true;
    const failedPublication = page.waitForResponse((response) =>
      response.url().endsWith('?playback=true') && response.status() === 503);
    const priorSavedMix = await page.evaluate(async () => {
      const { dubSession } = await import('/src/features/dub/dub-session.ts');
      const { project, playbackDraftId, publishedRevisionByLang, cuePlaybackByLang, segments } = dubSession.state;
      dubSession.setState((state) => ({
        ...state,
        project: { id: 'unverified-saved-mix', name: 'Unverified saved draft' },
        playbackDraftId: (playbackDraftId || 0) + 1,
        publishedRevisionByLang: { es: 'older-mix' },
        cuePlaybackByLang: { es: { '1': { start: 4, end: 4.2 } } },
        segments: [...segments, {
          id: 'inserted-cue', start: 4.4, end: 5.2, text: 'Unpublished cue',
          text_original: 'Unpublished cue',
        }],
      }));
      return { project, playbackDraftId, publishedRevisionByLang, cuePlaybackByLang, segments };
    });
    try {
      await dubbedPreview.click();
      await failedPublication;
      // The renderer retries once: keep the 503 fixture until the lookup is terminal.
      await page.waitForFunction(async () => {
        const { queryClient } = await import('/src/lib/query.ts');
        const { dubSession } = await import('/src/features/dub/dub-session.ts');
        const { jobId, playbackDraftId, publishedRevisionByLang } = dubSession.state;
        const key = ['dub-published-playback', `dub-preview:${jobId}:${playbackDraftId || 0}`, publishedRevisionByLang];
        const state = queryClient.getQueryState(key);
        return state?.status === 'error' && state.fetchStatus === 'idle';
      }, undefined, { timeout: 15000 });
      await page.waitForFunction(() => {
        const media = document.querySelector('[data-slot="dub-monitor"] video');
        // With the publication lookup failed the cue control is removed, not just disabled.
        const cue = document.querySelector('[data-slot="dub-monitor-cue"]');
        return media?.currentSrc.includes('v=older-mix') && media.readyState >= 2 && !cue;
      });
      const beforeUnverifiedSeek = await picture.evaluate((media) => media.currentTime);
      await showTranscript('timeline');
      await timingCue().first().click();
      assert.equal((await observedVideo(picture)).time, beforeUnverifiedSeek);
      publishedLookupFails = false;
      const missingPublication = page.waitForResponse((response) =>
        response.url().endsWith('?playback=true') && response.ok());
      await page.evaluate(async () => {
        const { dubSession } = await import('/src/features/dub/dub-session.ts');
        dubSession.setState((state) => ({
          ...state,
          project: { id: 'missing-current-publication', name: 'Missing publication' },
          playbackDraftId: (state.playbackDraftId || 0) + 1,
        }));
      });
      await missingPublication;
      await page.waitForFunction(async () => {
        const { queryClient } = await import('/src/lib/query.ts');
        const { dubSession } = await import('/src/features/dub/dub-session.ts');
        const { jobId, playbackDraftId, publishedRevisionByLang } = dubSession.state;
        const key = ['dub-published-playback', `dub-preview:${jobId}:${playbackDraftId || 0}`, publishedRevisionByLang];
        const state = queryClient.getQueryState(key);
        return state?.status === 'success' && state.fetchStatus === 'idle';
      });
      // Let React commit the settled empty publication before reading the DOM.
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      assert.equal(await monitor.locator('[data-slot="dub-monitor-cue"] button').isDisabled(), true);
      await page.evaluate(async () => {
        const { dubSession } = await import('/src/features/dub/dub-session.ts');
        dubSession.setState((state) => ({
          ...state,
          project: { id: 'legacy-cached-mix', name: 'Older saved draft' },
          playbackDraftId: (state.playbackDraftId || 0) + 1,
          cuePlaybackByLang: { es: {} },
        }));
      });
      await page.waitForFunction(() => {
        const media = document.querySelector('[data-slot="dub-monitor"] video');
        const edit = document.querySelector('[data-slot="dub-monitor-cue"] button');
        return media?.currentSrc.includes('v=older-mix') && media.readyState >= 2 && edit && !edit.disabled;
      });
      publishedServerTracks = { es: { revision: 'replacement-mix', cues: { '1': { start: 2.4, end: 2.8 } } } };
      await page.evaluate(async () => {
        const { dubSession } = await import('/src/features/dub/dub-session.ts');
        dubSession.setState((state) => ({
          ...state,
          project: { id: 'original-copy', name: 'Original saved draft' },
          playbackDraftId: (state.playbackDraftId || 0) + 1,
        }));
      });
      await page.waitForFunction(() => {
        const media = document.querySelector('[data-slot="dub-monitor"] video');
        return media?.currentSrc.includes('publication=replacement-mix') && media.readyState >= 2;
      });
      await showTranscript('timeline');
      await timingCue().first().click();
      await page.waitForFunction(() => {
        const media = document.querySelector('[data-slot="dub-monitor"] video');
        return media && media.paused && !media.seeking && Math.abs(media.currentTime - 2.4) < 0.05;
      });
      await seekMonitorVideo(picture, 0.75);
      const position = await picture.evaluate((media) => media.currentTime);
      // A line the published mix does not hold has nowhere to seek to.
      await timingCue('inserted-cue').click();
      assert.deepEqual(
        await observedVideo(picture),
        { time: position, paused: true },
      );
      await showTranscript('list');
      const input = await page.evaluate(async () => {
        const { dubSession } = await import('/src/features/dub/dub-session.ts');
        const cue = dubSession.state.segments.find((row) => row.id === '1');
        return { text: cue.translations?.es ?? cue.text, start: cue.start, end: cue.end };
      });
      const qcRoute = '**/api/dub/qc/fixture?*';
      await page.route(qcRoute, (route) => route.fulfill({
        json: { total: 1, flagged_count: 0, segments: [{
          seg_id: '1', drift: 0, flagged: false, recognized_text: 'Verified cue', input,
        }] },
      }));
      try {
        const verify = page.getByTitle('Verify dub timing (second-pass check)');
        const [verification] = await Promise.all([
          page.waitForRequest((request) => request.url().includes('/api/dub/qc/fixture?')),
          verify.click(),
        ]);
        const verificationUrl = new URL(verification.url());
        assert.equal(verificationUrl.searchParams.get('publication'), 'replacement-mix');
        await page.waitForFunction(async () => {
          const { dubSession } = await import('/src/features/dub/dub-session.ts');
          return dubSession.state.segments.find((cue) => cue.id === '1')?.qcByLang?.es?.qc_recognized === 'Verified cue';
        });
        await page.evaluate(async () => {
          const { editDubCueText } = await import('/src/features/dub/dub-session.ts');
          editDubCueText('1', 'Edited after this mix');
        });
        const [verificationOfOldMix] = await Promise.all([
          page.waitForResponse((response) => response.url().includes('/api/dub/qc/fixture?')),
          verify.click(),
        ]);
        assert.equal(verificationOfOldMix.status(), 200);
        await page.waitForFunction(() => {
          const verifyButton = document.querySelector('button[title="Verify dub timing (second-pass check)"]');
          return verifyButton && !verifyButton.disabled;
        });
        assert.equal(await page.evaluate(async () => {
          const { dubSession } = await import('/src/features/dub/dub-session.ts');
          return dubSession.state.segments.find((cue) => cue.id === '1').qcByLang?.es?.qc_recognized;
        }), undefined, 'Verify must leave edited draft cues unmarked');
      } finally {
        await page.unroute(qcRoute);
      }
    } finally {
      publishedLookupFails = false;
      publishedServerTracks = {};
      await page.evaluate(async (prior) => {
        const { dubSession } = await import('/src/features/dub/dub-session.ts');
        dubSession.setState((state) => ({ ...state, ...prior }));
      }, priorSavedMix);
    }
  }
  await monitor.getByRole('button', { name: 'Export', exact: true }).click();
  assert.equal(
    await page.getByRole('button', { name: 'SRT', exact: true }).getAttribute('aria-pressed'),
    'true',
  );
  assert.equal(
    await page
      .getByRole('switch', { name: 'Translation + original', exact: true })
      .getAttribute('aria-checked'),
    'true',
  );
  let plainRequest;
  const plainText = 'Hola & <literal>\nÀ bientôt\n';
  await page.route('**/api/dub/txt/fixture?*', (route) => {
    plainRequest = route.request();
    return route.fulfill({ contentType: 'text/plain; charset=utf-8', body: plainText });
  });
  await page.getByRole('button', { name: 'Save plain text', exact: true }).click();
  await page.getByRole('button', { name: 'Save…', exact: true }).click();
  // addInitScript resets the native-save fixture on the reload above.
  await page.waitForFunction(() => globalThis.__nativeSaveRequests.length === 1);
  savedExport = await page.evaluate(() => globalThis.__nativeSaveRequests.at(-1));
  assert.match(savedExport.suggestedName, /-es-txt\.txt$/);
  assert.equal(plainRequest.method(), 'GET');
  assert.equal(new URL(plainRequest.url()).search, '?lang=es');
  assert.deepEqual(await page.evaluate(() => globalThis.__nativeSavedBodies.at(-1)), [
    ...Buffer.from(plainText),
  ]);
  await page.reload();
  await monitor.getByRole('button', { name: 'Export', exact: true }).click();
  assert.equal(
    await page
      .getByRole('button', { name: 'Save plain text', exact: true })
      .getAttribute('aria-pressed'),
    'true',
  );
  await page.getByRole('button', { name: 'MP3 · compressed', exact: true }).click();
  assert.equal(
    await page
      .getByRole('switch', { name: 'Background audio', exact: true })
      .getAttribute('aria-checked'),
    'false',
  );
  assert.equal(
    await page.getByRole('button', { name: '320 kbps', exact: true }).getAttribute('aria-pressed'),
    'true',
  );
  // A prepared upload can be replaced with a URL without first removing it.
  // The file row keeps Change file / Use link / Remove in one overflow menu.
  const revealSetup = async () => {
    const setup = page.getByRole('button', { name: 'Project setup', exact: true });
    if ((await setup.count()) && (await setup.getAttribute('aria-expanded')) === 'false') await setup.click();
    // The file row lives in the inspector's Source pane.
    await page.getByRole('tab', { name: 'Source', exact: true }).click();
  };
  const useLink = async () => {
    await revealSetup();
    await page.getByRole('button', { name: 'File actions', exact: true }).click();
    await page.getByRole('menuitem', { name: 'Use link', exact: true }).click();
  };
  await revealSetup();
  assert.equal(
    await page.locator('[data-slot="dub-source-row"]').getByRole('button').count(),
    1,
    'the file row has a single actions trigger instead of wrapping text buttons',
  );
  const linkInput = page.getByRole('textbox', { name: /paste a video URL/ });
  await useLink();
  await linkInput.fill('https://example.com/cancelled.mp4');
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  assert.equal(await linkInput.count(), 0);
  assert.equal(urlRequest, undefined);
  await useLink();
  await linkInput.fill('https://example.com/stale.mp4');
  await page.evaluate(async () => {
    const { dubSession } = await import('/src/features/dub/dub-session.ts');
    dubSession.setState((current) => ({
      ...current,
      jobId: 'replacement',
      filename: 'replacement.mp4',
    }));
  });
  await linkInput.waitFor({ state: 'hidden' });
  await useLink();
  assert.equal(await linkInput.inputValue(), '');
  // Cancellation can outlive the active stream; retain the replacement form.
  let finishAbort;
  const abortReady = new Promise((resolve) => {
    finishAbort = resolve;
  });
  await page.route('**/api/dub/abort/replacement', async (route) => {
    await abortReady;
    await route.fulfill({ json: {} });
  });
  await linkInput.fill('https://example.com/pending.mp4');
  const abortRequest = page.waitForRequest('**/api/dub/abort/replacement');
  await page.evaluate(async () => {
    const { dubSession, cancelDub } = await import('/src/features/dub/dub-session.ts');
    dubSession.setState((current) => ({ ...current, batchProgress: { current: 1, total: 2 } }));
    void cancelDub();
  });
  await abortRequest;
  await page.waitForFunction(() =>
    [...document.querySelectorAll('button')].some(
      (button) => button.textContent?.trim() === 'Ingest' && button.disabled,
    ),
  );
  await linkInput.evaluate((input) =>
    input.closest('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })),
  );
  assert.equal(await linkInput.inputValue(), 'https://example.com/pending.mp4');
  assert.equal(urlRequest, undefined);
  finishAbort();
  await page.waitForFunction(() =>
    [...document.querySelectorAll('button')].some(
      (button) => button.textContent?.trim() === 'Ingest' && !button.disabled,
    ),
  );
  // A completed transcript longer than the virtual window must reveal cues
  // without scrolling the timeline being operated out of the workspace.
  await page.evaluate(() => {
    const draft = JSON.parse(localStorage.getItem('voicestudio.dub.session.v1'));
    draft.jobId = 'fixture';
    draft.segments = Array.from({ length: 120 }, (_, index) => ({
      id: `long-${index}`,
      start: index * 3,
      end: index * 3 + 2,
      text: `Translated cue ${index + 1}`,
      text_original: `Original cue ${index + 1}`,
      speaker_id: 'SPEAKER_00',
      // A transcribed speaker carries its automatic voice, as the cast assigns it.
      profile_id: 'auto:speaker00',
      translations: { es: `Translated cue ${index + 1}` },
    }));
    draft.duration = 360;
    draft.phase = 'done';
    sessionStorage.setItem('voicestudio.test.timeline-draft', JSON.stringify(draft));
  });
  await page.reload();
  // Far lines are reached through Go to segment; a revealed line must sit fully
  // in the transcript's scrollport, which keeps usable room at every size.
  const revealCue = async (id) => {
    const jump = page.getByRole('spinbutton', { name: 'Go to segment' });
    await jump.fill(String(Number(id.replace('long-', '')) + 1));
    await jump.press('Enter');
  };
  const assertTimelineCueVisible = async (id) => {
    await page.waitForFunction((id) => {
      const scroll = document.querySelector('[data-slot="dub-transcript-scroll"]');
      const row = document.querySelector(`article[data-dub-row-id="${id}"]`);
      if (!scroll || !row) return false;
      const viewport = scroll.getBoundingClientRect();
      const bounds = row.getBoundingClientRect();
      return bounds.top >= viewport.top - 1 && bounds.bottom <= viewport.bottom + 1;
    }, id).catch(async (error) => {
      // Seen once in CI and never locally: say where the transcript stopped.
      const seen = await Promise.race([page.evaluate((id) => {
        const scroll = document.querySelector('[data-slot="dub-transcript-scroll"]');
        const box = (element) => {
          const { top, bottom } = element?.getBoundingClientRect() ?? {};
          return element && { top, bottom };
        };
        return {
          scrollTop: scroll?.scrollTop,
          scrollHeight: scroll?.scrollHeight,
          viewport: box(scroll),
          row: box(document.querySelector(`article[data-dub-row-id="${id}"]`)),
          rows: [...document.querySelectorAll('article[data-dub-row-id]')].map((row) => row.dataset.dubRowId),
          focused: document.activeElement?.outerHTML.slice(0, 160),
          window: [innerWidth, innerHeight],
        };
      }, id).catch((failure) => failure.message), sleep(5000, 'the page did not answer')]);
      throw new Error(`${id} was not revealed: ${JSON.stringify(seen)}`, { cause: error });
    });
    const height = await page.evaluate(() =>
      document.querySelector('[data-slot="dub-transcript-scroll"]').clientHeight);
    assert(height >= 140, `compact layouts must retain usable transcript space (${height}px)`);
  };
  for (const [index, viewport] of [
    { width: 1400, height: 900 },
    { width: 1000, height: 600 },
  ].entries()) {
    await page.setViewportSize(viewport);
    await segmentRows.first().waitFor();
    assert((await segmentRows.count()) < 120, 'long transcript must remain virtualized');
    assert.equal(await page.locator('article[data-dub-row-id="long-90"]').count(), 0);
    await revealCue('long-90');
    await assertTimelineCueVisible('long-90');
    // Retime long-91 in the Timeline view: its top edge dragged 7px later is half a second.
    await revealCue('long-91');
    await assertTimelineCueVisible('long-91');
    await showTranscript('timeline');
    await dragTiming('long-91', 'start', 7);
    await showTranscript('list');
    await assertTimelineCueVisible('long-91');
    const selectedRow = page.locator('article[data-dub-row-id="long-91"]');
    await selectedRow.locator('[data-segment-options-trigger]').click();
    assert.equal(
      await (index ? page.getByRole('dialog') : selectedRow).getByRole('spinbutton', { name: 'Start', exact: true }).inputValue(),
      (273 + (index + 1) * 0.5).toFixed(2),
    );
    await page.waitForFunction(
      (expectedStart) => {
        const draft = JSON.parse(localStorage.getItem('voicestudio.dub.session.v1'));
        return Math.abs(draft.segments[91].start - expectedStart) < 0.0001;
      },
      273 + (index + 1) * 0.5,
    );
    const timings = await page.evaluate(() =>
      JSON.parse(localStorage.getItem('voicestudio.dub.session.v1')).segments.map(
        ({ start, end }) => ({ start, end }),
      ),
    );
    for (const [cueIndex, timing] of timings.entries()) {
      assert(
        Math.abs(timing.start - (cueIndex * 3 + (cueIndex === 91 ? (index + 1) * 0.5 : 0))) <
          0.0001,
        `retiming must only change long-91, not long-${cueIndex}`,
      );
      assert.equal(timing.end, cueIndex * 3 + 2);
    }
    if (index) {
      await page.evaluate(async () => {
        const { queryClient, queryKeys } = await import('/src/lib/query.ts');
        queryClient.setQueryData(queryKeys.profiles, [
          { id: 'fixture-voice', name: 'Fixture Voice', kind: 'clone', language: 'en' },
        ]);
      });
      const dialog = page.getByRole('dialog');
      await dialog.getByRole('button', { name: 'Voice', exact: true }).click();
      const voiceSearch = dialog.getByRole('combobox', { name: 'Voice', exact: true });
      await voiceSearch.waitFor({ timeout: 5000 });
      // The picker moves focus a frame after the field becomes visible.
      await page.waitForFunction(
        (input) => input === document.activeElement,
        await voiceSearch.elementHandle(),
        { timeout: 5000 },
      );
      await voiceSearch.fill('Fixture Voice');
      await dialog.getByRole('option', { name: 'Fixture Voice', exact: true }).waitFor();
      await voiceSearch.press('Enter');
      await page.waitForFunction(async () => {
        const { dubSession } = await import('/src/features/dub/dub-session.ts');
        return dubSession.state.segments.find((cue) => cue.id === 'long-91')?.profile_id === 'fixture-voice';
      });
      const speed = dialog.getByRole('spinbutton', { name: 'Speed', exact: true });
      await speed.fill('0');
      assert.equal(await speed.inputValue(), '0');
      await speed.fill('0.75');
      await speed.press('Enter');
      await page.waitForFunction(async () => {
        const { dubSession } = await import('/src/features/dub/dub-session.ts');
        return dubSession.state.segments.find((cue) => cue.id === 'long-91')?.speed === 0.75;
      });
      await speed.clear();
      await speed.press('Tab');
      await page.waitForFunction(async () => {
        const { dubSession } = await import('/src/features/dub/dub-session.ts');
        return dubSession.state.segments.find((cue) => cue.id === 'long-91')?.speed === undefined;
      });
      await page.keyboard.press('Escape');
      await page.waitForFunction(() =>
        document.activeElement?.matches('[data-dub-row-id="long-91"] [data-segment-options-trigger]'),
      );
    }
    // Expanded row measurements and a resized content prefix must not corrupt
    // subsequent virtualized reveals.
    await revealCue('long-5');
    await assertTimelineCueVisible('long-5');
    await page.locator('article[data-dub-row-id="long-5"] input[type="checkbox"]').check();
    await revealCue('long-110');
    await assertTimelineCueVisible('long-110');
    await revealCue('long-91');
    if (!index) await selectedRow.locator('[data-segment-options-trigger]').click();
    const jump = page.getByRole('spinbutton', { name: 'Go to segment' });
    await jump.fill('115');
    await jump.press('Enter');
    await assertTimelineCueVisible('long-114');
    const find = page.getByRole('textbox', { name: 'Search text…' });
    await jump.press('Control+f');
    assert(await find.evaluate((element) => element === document.activeElement));
    await find.fill('Original cue 23');
    await find.press('Enter');
    await assertTimelineCueVisible('long-22');
    assert(await find.evaluate((element) => {
      const rect = element.getBoundingClientRect();
      if (rect.top < 0 || rect.bottom > innerHeight || rect.left < 0 || rect.right > innerWidth)
        return false;
      for (let parent = element.parentElement; parent; parent = parent.parentElement) {
        const style = getComputedStyle(parent);
        if (!/auto|scroll|hidden|clip/.test(style.overflowY)) continue;
        const container = parent.getBoundingClientRect();
        if (rect.top < container.top || rect.bottom > container.bottom) return false;
      }
      return true;
    }));
    await find.fill('');
    await revealCue('long-0');
    await assertTimelineCueVisible('long-0');
  }
  // Error notices sit above the same virtualized list without resizing the
  // scrollport. Appearing, growing and dismissing one must keep reveals accurate.
  const generationNotice = page
    .locator('[data-slot="dub-transcript-scroll"] [role="alert"]')
    .filter({ has: page.getByRole('button', { name: 'Dismiss', exact: true }) });
  for (const hint of [
    'Retry generation after the model is ready.',
    'Retry generation after the model is ready. Confirm that the selected voice model is installed and its reference clip can be read. The existing transcript remains editable while the model problem is resolved. No cue edits need to be discarded, and generation can be retried when the local engine is available again.',
  ]) {
    generationFailure = { reason: 'The voice model could not generate this dub.', hint };
    await revealSetup();
    await page.getByRole('button', { name: 'Generate dubbing · 2 new clips', exact: true }).click();
    await generationNotice.getByText(hint, { exact: true }).waitFor();
    await revealCue('long-90');
    await assertTimelineCueVisible('long-90');
  }
  await generationNotice.getByRole('button', { name: 'Dismiss', exact: true }).click();
  await generationNotice.waitFor({ state: 'hidden' });
  await revealCue('long-0');
  await assertTimelineCueVisible('long-0');
  // A mix failure carries the row index even when the backend omits its ID.
  generationFailure = { error_code: 'dub_speech_missing', segment: 90 };
  await revealSetup();
  await page.getByRole('button', { name: 'Generate dubbing · 2 new clips', exact: true }).click();
  await generationNotice.getByRole('button', { name: /^Segment 91 of / }).click({ timeout: 5000 });
  await assertTimelineCueVisible('long-90');
  assert.equal(
    await page.locator('[data-dub-row-id="long-90"] [data-segment-options-trigger]').getAttribute('aria-expanded'),
    'true',
  );
  const failedCueInspector = page.getByRole('dialog');
  await failedCueInspector.getByRole('spinbutton', { name: 'Start', exact: true }).waitFor();
  await page.keyboard.press('Escape');
  await failedCueInspector.waitFor({ state: 'hidden' });
  await generationNotice.getByRole('button', { name: 'Dismiss', exact: true }).click();
  generationFailure = null;
  await page.setViewportSize({ width: 1400, height: 900 });
  await page.evaluate(() => sessionStorage.setItem('voicestudio.test.reset-dub', '1'));
  await page.reload();
  failTranscription = true;
  // A new project offers a link under Use link, beside Choose file.
  await sourcePanel
    .locator('summary')
    .filter({ hasText: /^Use link$/ })
    .click();
  await page
    .getByRole('textbox', { name: /paste a video URL/ })
    .fill('https://example.com/movie.mp4');
  await page
    .locator('details:has(input[type=url]) details > summary')
    .filter({ hasText: /^Advanced$/ })
    .click();
  await page.getByRole('switch', { name: 'Download available captions', exact: true }).click();
  await page.getByLabel('Choose a cookies.txt export', { exact: true }).setInputFiles({
    name: 'large.txt',
    mimeType: 'text/plain',
    buffer: Buffer.alloc(1024 * 1024 + 1),
  });
  await page.getByText('The cookie export must be 1 MB or smaller.', { exact: true }).waitFor();
  await page.getByLabel('Choose a cookies.txt export', { exact: true }).setInputFiles({
    name: 'cookies.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('# Netscape HTTP Cookie File\nfixture-secret'),
  });
  const ingestResponse = page.waitForResponse('**/api/dub/ingest-url');
  await page.getByRole('button', { name: 'Ingest', exact: true }).click();
  await ingestResponse;
  assert.equal(urlRequest.fetch_subs, true);
  assert.equal(urlRequest.cookie_file, '# Netscape HTTP Cookie File\nfixture-secret');
  assert.equal(await page.getByText('cookies.txt', { exact: true }).count(), 0);
  assert.equal(
    await page.evaluate(() => JSON.stringify(localStorage).includes('fixture-secret')),
    false,
  );
  await page.getByRole('button', { name: 'Retry', exact: true }).waitFor();
  const attempts = transcriptionCalls;
  await page.reload();
  await page.getByRole('button', { name: 'Retry', exact: true }).waitFor();
  assert.equal(transcriptionCalls, attempts);
  failTranscription = false;
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
  await waitForSegmentText(0, 'Hello there');
  assert.equal(transcriptionCalls, attempts + 1);

  // Issue navigation must reach unmounted rows, not just the visible transcript.
  await page.evaluate(async () => {
    const { dubSession } = await import('/src/features/dub/dub-session.ts');
    const segments = Array.from({ length: 1000 }, (_, index) => ({
      id: `issue-nav-${index}`,
      start: index * 2,
      end: index * 2 + 1,
      text: `Transcript line ${index + 1}`,
      text_original: `Transcript line ${index + 1}`,
    }));
    segments[3].plan = { status: 'tight', est_dur_s: 1.2, available_s: 1, est_overrun_s: 0.2 };
    segments[499].plan = { status: 'impossible', est_dur_s: 3, available_s: 1, est_overrun_s: 2 };
    segments[995].fit_status = { status: 'overflows', overflow_s: 1 };
    dubSession.setState((current) => ({
      ...current,
      segments,
      duration: 2000,
      phase: 'editing',
      tracks: [],
    }));
  });
  const issues = page.getByRole('group', { name: 'Transcript issues', exact: true });
  const nextIssue = issues.getByRole('button', { name: 'Next issue', exact: true });
  const previousIssue = issues.getByRole('button', { name: 'Previous issue', exact: true });
  await issues.getByText('Flagged segments: 3', { exact: true }).waitFor();
  assert.equal(await page.locator('[data-dub-row-id="issue-nav-995"]').count(), 0);
  const waitForIssue = (id) =>
    page.waitForFunction((targetId) => {
      const row = document.querySelector(`[data-dub-row-id="${targetId}"]`);
      if (!row || row.getAttribute('aria-current') !== 'true') return false;
      const rect = row.getBoundingClientRect();
      const scroll = row.closest('.studio-scrollbar')?.getBoundingClientRect();
      const controls = document
        .querySelector('[aria-label="Transcript issues"]')
        ?.getBoundingClientRect();
      return (
        scroll &&
        controls &&
        rect.top >= Math.max(scroll.top, controls.bottom) &&
        rect.bottom <= scroll.bottom
      );
    }, id);
  await nextIssue.focus();
  await nextIssue.press('Enter');
  await waitForIssue('issue-nav-3');
  assert.equal(await nextIssue.evaluate((button) => button === document.activeElement), true);
  await issues.getByText('Issue 1 of 3', { exact: true }).waitFor();
  await previousIssue.click();
  await waitForIssue('issue-nav-995');
  await issues.getByText('Issue 3 of 3', { exact: true }).waitFor();
  assert.ok((await segmentRows.count()) < 60, 'issue navigation must preserve virtualization');
  await nextIssue.click();
  await waitForIssue('issue-nav-3');
  await nextIssue.click();
  await waitForIssue('issue-nav-499');
  // A resolved current row is still the cursor: next must advance, not skip.
  await page.evaluate(async () => {
    const { editDubSegment } = await import('/src/features/dub/dub-session.ts');
    editDubSegment('issue-nav-499', { text: 'Shorter line' });
  });
  await issues.getByText('Flagged segments: 2', { exact: true }).waitFor();
  await nextIssue.click();
  await waitForIssue('issue-nav-995');
  await page.evaluate(async () => {
    const { dubSession } = await import('/src/features/dub/dub-session.ts');
    dubSession.setState((current) => ({ ...current, phase: 'generating' }));
  });
  assert.equal(await nextIssue.isDisabled(), true);
  assert.equal(await previousIssue.isDisabled(), true);
  await page.evaluate(async () => {
    const { dubSession } = await import('/src/features/dub/dub-session.ts');
    dubSession.setState((current) => ({
      ...current,
      phase: 'editing',
      segments: current.segments.map(({ plan, fit_status, ...segment }) => segment),
    }));
  });
  await page.getByText('Flagged segments: 0', { exact: true }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Next issue', exact: true }).count(), 0);
  assert.equal(await page.getByRole('button', { name: 'Previous issue', exact: true }).count(), 0);

  // A later successful translation clears the scalar error, but an earlier
  // language's failure must remain discoverable when switching back to it.
  await page.evaluate(async () => {
    const { dubSession, setDubTarget } = await import('/src/features/dub/dub-session.ts');
    dubSession.setState((current) => ({
      ...current,
      segments: current.segments.map((segment, index) =>
        index === 123
          ? {
              ...segment,
              translate_error: undefined,
              translate_errors: { fr: 'French translation failed' },
              translations: { de: 'Guten Tag' },
            }
          : segment,
      ),
    }));
    setDubTarget('German', 'de');
  });
  await page.getByText('Flagged segments: 0', { exact: true }).waitFor();
  await page.evaluate(async () => {
    const { setDubTarget } = await import('/src/features/dub/dub-session.ts');
    setDubTarget('French', 'fr');
  });
  await issues.getByText('Flagged segments: 1', { exact: true }).waitFor();
  await nextIssue.click();
  await waitForIssue('issue-nav-123');
  const translationRow = page.locator('[data-dub-row-id="issue-nav-123"]');
  await translationRow.locator('[title*="French translation failed"]').waitFor();
  await page.evaluate(async () => {
    const { setDubTarget } = await import('/src/features/dub/dub-session.ts');
    setDubTarget('German', 'de');
  });
  await page.getByText('Flagged segments: 0', { exact: true }).waitFor();
  assert.equal(await translationRow.locator('[title*="French translation failed"]').count(), 0);
  await page.evaluate(async () => {
    const { setDubTarget } = await import('/src/features/dub/dub-session.ts');
    setDubTarget('French', 'fr');
  });
  await issues.getByText('Issue 1 of 1', { exact: true }).waitFor();
  await page.evaluate(async () => {
    const { applyDubTranslationRows } = await import('/src/features/dub/dub-session.ts');
    applyDubTranslationRows('fr', [
      {
        id: 'issue-nav-123',
        index: 123,
        start: 246,
        end: 247,
        before: 'Transcript line 124',
        after: 'Bonjour',
        matched: true,
      },
    ]);
  });
  await page.getByText('Flagged segments: 0', { exact: true }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Next issue', exact: true }).count(), 0);
  assert.equal(await translationRow.locator('[title*="French translation failed"]').count(), 0);
  // Saved copies can share both the source job and every cue ID.
  const currentSelection = translationRow.getByRole('checkbox').first();
  await currentSelection.check();
  const transcriptScroll = page.locator('[data-slot="dub-transcript-scroll"]');
  const selectedRowScroll = await transcriptScroll.evaluate((node) => node.scrollTop);
await page.locator('[data-slot="dub-transcript-toolbar"]').getByRole('button', { name: 'More actions', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Paste Translation', exact: true }).click();
  const pasteDraft = page.getByRole('textbox', { name: 'Paste a translation', exact: true });
  await pasteDraft.fill('Translation for the previous project only');
  const savedCopy = await page.evaluate(async () => {
    const { dubSession } = await import('/src/features/dub/dub-session.ts');
    const { projectPayload } = await import('/src/features/projects/project-format.ts');
    const { queryClient } = await import('/src/lib/query.ts');
    const copy = { ...projectPayload(dubSession.state, 'Saved copy'), id: 'same-job-copy' };
    queryClient.setQueryData(['projects'], [copy]);
    return copy;
  });
  await page.route('**/api/projects/same-job-copy', (route) => route.fulfill({ json: savedCopy }));
  await switchProject.click();
  await page.getByRole('button', { name: /^Saved copy/ }).click();
  await page.getByRole('button', { name: 'Confirm', exact: true }).click();
  await page.waitForFunction(async () => {
    const { dubSession } = await import('/src/features/dub/dub-session.ts');
    return dubSession.state.project?.id === 'same-job-copy';
  });
  await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Switch project');
  assert.equal(await pasteDraft.count(), 0);
  // The saved copy must not inherit the previous project's draft text.
await page.locator('[data-slot="dub-transcript-toolbar"]').getByRole('button', { name: 'More actions', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Paste Translation', exact: true }).click();
  assert.equal(await pasteDraft.inputValue(), '');
  await transcriptScroll.evaluate((node, top) => { node.scrollTop = top; }, selectedRowScroll);
  assert.equal(await currentSelection.isChecked(), false);
  assert.deepEqual(errors, []);
  assert.deepEqual(vidstackWarnings, []);
  if (video) assert.equal(mediaHeadRequests, 0);
  if (process.env.VOICESTUDIO_SCREENSHOT)
    await page.screenshot({ path: process.env.VOICESTUDIO_SCREENSHOT });
  // Project actions share the title bar: one row, with nothing overlapping when narrow.
  const viewport = page.viewportSize();
  for (const width of [viewport.width, 900, 640]) {
    await page.setViewportSize({ width, height: viewport.height });
    await page.waitForTimeout(200);
    const titlebar = page.locator('[data-slot="workspace-header"]').filter({
      has: page.locator('[data-slot="dub-project-navigation"]'),
    });
    const boxes = await titlebar.locator('button:visible, a:visible').evaluateAll((items) =>
      items.map((item) => {
        const { left, right, width } = item.getBoundingClientRect();
        const label = item.getAttribute('aria-label') || item.getAttribute('title') || item.textContent?.trim();
        return { left, right, width, label };
      }),
    );
    boxes.sort((a, b) => a.left - b.left);
    assert.ok(boxes.length >= 4, `title bar actions missing at ${width}px`);
    boxes.forEach((box, index) => {
      assert.ok(box.width >= 24, `title bar action ${JSON.stringify(box.label)} squeezed to ${box.width}px at ${width}px`);
      assert.ok(
        !index || box.left >= boxes[index - 1].right - 1,
        `title bar actions overlap at ${width}px: ${JSON.stringify(boxes)}`,
      );
    });
  }
  await page.setViewportSize(viewport);
  // The recovery panel's picker must target the newly mounted import input.
  await page.evaluate(() => {
    sessionStorage.setItem('voicestudio.test.timeline-draft', JSON.stringify({
      jobId: 'fixture',
      phase: 'transcribing',
      segments: [],
      filename: 'old.wav',
      inputType: 'audio',
    }));
  });
  await page.reload();
  const recoveryFile = page.locator('[data-slot="dub-transcript-scroll"]')
    .getByRole('button', { name: 'Change file', exact: true });
  const [chooser] = await Promise.all([page.waitForEvent('filechooser'), recoveryFile.click()]);
  await chooser.setFiles({ name: 'replacement.wav', mimeType: 'audio/wav', buffer: wave });
  await page.waitForFunction(async () => {
    const { dubInputSelection } = await import('/src/features/dub/dub-input-selection.ts');
    return dubInputSelection.state.media?.name === 'replacement.wav';
  });
  assert.deepEqual(errors, []);
  console.log(
    'PASS: dub upload, streamed transcription, subtitle import, translate, edit, reload recovery, generate, export readiness, long virtualized timeline visibility, error-notice resizing and dismissal, and URL import',
  );
} finally {
  await browser.close();
}
