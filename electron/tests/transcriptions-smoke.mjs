import { openSettingsSection } from './settings-disclosures.mjs';
import { readFileSync } from 'node:fs';
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { wave } from './test-wave.mjs';
const browser = await chromium.launch({
  ...(process.env.PLAYWRIGHT_BUNDLED === '1' ? {} : { channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge' }),
  headless: true,
});
try {
  const page = await browser.newPage();
  await page.addInitScript(() => {
    localStorage.setItem('voicestudio.setup.complete.v1', '1');
    Object.defineProperty(navigator.mediaDevices, 'enumerateDevices', {
      configurable: true,
      value: async () => [
        {
          deviceId: 'fixture-mic',
          kind: 'audioinput',
          label: 'Studio microphone',
          groupId: 'fixture',
        },
      ],
    });
  });
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  const config = {
    auto: false,
    smart_cleanup: true,
    self_correction: true,
    preserve_technical: true,
    llm_ready: true,
  };
  const base = process.env.VOICESTUDIO_UI_URL || 'http://localhost:3902';
  await page.route('**/api/api/settings/dictation-refinement', (route) => {
    if (route.request().method() === 'PUT') Object.assign(config, route.request().postDataJSON());
    return route.fulfill({ json: config });
  });
  await page.goto(base + '/#/settings/models/dictation');
  await openSettingsSection(page, /^Dictation cleanup$/);
  const cleanup = page.getByRole('switch', { name: 'Dictation cleanup', exact: true });
  await cleanup.waitFor();
  const filler = page.getByRole('switch', { name: 'Remove filler words', exact: true });
  assert(await filler.isDisabled());
  await cleanup.click();
  await page.waitForTimeout(100);
  assert.equal(config.auto, true);
  assert(await filler.isEnabled());
  let dictationReady = false;
  let dictationInstalled = false;
  const installs = [];
  await page.route('**/api/dictation/readiness', (route) =>
    route.fulfill({
      json: {
        ready: dictationReady,
        missing: dictationReady
          ? null
          : {
              error: 'asr_model_missing',
              recommended: {
                repo_id: 'fixture/dictation',
                label: 'Fixture dictation',
                size_gb: 0.04,
                dictation_id: 'fixture-dictation',
              },
            },
      },
    }),
  );
  await page.route('**/api/dictation/models', (route) =>
    route.fulfill({
      json: {
        engine_available: true,
        can_import: true,
        models: [
          {
            id: 'fixture-dictation',
            repo_id: 'fixture/dictation',
            label: 'Fixture dictation',
            tag: 'streaming',
            recommended: true,
            size_gb: 0.04,
            languages: 'English',
            installed: dictationInstalled,
          },
        ],
      },
    }),
  );
  await page.route('**/api/dictation/prefs', (route) =>
    route.fulfill({ json: { enabled: true, model_id: 'fixture-dictation' } }),
  );
  await page.route('**/api/models/install', (route) => {
    installs.push(route.request().postDataJSON());
    dictationInstalled = true;
    dictationReady = true;
    return route.fulfill({ json: { status: 'started' } });
  });
  await page.route('**/api/models/install/status', (route) =>
    route.fulfill({ json: { jobs: [] } }),
  );
  let refine;
  const uploadBodies = [];
  await page.route('**/api/transcribe', (route) => {
    const body = route.request().postData();
    refine = body;
    uploadBodies.push(body);
    return route.fulfill({
      json: {
        text: 'um original',
        refined_text: 'Original.',
        language: 'en',
        timestamps_available: true,
        segments: [{ start: 0, end: 2, text: 'um original' }],
      },
    });
  });
  await page.goto(base + '/#/transcriptions');
  // Hash navigation reuses the Settings QueryClient. Reload so this workflow
  // exercises the readiness fixtures as a fresh app mount.
  await page.reload();
  await page.getByRole('button', { name: /Download Fixture dictation/ }).waitFor();
  assert.equal(await page.getByText('No transcripts saved yet').count(), 0);
  assert.equal(await page.getByRole('button', { name: 'Start dictation' }).count(), 0);
  assert.equal(await page.getByText('Input device', { exact: true }).count(), 0);
  await page.route('**/api/dictation/readiness?purpose=transcribe', (route) =>
    route.fulfill({ json: { ready: true } }),
  );
  await page.getByRole('button', { name: 'Accurate', exact: true }).click({ timeout: 3000 });
  await page.getByRole('button', { name: 'Upload audio or video', exact: true }).click({ trial: true });
  await page.getByRole('button', { name: 'Fast', exact: true }).click();
  assert.equal(await page.getByText('Fixture dictation', { exact: true }).count(), 1);
  assert.equal(installs.length, 0);
  await page.getByText('Fixture dictation', { exact: true }).click();
  const fileChoice = page.getByRole('option', { name: /Add model file/ });
  await fileChoice.waitFor();
  assert.equal(await page.getByText('Whisper Tiny', {exact:true}).count(), 0);
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: /Download Fixture dictation/ }).click();
  await page.getByRole('button', { name: 'Upload audio or video', exact: true }).click({ trial: true });
  assert.deepEqual(installs, [{ repo_id: 'fixture/dictation' }]);
  await page.locator('summary').filter({ hasText: 'Input device' }).click();
  await page.getByRole('combobox', { name: 'Input device', exact: true }).click();
  await page.getByRole('option', { name: 'Studio microphone', exact: true }).click();
  await page.getByRole('combobox', { name: 'Channels', exact: true }).click();
  await page.getByRole('option', { name: 'Mono', exact: true }).click();
  assert.match(
    await page.getByRole('combobox', { name: 'Input device', exact: true }).innerText(),
    /Studio microphone/,
  );

  const accept = await page.locator('input[type=file]').getAttribute('accept');
  assert.ok(accept?.includes('video/') && accept?.includes('.mp4'), 'file input accepts video');
  await page
    .locator('input[type=file]')
    .setInputFiles({ name: 'sample.wav', mimeType: 'audio/wav', buffer: wave });
  await page.getByText('Original.', { exact: true }).first().waitFor();
  assert(/name="refine"\r\n\r\ntrue/.test(refine));
  await page.locator('summary').filter({ hasText: 'Original transcript' }).click();
  await page.getByText('um original', { exact: true }).waitFor();
  const stored = await page.evaluate(() => JSON.parse(localStorage.getItem('omni_transcriptions')));
  assert.equal(stored[0].text, 'um original');
  assert.equal(stored[0].refined_text, 'Original.');
  await page
    .locator('summary')
    .filter({ hasText: /^Segments$/ })
    .click();
  await page.getByText(/0\.0s.*2\.0s/).waitFor();
  const sidebar = page.locator('[data-slot=secondary-sidebar]');
  await sidebar.getByRole('textbox').fill('unmatched phrase');
  await sidebar.locator('button[aria-expanded=true]').first().click();
  await page.getByRole('button', { name: 'Clear search', exact: true }).press('Enter');
  const expand = sidebar.locator('[data-slot=secondary-sidebar-expand]');
  assert.ok(await expand.evaluate((button) => document.activeElement === button));
  await expand.press('Enter');
  const search = sidebar.getByRole('textbox');
  await search.fill('unmatched phrase');
  await page.getByRole('button', { name: 'Clear search', exact: true }).press('Enter');
  assert.ok(await search.evaluate((input) => document.activeElement === input));
  const downloaded = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export all', exact: true }).click();
  const output = readFileSync(await (await downloaded).path(), 'utf8');
  assert.match(output, /\(en\)\nOriginal\./);
  await page.evaluate(() => {
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: async (text) => { window.copiedTranscript = text; } },
    });
  });
  await sidebar.getByRole('button', { name: /^Copy · Original/ }).click();
  assert.equal(await page.evaluate(() => window.copiedTranscript), 'Original.');
  await page.getByRole('article').getByRole('button', { name: 'Edit', exact: true }).click();
  const editor = page.getByRole('dialog');
  await editor.getByRole('button', { name: 'Compare', exact: true }).click();
  await editor.getByText('um original', { exact: true }).waitFor();
  await editor.getByRole('button', {name:'Search text…'}).click();
  await editor.getByPlaceholder('Search text…').fill('Original');
  await editor.getByPlaceholder('Replace with…').fill('A corrected line');
  await editor.getByRole('button', { name: /Replace all/ }).click();
  await editor.getByRole('button', { name: 'Copy', exact: true }).click();
  assert.equal(await page.evaluate(() => window.copiedTranscript), 'A corrected line.');
  assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem('omni_transcriptions'))[0].edited_text), undefined);
  await editor.getByRole('button', { name: 'Save', exact: true }).click();
  await page.reload();
  await page.getByRole('article').getByText('A corrected line.', { exact: true }).waitFor();
  await search.fill('um original');
  assert.equal(await sidebar.locator('mark').innerText(), 'um original');
  await search.press('Escape');
  assert.equal(await search.inputValue(), '');
  const edited = await page.evaluate(() => JSON.parse(localStorage.getItem('omni_transcriptions'))[0]);
  assert.equal(edited.refined_text, 'Original.');
  assert.equal(edited.text, 'um original');
  assert.deepEqual(edited.segments, stored[0].segments);

  await page
    .locator('input[type=file]')
    .setInputFiles({ name: 'sample.mp4', mimeType: 'video/mp4', buffer: wave });
  await page.waitForFunction(() => JSON.parse(localStorage.getItem('omni_transcriptions')).length === 2);
  assert.match(uploadBodies[uploadBodies.length - 1], /filename="sample\.mp4"/);
  await page.getByRole('button', { name: 'Clear all', exact: true }).click();
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  assert.equal(
    await page.evaluate(() => JSON.parse(localStorage.getItem('omni_transcriptions')).length),
    2,
  );
  await page.getByRole('button', { name: 'Clear all', exact: true }).click();
  await page.evaluate(() => {
    window.restoreStorageWrite = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key === 'omni_transcriptions') throw new Error('storage unavailable');
      return window.restoreStorageWrite.call(this, key, value);
    };
  });
  await page.getByRole('button', { name: 'Confirm', exact: true }).click();
  assert.equal(
    await page.evaluate(() => JSON.parse(localStorage.getItem('omni_transcriptions')).length),
    2,
  );
  await page.evaluate(() => {
    Storage.prototype.setItem = window.restoreStorageWrite;
  });
  await page.getByRole('button', { name: 'Confirm', exact: true }).click();
  assert.deepEqual(
    await page.evaluate(() => JSON.parse(localStorage.getItem('omni_transcriptions'))),
    [],
  );
  assert.deepEqual(errors, []);
  console.log(
    'PASS: dictation cleanup settings, disabled options, opted-in request and preserved raw/refined history',
  );
} finally {
  await browser.close();
}
