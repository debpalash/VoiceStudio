import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const localeRoot = join(root, 'src', 'renderer', 'src', 'i18n', 'locales');
const locales = (await readdir(localeRoot))
  .filter((file) => file.endsWith('.json'))
  .map((file) => file.slice(0, -5));
const rtlLocales = ['ar', 'fa', 'he', 'ur'];
const longStringLocales = ['de', 'fr', 'ru', 'uk', 'hi', 'ar', 'zh-TW', 'ta', 'ml', 'ur'];
const routes = ['settings/general', 'settings/performance', 'settings/models', 'clone', 'dub'];
const baseUrl =
  process.env.VOICESTUDIO_UI_URL || process.env.VOICESTUDIO_SMOKE_URL || 'http://localhost:3912';

async function catalog(locale) {
  return JSON.parse(await readFile(join(localeRoot, `${locale}.json`), 'utf8'));
}

function assertNoHorizontalDocumentOverflow(measurement, context) {
  assert.ok(
    measurement.scrollWidth <= measurement.innerWidth + 1,
    `${context} overflowed horizontally: ${measurement.scrollWidth}px > ${measurement.innerWidth}px`,
  );
}

const browser = await chromium.launch({
  ...(process.env.PLAYWRIGHT_BUNDLED === '1'
    ? {}
    : { channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge' }),
  headless: true,
});
try {
  for (const locale of locales) {
    const expected = await catalog(locale);
    const page = await browser.newPage({ viewport: { width: 960, height: 800 } });
    const errors = [];
    page.on('pageerror', (error) => errors.push(String(error)));
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text());
    });
    await page.addInitScript((selectedLocale) => {
      localStorage.setItem('voicestudio.setup.complete.v1', '1');
      localStorage.setItem('voicestudio.locale', selectedLocale);
    }, locale);
    await page.goto(`${baseUrl}/#/settings/general`);
    await page.locator('main h1').waitFor();
    await page.waitForFunction(
      ({ language, heading }) =>
        document.documentElement.lang === language &&
        document.querySelector('main h1')?.textContent?.trim() === heading,
      { language: locale, heading: expected.preferences.general },
    );
    assert.equal(
      await page.locator('html').getAttribute('dir'),
      rtlLocales.includes(locale) ? 'rtl' : 'ltr',
    );
    if (locale === 'en') {
      const picker = page.locator('main .ss-wrap button[aria-haspopup=listbox]').first();
      for (const key of ['Tab', 'Shift+Tab']) {
        await picker.focus();
        await page.keyboard.press(key);
        const neighbor = await page.evaluateHandle(() => document.activeElement);
        await picker.click();
        await page.waitForFunction(
          () => document.activeElement?.getAttribute('role') === 'combobox',
        );
        await page.keyboard.press(key);
        assert(
          await neighbor.evaluate((el) => el === document.activeElement),
          key + ' lost the settings row',
        );
        await neighbor.dispose();
      }
    }
    assertNoHorizontalDocumentOverflow(
      await page.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth,
      })),
      `${locale} settings/general at 960px`,
    );
    assert.deepEqual(errors, [], `${locale} emitted renderer errors:\n${errors.join('\n')}`);
    await page.close();
  }

  for (const locale of longStringLocales) {
    for (const width of [960, 640]) {
      const page = await browser.newPage({ viewport: { width, height: 800 } });
      const errors = [];
      page.on('pageerror', (error) => errors.push(String(error)));
      page.on('console', (message) => {
        if (message.type() === 'error') errors.push(message.text());
      });
      await page.addInitScript((selectedLocale) => {
        localStorage.setItem('voicestudio.setup.complete.v1', '1');
        localStorage.setItem('voicestudio.locale', selectedLocale);
      }, locale);
      for (const route of routes) {
        await page.goto(`${baseUrl}/#/${route}`);
        await page.locator('main h1').waitFor();
        await page.waitForFunction(
          (language) => document.documentElement.lang === language,
          locale,
        );
        assertNoHorizontalDocumentOverflow(
          await page.evaluate(() => ({
            scrollWidth: document.documentElement.scrollWidth,
            innerWidth,
          })),
          `${locale} ${route} at ${width}px`,
        );
        // Narrow Voice Clone drops its header actions to icons so the title keeps
        // room; the actions must keep their names.
        if (route === 'clone' && width === 640) {
          const strings = await catalog(locale);
          const header = page.locator('main header').first();
          for (const [role, name] of [
            ['link', strings.nav.dub],
            ['button', strings.clone.history_title],
          ]) {
            const action = header.getByRole(role, { name, exact: true });
            await action.waitFor();
            const label = await action.locator('span').boundingBox();
            assert.ok(label.width <= 1, `${locale} ${name} label still takes header room`);
          }
          const title = await header.locator('h1').boundingBox();
          // Wider than a stray ellipsis: Linux fonts run wider than macOS ones.
          assert.ok(title && title.width >= 48, `${locale} Voice Clone title collapsed`);
        }
      }
      assert.deepEqual(
        errors,
        [],
        `${locale} at ${width}px emitted renderer errors:\n${errors.join('\n')}`,
      );
      await page.close();
    }
  }
  console.log('Rendered language switching and representative long-string layouts passed.');
} finally {
  await browser.close();
}
