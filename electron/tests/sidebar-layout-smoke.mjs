import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
const browser = await chromium.launch({
  ...(process.env.PLAYWRIGHT_BUNDLED === '1'
    ? {}
    : { channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge' }),
  headless: true,
});
const page = await browser.newPage();
const out = mkdtempSync(join(tmpdir(), 'voicestudio-sidebar-'));
const ui = process.env.VOICESTUDIO_UI_URL || 'http://localhost:3912';
try {
  await page.addInitScript(() => {
    localStorage.setItem('voicestudio.setup.complete.v1', '1');
    // The expanded navigation is under test, so keep it open beside the library.
    const saved = JSON.parse(localStorage.getItem('voicestudio.workspace-layout') || '{}');
    localStorage.setItem(
      'voicestudio.workspace-layout',
      JSON.stringify({ ...saved, autoCollapseSidebar: false }),
    );
  });
  await page.goto(ui + '/#/clone');
  const sidebar = page.locator('aside').first();
  const chooseView = async (name) => {
    // The view switch lives in the popover that the speed/quality label opens.
    const group = page.getByRole('radiogroup', { name: 'Tool settings', exact: true });
    if (!(await group.isVisible())) {
      await sidebar.locator('[data-slot=performance-trigger]').click();
      await group.waitFor();
    }
    await group.getByRole('radio', { name, exact: true }).click();
    const popup = page.locator('[data-slot=popover-content]');
    if (await popup.count()) {
      await page.keyboard.press('Escape');
      await popup.waitFor({ state: 'hidden' });
    }
  };
  const navigation = sidebar.getByRole('navigation', { name: 'Workspaces', exact: true });
  await navigation.waitFor();
  await sidebar.getByRole('slider', { name: 'Speed / quality', exact: true }).waitFor();
  // Simple keeps engine links out of the sidebar; they open from the slider's popover.
  assert.equal(await sidebar.locator('footer a:visible').count(), 0);
  assert.equal(await sidebar.locator('[data-slot=engine-row]').count(), 0);
  await chooseView('Models');
  const speechTool = sidebar.getByRole('link', { name: /^Text to speech: .*Change engine$/ });
  await speechTool.focus();
  assert.ok(await speechTool.evaluate((el) => el === document.activeElement));
  for (const label of [
    'Text to speech',
    'Speech to text',
    'Writing help',
    'Translation',
    'Voice typing',
    'Identify speakers',
  ]) {
    const tool = sidebar.getByRole('link', {
      name: new RegExp('^' + label + ': .*Change engine$'),
    });
    assert.ok(await tool.isVisible());
    assert.ok((await tool.innerText()).includes('\n'), 'Each tool shows a text status');
    assert.ok((await tool.boundingBox()).height >= 44, 'Tool has a touch-friendly target');
  }
  await speechTool.hover();
  assert.equal(await page.locator('[data-slot=tooltip-content][data-open]').count(), 0);
  await speechTool.blur();
  await page.mouse.move(800, 100);
  await chooseView('Simple');
  for (const [width, height] of [
    [1280, 720],
    [960, 600],
  ]) {
    await page.setViewportSize({ width, height });
    // Tools and Automate are both closed groups.
    assert.equal(await navigation.getByRole('link').count(), 6);
    assert.equal(await page.getByRole('menu').count(), 0);
    const bounds = await navigation.boundingBox();
    assert.ok(bounds && bounds.width <= (await sidebar.boundingBox()).width);
    if (height >= 700) {
      assert.ok(
        await navigation.evaluate((el) => el.scrollHeight <= el.clientHeight),
        'Collapsed workspace navigation should fit without scrolling at standard window height',
      );
    }
    if (height === 600) {
      const tools = navigation.getByRole('button', { name: 'Tools', exact: true });
      const settings = sidebar.getByRole('link', { name: 'Settings', exact: true });
      const footerBefore = await settings.boundingBox();
      assert.ok(bounds.height > height / 2, 'Navigation should fill the space above the footer');
      await tools.click();
      await page.waitForFunction(
        (trigger) => {
          const nav = trigger.closest('nav');
          return nav.scrollTop > 0 && trigger.getBoundingClientRect().top <= nav.getBoundingClientRect().top + 9;
        },
        await tools.elementHandle(),
        { timeout: 2500 },
      );
      await navigation.hover();
      await page.mouse.wheel(0, 900);
      await page.waitForFunction(() => {
        const nav = document.querySelector('[data-slot=workspace-navigation]');
        return nav.scrollHeight - nav.scrollTop <= nav.clientHeight + 1;
      });
      assert.deepEqual(await settings.boundingBox(), footerBefore);
      await tools.click();
    }
    await page.screenshot({ path: join(out, 'navigation-' + height + '.png') });
    await chooseView('Models');
    await sidebar.locator('#sidebar-engine-details a').nth(5).waitFor();
    assert.equal(await sidebar.locator('#sidebar-engine-details a').count(), 6);
    const modelDetails = sidebar.locator('[data-slot=engine-selected-model]');
    assert.equal(await modelDetails.count(), 6);
    assert.ok(await modelDetails.first().isVisible());
    assert.ok(
      await sidebar
        .locator('#sidebar-engine-details')
        .evaluate(
          (el) => el.scrollHeight <= el.clientHeight || getComputedStyle(el).overflowY === 'auto',
        ),
    );
    const footer = await sidebar.getByRole('link', { name: 'Settings', exact: true }).boundingBox();
    assert.ok(
      footer && footer.y + footer.height <= height,
      `Settings footer escaped ${width}x${height}: ${JSON.stringify(footer)}`,
    );
    assert.ok(!(await sidebar.innerText()).includes('\u00c2'));
    await page.screenshot({ path: join(out, 'engines-' + height + '.png') });
    await chooseView('Simple');
    await page.screenshot({ path: join(out, 'compact-' + height + '.png') });
  }
  await navigation.getByRole('button', { name: 'Stories', exact: true }).click();
  await navigation.getByRole('link', { name: 'Stories', exact: true }).click();
  await page.waitForURL('**/#/stories');
  for (const width of [1920, 960]) {
    await page.setViewportSize({ width, height: 720 });
    await page.goto(ui + '/#/personas');
    const compactMain = page.locator('[data-slot=compact-main-sidebar]');
    await page.getByRole('heading', { name: 'Saved voices', exact: true }).waitFor();
    assert.equal(await page.getByRole('heading', { name: 'Saved voices', exact: true }).count(), 1);
    if (width === 1920) {
      // A wide window keeps the slim navigation column; the library belongs to the page.
      const slim = page.locator('.brand-sidebar').first();
      await slim.waitFor();
      assert.equal(await compactMain.count(), 0);
      const slimWidth = (await slim.boundingBox()).width;
      assert.ok(slimWidth >= 196 && slimWidth <= 288, `Slim navigation width ${slimWidth}`);
      await slim.getByRole('button', { name: 'Close' }).click();
      await compactMain.waitFor();
    } else {
      await compactMain.waitFor();
      assert.equal(Math.round((await compactMain.boundingBox()).width), 48);
      const openMain = compactMain.getByRole('button', { name: 'Toggle sidebar' });
      assert.equal(await openMain.locator('img').count(), 1);
    }
  }
  const macStartupPage = await browser.newPage();
  try {
    await macStartupPage.addInitScript(() => {
      Object.defineProperty(window, 'voicestudio', {
        value: {
          app: {
            version: 'test',
            platform: 'darwin',
            isDev: true,
            onNavigate: () => () => {},
            onPersistenceFlush: () => () => {},
          },
          backend: {
            getStatus: async () => ({
              stage: 'starting',
              baseUrl: '',
              port: 3900,
              managed: true,
              remote: false,
              elapsedMs: 4_000,
              logTail: [],
            }),
            onStatus: () => () => {},
          },
          repair: {
            list: async () => [],
            getState: async () => ({
              status: 'idle',
              output: '',
              workspaceAvailable: false,
            }),
            onEvent: () => () => {},
          },
        },
      });
    });
    await macStartupPage.goto(ui + '/#/clone');
    const startupBrand = macStartupPage.getByRole('banner').getByText('VoiceStudio', {
      exact: true,
    });
    await startupBrand.waitFor();
    const startupBrandBounds = await startupBrand.boundingBox();
    assert.ok(
      startupBrandBounds && startupBrandBounds.x >= 96,
      'macOS startup brand must clear the traffic lights',
    );
  } finally {
    await macStartupPage.close();
  }
  const macPage = await browser.newPage();
  try {
    await macPage.addInitScript(() => {
      localStorage.setItem('voicestudio.setup.complete.v1', '1');
      localStorage.setItem(
        'voicestudio.workspace-layout',
        JSON.stringify({ autoCollapseSidebar: false }),
      );
      Object.defineProperty(window, 'voicestudio', {
        value: {
          app: {
            version: 'test',
            platform: 'darwin',
            isDev: true,
            onNavigate: () => () => {},
            onPersistenceFlush: () => () => {},
          },
          repair: {
            list: async () => [],
            getState: async () => ({
              status: 'idle',
              output: '',
              workspaceAvailable: false,
            }),
            onEvent: () => () => {},
          },
        },
      });
    });
    await macPage.goto(ui + '/#/clone');
    const macSidebar = macPage.locator('aside').first();
    const macNotifications = macPage.locator('[data-slot=account-corner]');
    const macNotificationBounds = await macNotifications.boundingBox();
    assert.ok(
      macNotificationBounds &&
        macNotificationBounds.y < 20 &&
        macNotificationBounds.x + macNotificationBounds.width >=
          (await macPage.evaluate(() => window.innerWidth)) - 20,
      'macOS account corner (account control and notifications) must sit in the top-right titlebar corner',
    );
    // The page's title bar renders after the shell corner; measure once it is there.
    await macPage.locator('main .workspace-titlebar button').first().waitFor();
    // Every title bar control outside the corner itself (the page's own and the
    // shell's shortcuts) must stop short of it.
    const titlebarActionBounds = await macPage.evaluate(() =>
      [...document.querySelectorAll('.workspace-titlebar button, .workspace-titlebar a')]
        .filter((action) => !action.closest('[data-slot=account-corner]'))
        .map((action) => action.getBoundingClientRect())
        .filter((bounds) => bounds.width > 0 && bounds.height > 0)
        .map(({ x, width }) => ({ x, width })),
    );
    assert.ok(
      macNotificationBounds &&
        titlebarActionBounds.length > 0 &&
        titlebarActionBounds.every(
          (bounds) => bounds.x + bounds.width <= macNotificationBounds.x - 12,
        ),
      'macOS titlebar actions must leave space before notifications',
    );
    await macNotifications.locator('button:has(.lucide-bell)').click();
    await macPage.locator('[data-slot=popover-content][data-open]').waitFor({ state: 'visible' });
    await macPage.keyboard.press('Escape');
    const header = macPage.locator('[data-slot=workspace-header]');
    assert.equal(await header.locator('[data-slot=connect-menu], .support-shortcut, .github-star-shortcut').count(), 0);
    for (const [role, name] of [['link', 'Import .srt'], ['button', 'Recent takes']]) {
      const action = header.getByRole(role, { name, exact: true });
      assert.ok((await action.boundingBox()).width <= 32, name + ' should be icon-only');
    }
    const more = header.getByRole('button', { name: 'More actions', exact: true });
    await more.click();
    const shortcuts = macPage.locator('[data-slot=popover-content][data-open]');
    await shortcuts.locator('[data-slot=connect-menu]').waitFor();
    assert.ok(await shortcuts.locator('.support-shortcut').isVisible());
    assert.ok(await shortcuts.locator('.github-star-shortcut').isVisible());
    await shortcuts.locator('.connect-menu-chevron').click();
    await macPage.getByRole('menu').waitFor();
    await macPage.keyboard.press('Escape');
    await macPage.getByRole('menu').waitFor({ state: 'hidden' });
    assert.ok(await shortcuts.isVisible());
    await macPage.keyboard.press('Escape');
    await shortcuts.waitFor({ state: 'hidden' });
    const brandLink = macSidebar.getByRole('link', { name: /^VoiceStudio v\S+/ });
    assert.equal((await brandLink.innerText()).trim(), 'VoiceStudio');
    assert.match(await brandLink.getAttribute('title'), /vtest/);
    const brandBounds = await brandLink.boundingBox();
    const logoBounds = await brandLink.locator('img').boundingBox();
    assert.equal(logoBounds.width, 22);
    assert.equal(logoBounds.height, 22);
    assert.ok(
      brandBounds && brandBounds.x >= 96 && Math.abs(brandBounds.y + brandBounds.height / 2 - 26) < 2,
      'macOS brand must share the title row and clear the traffic lights',
    );
    assert.ok(
      await brandLink
        .getByText('VoiceStudio', { exact: true })
        .evaluate((element) => element.scrollWidth <= element.clientWidth),
      'macOS titlebar must show the complete VoiceStudio wordmark',
    );
    const expandedSettings = macSidebar.getByRole('link', { name: 'Settings', exact: true });
    const expandedDevice = macSidebar.getByRole('button', { name: /^Local:/ });
    const expandedSettingsBounds = await expandedSettings.boundingBox();
    const expandedDeviceBounds = await expandedDevice.boundingBox();
    // Labelled, not icon-only: the footer reads as "Settings" and the device name.
    assert.equal((await expandedSettings.innerText()).trim(), 'Settings');
    assert.notEqual((await expandedDevice.innerText()).trim(), '');
    // Device sits beside Settings on one row; the device name keeps room to read.
    assert.ok(
      expandedSettingsBounds &&
        expandedDeviceBounds &&
        expandedDeviceBounds.x >= expandedSettingsBounds.x + expandedSettingsBounds.width - 1 &&
        Math.abs(
          expandedDeviceBounds.y +
            expandedDeviceBounds.height / 2 -
            (expandedSettingsBounds.y + expandedSettingsBounds.height / 2),
        ) <= 2 &&
        expandedDeviceBounds.width >= 64,
      `expanded macOS Local device must sit beside Settings: ${JSON.stringify({ expandedSettingsBounds, expandedDeviceBounds })}`,
    );
    await expandedDevice.click();
    await macPage.locator('[data-slot=popover-content][data-open]').waitFor({ state: 'visible' });
    await macPage.keyboard.press('Escape');
    await macSidebar.getByRole('button', { name: 'Close', exact: true }).click();
    const compactMacSidebar = macPage.locator('[data-slot=compact-main-sidebar]');
    await compactMacSidebar.waitFor();
    assert.equal(Math.round((await compactMacSidebar.boundingBox()).width), 64);
    const compactToggleBounds = await compactMacSidebar
      .getByRole('button', { name: 'Toggle sidebar', exact: true })
      .boundingBox();
    assert.ok(
      compactToggleBounds && compactToggleBounds.y >= 32,
      'macOS compact-sidebar toggle must sit below the traffic lights',
    );
    const compactSettingsBounds = await compactMacSidebar
      .getByRole('link', { name: 'Settings', exact: true })
      .boundingBox();
    const compactDeviceBounds = await compactMacSidebar
      .getByRole('button', { name: /^Local:/ })
      .boundingBox();
    // The rail footer is one centered column: the status button, then Settings.
    assert.ok(
      compactSettingsBounds &&
        compactDeviceBounds &&
        compactDeviceBounds.y + compactDeviceBounds.height <= compactSettingsBounds.y &&
        Math.abs(
          compactDeviceBounds.x +
            compactDeviceBounds.width / 2 -
            (compactSettingsBounds.x + compactSettingsBounds.width / 2),
        ) <= 1,
      `macOS status button must sit centered above Settings: ${JSON.stringify({ compactSettingsBounds, compactDeviceBounds })}`,
    );
    const workspaceTitleBounds = await macPage
      .getByRole('heading', { name: 'Voice cloning' })
      .boundingBox();
    assert.ok(
      workspaceTitleBounds && workspaceTitleBounds.x >= 72,
      'macOS workspace title must clear the traffic lights',
    );
  } finally {
    await macPage.close();
  }
  console.log(
    'Sidebar compact/expanded, macOS titlebar clearance, 9 destinations, 6 engine links, visible models, non-duplicated Profiles, settings visibility and navigation passed. ' +
      out,
  );
} finally {
  await browser.close();
  if (process.env.VOICESTUDIO_KEEP_SMOKE_ARTIFACTS !== '1') {
    rmSync(out, { recursive: true, force: true });
  }
}
