import { checkNarrowWorkspaces } from './narrow-workspaces.mjs';
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { DEFAULT_FIXTURES } from './fake-health-backend.mjs';
import { ROUTES as routes } from './fixtures/routes.mjs';

const base = process.env.VOICESTUDIO_UI_URL || 'http://localhost:3912';
const viewports = [
  { width: 1440, height: 900 },
  { width: 960, height: 900 },
  { width: 640, height: 720 },
];

const browser = await chromium.launch({ ...(process.env.PLAYWRIGHT_BUNDLED === '1' ? {} : { channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge' }), headless: true });
const context = await browser.newContext();
const page = await context.newPage();
const failures = [];

page.on('pageerror', (error) => failures.push(`page: ${error.message}`));
page.on('console', (message) => {
  if (message.type() === 'error') failures.push(`console: ${message.text()}`);
});
page.on('requestfailed', (request) => {
  if (!request.url().startsWith(base)) return;
  // Route transitions deliberately abort React Query reads owned by the view
  // being unmounted. Transport failures that were not cancelled still fail.
  if (request.failure()?.errorText === 'net::ERR_ABORTED') return;
  failures.push(`request: ${request.method()} ${request.url()} (${request.failure()?.errorText})`);
});
page.on('response', (response) => {
  if (response.status() < 500 || !response.url().startsWith(base)) return;
  failures.push(`response: ${response.status()} ${response.request().method()} ${response.url()}`);
});

try {
  // The GitHub star badge fetches the public star count; keep the smoke offline and deterministic.
  await page.route('https://api.github.com/**', (route) =>
    route.fulfill({ json: { stargazers_count: 1234 } }),
  );
  // Installed weights add disk usage and actions beside the name at the native minimum width.
  const engineName = 'OmniVoice (subprocess-isolated, killable on timeout)';
  const engineId = 'omnivoice-subprocess';
  const engine = {
    id: engineId,
    display_name: engineName,
    available: true,
    effective_device: 'cuda',
  };
  const model = {
    repo_id: 'k2-fsa/OmniVoice',
    label: 'OmniVoice weights',
    role: 'TTS',
    engines: [engineId],
    installed: true,
    supported: true,
    size_gb: 2.4,
    size_on_disk_bytes: 3267479530,
  };
  await page.route('**/api/engines', (route) =>
    route.fulfill({
      json: { ...DEFAULT_FIXTURES['/engines'], tts: { active: 'omnivoice', backends: [engine] } },
    }),
  );
  await page.route('**/api/models', (route) => route.fulfill({ json: { models: [model] } }));
  await page.addInitScript(() => {
    localStorage.setItem('voicestudio.setup.complete.v1', '1');
  });
  await page.goto(`${base}/#/`, { waitUntil: 'domcontentloaded' });

  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    for (const route of routes) {
      const start = failures.length;
      await page.evaluate((path) => {
        window.location.hash = path;
      }, route);
      // Settings reopens its last section, while the offline account fixture redirects to General.
      const expected = route === '/settings/account' ? '/settings/general' : route;
      const selector = route === '/settings'
        ? '[data-workspace-route^="/settings/"]'
        : `[data-workspace-route="${expected}"]`;
      await page.locator(`${selector} [data-slot=workspace-content]:visible`).waitFor();
      await page.evaluate(() => document.fonts.ready.then(() => new Promise((done) =>
        requestAnimationFrame(() => requestAnimationFrame(() => done(true))),
      )));

      assert.equal(
        await page.getByText('This tab hit a snag.', { exact: true }).count(),
        0,
        `${route} rendered the route recovery view at ${viewport.width}px`,
      );
      if (route === '/speech') {
        const workspace = page.locator(selector).locator('[data-slot=workspace-content]:visible');
        const script = workspace.locator('#speech-script');
        const action = workspace.locator('[data-slot=synthesis-dock] [data-testid=design-composer] button').last();
        await script.waitFor();
        await action.waitFor();
        for (const text of ['Short script', 'A long script.\n'.repeat(150)]) {
          await script.fill(text);
          await script.evaluate((el) => { el.scrollTop = el.scrollHeight; });
          const bounds = await workspace.boundingBox();
          const button = await action.boundingBox();
          const editor = await script.boundingBox();
          const gap = bounds.y + bounds.height - button.y - button.height;
          assert.ok(gap >= 0 && gap < 56, 'Speech action must stay at the bottom at ' + viewport.width);
          assert.ok(editor.y + editor.height <= button.y, 'Script must stay clear of speech controls');
        }
        await script.fill('');
      }
      if (route === '/music/create') {
        const music = page.locator(selector).locator('[data-slot=workspace-content]:visible');
        const lyrics = music.locator('#ace-lyrics');
        await lyrics.waitFor();
        const generate = music.locator('[data-slot=synthesis-dock] button[type=submit]');
        const editor = music.locator('[data-slot=music-editor]');
        const bounds = await music.boundingBox();
        for (const edge of [0, 1]) {
          await editor.evaluate((el, end) => { el.scrollTop = end * el.scrollHeight; }, edge);
          const button = await generate.boundingBox();
          const gap = bounds.y + bounds.height - button.y - button.height;
          assert.ok(gap >= 0 && gap < 56, `Generate must stay at the workspace bottom (gap ${gap}px)`);
        }
        const prompt = await music.locator('textarea[required]').boundingBox();
        const words = await lyrics.boundingBox();
        if (viewport.width === 1440) {
          assert.ok(words.x >= prompt.x + prompt.width, 'Wide music editors should share a row');
          assert.ok(words.x + words.width >= viewport.width - 72, 'Music should fill the workspace');
        }
        if (viewport.width === 640)
          assert.ok(words.y >= prompt.y + prompt.height, 'Narrow music editors should stack');
      }
      if (route === '/settings/models/tts') {
        const heading = page.getByRole('heading', { name: engineName, exact: true });
        await heading.waitFor();
        assert(
          (await heading.evaluate((element) => element.clientWidth)) >= 64,
          `OmniVoice heading squeezed at ${viewport.width}px`,
        );
      }
      if (route.startsWith('/settings/models/')) {
        const squeezed = await page
          .locator('[data-slot=model-row] h3:visible, [data-slot=model-line] h4:visible')
          .evaluateAll((headings) =>
            headings
              .filter((heading) => heading.textContent.trim().length > 12 && heading.clientWidth < 64)
              .map((heading) => heading.textContent),
          );
        assert.deepEqual(squeezed, [], `Model names squeezed at ${viewport.width}px on ${route}`);
      }
      const width = await page.evaluate(() => ({
        client: document.documentElement.clientWidth,
        scroll: document.documentElement.scrollWidth,
      }));
      assert.ok(
        width.scroll <= width.client + 1,
        `${route} overflows horizontally at ${viewport.width}px (${width.scroll} > ${width.client})`,
      );
      assert.deepEqual(
        failures.slice(start),
        [],
        `${route} produced runtime failures at ${viewport.width}px`,
      );
    }
  }

  await checkNarrowWorkspaces(page, base);
  await page.setViewportSize({ width: 960, height: 720 });
  await page.evaluate(() => {
    localStorage.setItem('voicestudio.locale', 'de');
    localStorage.setItem('voicestudio.workspace-layout', JSON.stringify({ autoCollapseSidebar: false }));
  });
  await page.goto(base + '/#/settings/appearance');
  await page.reload();
  const reset = page.getByRole('button', { name: 'Auf Standard zurücksetzen', exact: true }).first();
  await reset.focus();
  await reset.scrollIntoViewIfNeeded();
  assert(await reset.evaluate((button) => {
    const rect = button.getBoundingClientRect();
    return document.activeElement === button && [0.1, 0.5, 0.9].every((fraction) =>
      button.contains(document.elementFromPoint(rect.x + rect.width * fraction, rect.y + rect.height / 2)),
    );
  }), 'The German reset button must be focusable and clear of the account controls');

  console.log(
    `${routes.length} routes passed at ${viewports.map((item) => item.width).join('/')}px.`,
  );
} finally {
  await context.close();
  await browser.close();
}
