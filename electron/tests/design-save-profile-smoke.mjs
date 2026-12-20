import { launchSmokeBrowser, openMockedPage } from './smoke-api-mock.mjs';
import assert from 'node:assert/strict';

// Saving a designed voice confirms it: the form only clears its name field, so
// without the toast the save looked like nothing happened.
const BASE = process.env.VOICESTUDIO_UI_URL || 'http://localhost:3912';
const browser = await launchSmokeBrowser();
try {
  const created = [];
  let mappings = 0;
  let finishSave;
  const pendingSave = new Promise((resolve) => { finishSave = resolve; });
  const page = await openMockedPage(browser, {
    viewport: { width: 1280, height: 860 },
    fixtures: {
      '/api/personalities': [{ id: 'narrator', name: 'Narrator', instruct: 'low pitch' }],
      '/api/history': [{ id: 'recent', mode: 'design', text: 'Recent take', created_at: 1735689600 }],
      '/api/projects': [],
      '/api/export/history': [],
      '/api/longform/jobs': { jobs: [] },
    },
    handle: (route, request, path) => {
      if (path === '/api/design/describe') {
        mappings += 1;
        return mappings === 1
          ? route.fulfill({ status: 503, json: { detail: 'Unavailable' } })
          : route.fulfill({ json: { attrs: { Gender: 'female' }, matched: ['female'], unmatched: [] } });
      }
      if (path !== '/api/profiles') return false;
      if (request.method() === 'POST') {
        return (async () => {
          const form = await new Response(request.postDataBuffer(), {
            headers: { 'content-type': request.headers()['content-type'] },
          }).formData();
          const profile = {
            id: 'designed-profile',
            name: String(form.get('name') || ''),
            kind: 'design',
            language: 'English',
          };
          await pendingSave;
          created.push(profile);
          return route.fulfill({ json: profile });
        })();
      }
      if (request.method() === 'GET') return route.fulfill({ json: created });
      return false;
    },
  });
  await page.setViewportSize({ width: 640, height: 540 });
  await page.goto(`${BASE}/#/personas`);
  await page.locator('[data-slot="workspace-content"]:visible').getByRole('button', { name: 'Design', exact: true }).click({ timeout: 4500 });
  await page.waitForURL('**/#/design');
  await page.setViewportSize({ width: 1280, height: 860 });
  await page.locator('#voice-description').fill('female');
  const retry = page.getByRole('button', { name: 'Retry', exact: true });
  await retry.waitFor({ timeout: 4000 });
  assert.ok(await retry.evaluate(el => !el.closest('.sr-only')), 'Mapping retry must be visible');
  const mapped = page.waitForResponse(response => response.url().endsWith('/design/describe') && response.ok(), { timeout: 4000 });
  await retry.click();
  await mapped;
  assert.equal(mappings, 2);
  const presets = page.locator('details').filter({ hasText: 'Starting points' }).first();
  await presets.waitFor();
  assert.equal(await presets.evaluate(el => el.open), false);
  await presets.locator('summary').click();
  await presets.getByRole('button', { name: 'Narrator', exact: true }).click();
  assert.equal(await presets.evaluate(el => el.open), false);
  await presets.locator('summary').click();
  await presets.getByRole('button', { name: 'Authoritative', exact: true }).click();
  assert.equal(await presets.evaluate(el => el.open), false);
  assert(await page.locator('#design-script').evaluate(el => document.activeElement === el));
  const gender = page.locator('[data-slot="secondary-sidebar"] fieldset').filter({hasText:'Gender'}).first();
  await gender.getByRole('button', {name:/^female$/i}).click({timeout:3000});
  assert.equal(await gender.getByRole('button', {name:/^female$/i}).getAttribute('aria-pressed'), 'true');
  await page.getByRole('textbox', { name: 'Profile name' }).fill('Release voice');
  await page.getByRole('button', { name: 'Save as voice profile' }).click();
  const saving = page.getByRole('button', { name: 'Saving…', exact: true });
  await saving.waitFor({ timeout: 3000 });
  assert.equal(await saving.getAttribute('aria-busy'), 'true');
  assert.ok(await saving.isDisabled());
  finishSave();
  await page.locator('[data-sonner-toast]', { hasText: 'Voice profile saved.' }).waitFor();
  assert.equal(created.length, 1);
  assert.equal(await page.getByRole('textbox', { name: 'Profile name' }).inputValue(), '');
  await page.setViewportSize({ width: 960, height: 680 });
  const sidebar = page.locator('[data-slot="secondary-sidebar"]');
  await sidebar.getByRole('tab', { name: 'Saved', exact: true }).click();
  await sidebar.getByRole('button', { name: 'Collapse pane', exact: true }).click();
  const changeVoice = page.locator('button[aria-description="Change voice"]');
  await changeVoice.focus();
  await changeVoice.press('Enter');
  const voice = page.locator('[data-slot=popover-content]').getByRole('button', { name: 'Release voice', exact: true });
  await voice.waitFor({ timeout: 4000 });
  assert(await voice.evaluate((el) => el === document.activeElement), 'Keyboard focus enters the saved voice list');
  await voice.press('Enter');
  await voice.waitFor({ state: 'hidden' });
  await changeVoice.press('Enter');
  assert.equal(await voice.getAttribute('aria-pressed'), 'true');
  await page.getByRole('button', { name: 'Edit voice profile: Release voice' }).click();
  const editor = page.locator('[data-slot=workspace-pane]');
  await editor.locator('form input[required]').waitFor();
  const save = editor.locator('button[type=submit]').last();
  assert(await save.evaluate(el => el.getBoundingClientRect().bottom <= innerHeight));
  await editor.getByText('Details', { exact: true }).click();
  assert(await save.evaluate(el => el.getBoundingClientRect().bottom <= innerHeight));
  await editor.getByLabel('Style', { exact: true }).fill('Warm');
  await editor.getByRole('button', { name: 'Cancel', exact: true }).last().click();
  await page.setViewportSize({ width: 900, height: 720 });
  await page.getByTitle('Show recent takes').click();
  const pane = page.locator('[data-slot=workspace-pane]');
  await pane.waitFor();
  const surface = await pane.evaluate((el) => {
    const style = getComputedStyle(el);
    const context = document.createElement('canvas').getContext('2d');
    context.fillStyle = style.backgroundColor;
    context.fillRect(0, 0, 1, 1);
    return { position: style.position, alpha: context.getImageData(0, 0, 1, 1).data[3] };
  });
  assert.deepEqual(surface, { position: 'absolute', alpha: 255 });
  console.log('design save profile smoke passed');
} finally {
  await browser.close();
}
