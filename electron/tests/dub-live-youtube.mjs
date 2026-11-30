// Explicit live smoke. Start the QA backend and renderer first (docs/electron-dubbing.md).
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtemp, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { _electron as electron } from 'playwright';

const renderer = process.env.VOICESTUDIO_UI_URL;
assert(
  renderer && process.env.OMNIVOICE_DATA_DIR && process.env.OMNIVOICE_PORT,
  'Set VOICESTUDIO_UI_URL, OMNIVOICE_PORT and an isolated OMNIVOICE_DATA_DIR',
);
const tempRoot = resolve(tmpdir());
const output = await mkdtemp(join(tempRoot, 'voicestudio-dub-live-'));
const movie = join(output, 'dub.mp4');
const main = fileURLToPath(new URL('../out/main/index.js', import.meta.url));
let app;
try {
  app = await electron.launch({
    args: [main, '--user-data-dir=' + join(output, 'profile')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: renderer,
      VOICESTUDIO_ALLOW_MULTIPLE_INSTANCES: '1',
      VOICESTUDIO_ELECTRON_PROXY_PORT: '0',
      OMNIVOICE_DATA_DIR: resolve(process.env.OMNIVOICE_DATA_DIR),
    },
  });
  const origin = new URL(renderer).origin;
  const page =
    app.windows().find((window) => new URL(window.url() || 'about:blank').origin === origin) ||
    (await app.firstWindow());
  await page.waitForURL((url) => url.origin === origin, { timeout: 30000 });
  await page.evaluate(() => {
    localStorage.setItem('voicestudio.setup.complete.v1', '1');
    localStorage.setItem(
      'voicestudio.setup.analytics-consent.v1',
      JSON.stringify({ enabled: false }),
    );
    localStorage.setItem('voicestudio.locale', 'en');
    location.hash = '/dub';
  });
  await page.reload();
  const timeout = 300000;
  await page.getByText('Use link', { exact: true }).click();
  await page.locator('input[type=url]').fill('https://www.youtube.com/watch?v=jNQXAC9IVRw');
  await page.locator('details:has(input[type=url]) details > summary').last().click();
  const captions = page.getByRole('switch', { name: 'Download available captions' });
  if ((await captions.getAttribute('aria-checked')) !== 'true') await captions.click();
  await page.getByRole('button', { name: 'Ingest', exact: true }).click();
  await page.locator('article[data-dub-row-id]').first().waitFor({ timeout });
  const draft = () =>
    page.evaluate(() => JSON.parse(localStorage.getItem('voicestudio.dub.session.v1')));
  await page.waitForFunction(() => {
    const saved = JSON.parse(localStorage.getItem('voicestudio.dub.session.v1') ?? 'null');
    return Boolean(saved?.sourceLang && saved.segments?.length);
  }, undefined, { timeout });
  const imported = await draft();
  assert.equal(imported.sourceLang, 'en');
  assert.match(imported.filename, /zoo/i);
  assert.match(imported.segments.map((cue) => cue.text).join(' '), /elephant/i);
  // A fresh project has one target, so the toolbar picker is not rendered:
  // choose the language with Project setup's primary "Dub into" picker.
  const setup = page.getByRole('button', { name: 'Project setup', exact: true });
  if ((await setup.getAttribute('aria-expanded')) === 'false') await setup.click();
  await page.getByRole('button', { name: /^Dub into\b/ }).first().click();
  await page.getByRole('option', { name: 'Spanish', exact: true }).click();
  await page.getByRole('button', { name: 'Translate every segment', exact: true }).click();
  const importedIds = imported.segments.map((cue) => cue.id);
  await page.waitForFunction(
    (ids) => {
      const cues = JSON.parse(localStorage.getItem('voicestudio.dub.session.v1')).segments;
      // Every imported cue, by id, must carry its own Spanish translation.
      return ids.every((id) => cues.find((cue) => cue.id === id)?.translations?.es?.trim());
    },
    importedIds,
    { timeout },
  );
  await page.locator('[data-slot="dub-generation-plan"] button').last().click();
  const ready = page.locator('[data-slot="dub-monitor"]');
  const dubbed = ready.locator('video[src*="preview-video"][src*="lang=es"]');
  await dubbed.waitFor({ timeout });
  assert.equal(await ready.locator('audio,video').count(), 1);
  await page.waitForFunction(
    () => document.querySelector('[data-slot="dub-monitor"] video')?.readyState > 0,
    undefined,
    { timeout: 15000 },
  );
  const starting = await dubbed.evaluate((video) => {
    const state = { time: video.currentTime, source: video.currentSrc };
    void video.play().catch(() => {});
    return state;
  });
  await page.waitForFunction(
    (start) => {
      const video = document.querySelector('[data-slot="dub-monitor"] video');
      return video?.currentSrc === start.source && !video.paused && video.currentTime > start.time + 0.15;
    },
    starting,
    { timeout: 15000 },
  );
  await dubbed.evaluate((video) => video.pause());
  await app.evaluate(({ dialog }, path) => {
    dialog.showSaveDialog = async () => ({ filePath: path, canceled: false });
  }, movie);
  // The temp export must not land in the persistent export history.
  await page.route('**/api/export/record', (route) => route.fulfill({ json: { ok: true } }));
  await ready.getByRole('button', { name: 'Export', exact: true }).click();
  await page
    .locator('details')
    .filter({ has: page.locator('summary').filter({ hasText: 'Export options' }) })
    .getByRole('button', { name: 'Save…', exact: true })
    .last()
    .click();
  await page.getByText(/dub\.mp4$/).waitFor({ timeout });
  assert((await stat(movie)).size > 1000);
  const probe = spawnSync(process.env.VOICESTUDIO_QA_FFPROBE || 'ffprobe', [
    '-v', 'error', '-show_format', '-show_streams', '-of', 'json', movie,
  ], { encoding: 'utf8', timeout: 15000, killSignal: 'SIGKILL' });
  assert.notEqual(probe.error?.code, 'ETIMEDOUT', 'FFprobe timed out while inspecting the export');
  assert.equal(probe.status, 0, 'FFprobe could not read the exported file. Check VOICESTUDIO_QA_FFPROBE or PATH.');
  const info = JSON.parse(probe.stdout);
  assert.match(info.format?.tags?.major_brand || '', /^(?:isom|iso[2-9]|mp4[12])$/, 'Export is not an MP4');
  assert.ok(info.streams?.some((stream) =>
    stream.codec_type === 'video' && !stream.disposition?.attached_pic,
  ), 'Export has no video stream');
  assert.ok(info.streams?.some((stream) =>
    stream.codec_type === 'audio' && stream.tags?.language === 'spa',
  ), 'Export has no Spanish audio stream');
  console.log('Passed live Electron import, translation, generation, playback and export.', basename(movie));
} finally {
  try {
    await app?.close();
  } finally {
    if (process.env.VOICESTUDIO_KEEP_SMOKE_ARTIFACTS === '1') {
      console.log('Smoke artifacts were kept in the configured temp directory under', basename(output));
    } else if (dirname(output) === tempRoot) {
      await rm(output, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
    }
  }
}
