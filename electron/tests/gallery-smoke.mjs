import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { wave } from './test-wave.mjs';
const browser = await chromium.launch({
  ...(process.env.PLAYWRIGHT_EXECUTABLE_PATH
    ? { executablePath: process.env.PLAYWRIGHT_EXECUTABLE_PATH }
    : { channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge' }),
  headless: true,
});
try {
  const page = await browser.newPage();
  await page.addInitScript(() => {
    localStorage.setItem('voicestudio.setup.complete.v1', '1');
  });
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  const item = {
    id: 'warm',
    name: 'Warm narrator',
    instruct: 'Warm, clear narration',
    language: 'English',
    facets: {},
    attrs: {},
  };
  let uses = 0;
  let previews = 0;
  let searches = [];
  await page.route('**/api/archetypes/categories', (route) =>
    route.fulfill({ json: [{ id: 'narration', name: 'Narration' }] }),
  );
  await page.route('**/api/archetypes?*', (route) => {
    const params = new URL(route.request().url()).searchParams;
    searches.push(params);
    const offset = Number(params.get('offset'));
    if (params.get('q') === 'unmatched phrase')
      return route.fulfill({ json: { items: [], total: 0, offset, limit: 60 } });
    return route.fulfill({
      json: {
        items: [
          { ...item, id: offset ? 'second' : 'warm', name: offset ? 'Second narrator' : item.name },
        ],
        total: 2,
        offset,
        limit: 60,
      },
    });
  });
  await page.route('**/api/archetypes/warm/preview', (route) => {
    previews++;
    return route.fulfill({ contentType: 'audio/wav', body: wave });
  });
  await page.route('**/api/archetypes/warm/use', (route) => {
    uses++;
    return route.fulfill({ json: { profile_id: 'saved', name: item.name } });
  });
  await page.route('**/api/profiles', (route) =>
    route.fulfill({
      json: [
        {
          id: 'saved',
          name: item.name,
          kind: 'design',
          seed: 1234,
          language: 'English',
          vd_states: '{"Gender":"Female"}',
        },
      ],
    }),
  );
  const base = process.env.VOICESTUDIO_UI_URL || 'http://localhost:3902';
  await page.goto(base + '/#/gallery');
  await page.getByRole('heading', { name: item.name }).waitFor();
  await page.getByRole('button', { name: 'Favorites', exact: true }).click();
  const empty = page.getByRole('heading', { name: 'No favorites yet' });
  await empty.waitFor();
  await empty.locator('..').getByRole('button', { name: 'Archetypes' }).press('Enter');
  const search = page.getByRole('searchbox');
  assert.ok(await search.evaluate((input) => document.activeElement === input));
  await page.getByRole('heading', { name: item.name }).waitFor();
  const filters = page.getByRole('button', { name: 'Filters', exact: true });
  const narration = page.getByRole('button', { name: 'Narration', exact: true });
  assert.equal(await narration.isVisible(), false);
  const noMatches = page.getByRole('heading', { name: 'No voices match these filters.' });
  const reset = noMatches.locator('..').getByRole('button', { name: 'Reset', exact: true });
  await search.fill('unmatched phrase');
  await reset.press('Enter');
  assert.ok(await search.evaluate((input) => document.activeElement === input));
  assert.equal(uses, 0);
  assert.equal(previews, 0);
  await filters.press('Enter');
  await narration.click();
  await page.keyboard.press('Escape');
  await narration.waitFor({state: 'hidden'});
  assert.ok(await filters.evaluate((button) => document.activeElement === button));
  await page.waitForTimeout(250);
  assert(searches.some((params) => params.get('use_case') === 'narration'));
  await page.getByRole('searchbox').fill('Warm');
  await page.waitForTimeout(400);
  assert(searches.some((params) => params.get('q') === 'Warm'));
  assert.equal(await page.getByRole('button', { name: 'Load more', exact: true }).count(), 0);
  await page.getByRole('heading', { name: 'Second narrator' }).waitFor();
  await page.getByRole('button', { name: 'Favorite: Second narrator', exact: true }).click();
  await page.getByRole('button', { name: 'Favorites', exact: true }).click();
  await page.getByRole('heading', { name: 'Second narrator' }).waitFor();
  assert.equal(await page.getByRole('heading', { name: 'Warm narrator', exact: true }).count(), 0);
  await page.reload();
  await page.getByRole('button', { name: 'Favorites', exact: true }).click();
  await page.getByRole('heading', { name: 'Second narrator' }).waitFor();
  await page.getByRole('button', { name: 'Favorites', exact: true }).click();
  await filters.click();
  await page.locator('summary').filter({ hasText: 'Gender' }).click();
  await page.getByRole('button', { name: 'female', exact: true }).click();
  await page.keyboard.press('Escape');
  await page.waitForTimeout(200);
  assert(searches.some((params) => params.get('gender') === 'female'));
  await page.getByRole('button', { name: 'Reset', exact: true }).click();

  await page.getByRole('button', { name: 'Preview voice', exact: true }).first().click();
  await page.waitForFunction(() =>
    [...document.querySelectorAll('audio')].some((audio) => !audio.paused && audio.currentTime > 0.25),
  );
  const preview = page.locator('article').first().locator('[data-preview-state]');
  assert.equal(await preview.getAttribute('data-preview-state'), 'playing');
  await preview.click();
  await page.locator('[data-preview-state=paused]').waitFor({timeout: 3000});
  await page.getByRole('button', { name: 'Use voice', exact: true }).first().click();
  await page.waitForURL('**/#/design');
  assert.equal(uses, 1);
  // The seed field lives in the collapsed "Details" section of the design page.
  await page.locator('summary').filter({ hasText: 'Details' }).click();
  assert.equal(await page.getByRole('spinbutton', { name: 'Seed' }).inputValue(), '1234');
  await page.goto(base + '/#/gallery');
  await page.getByRole('heading', { name: item.name }).waitFor();
  await page.route('**/api/archetypes/warm/preview', (route) =>
    route.fulfill({ status: 404, body: 'missing' }),
  );
  await page.getByRole('button', { name: 'Preview voice', exact: true }).first().click();
  await page.getByRole('button', { name: 'Playback unavailable · Retry', exact: true }).waitFor();
  let release;
  const pending = new Promise((resolve) => {
    release = resolve;
  });
  let started = false;
  await page.route('**/api/archetypes/warm/use', async (route) => {
    started = true;
    await pending;
    await route.fulfill({ json: { profile_id: 'saved', name: item.name } }).catch(() => {});
  });
  await page.getByRole('button', { name: 'Use voice', exact: true }).first().click();
  await page.waitForTimeout(100);
  assert(started);
  const cloneLink = page.getByRole('link', { name: 'Clone', exact: true });
  if (!(await cloneLink.isVisible())) await page.getByRole('button', { name: 'Voice', exact: true }).click();
  await cloneLink.click();
  await page.waitForURL('**/#/clone');
  await page.getByRole('button', { name: 'Use voice', exact: true }).first().waitFor({ state: 'detached' });
  // React flushes the unmount cleanup (which aborts the pending save) just after the page detaches.
  await page.waitForTimeout(100);
  release();
  await page.waitForTimeout(250);
  assert(
    page.url().endsWith('/#/clone'),
    'Late save must not navigate away from the chosen workspace ' + page.url(),
  );
  assert.deepEqual(errors, []);
  console.log(
    'PASS: gallery categories, search, pagination, native audio preview and design-profile handoff',
  );
} finally {
  await browser.close();
}
