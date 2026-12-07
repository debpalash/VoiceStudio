import { chromium } from 'playwright';
import assert from 'node:assert/strict';
const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge', headless: true });
const page = await browser.newPage({ viewport: { width: 1100, height: 760 } });
try {
  await page.goto((process.env.VOICESTUDIO_UI_URL || 'http://localhost:3912') + '/#/settings/appearance');
  await page.getByRole('link', { name: 'Support', exact: true }).click();
  await page.getByRole('heading', { name: 'Donate to VoiceStudio Project', exact: true }).waitFor();
  assert.equal(await page.getByRole('progressbar').count(), 0);
  for (const width of [1240, 700]) {
    await page.setViewportSize({ width, height: 800 });
    const layout = await page.locator('.support-studio').evaluate((page) => {
      const sections = [...page.querySelectorAll('section')];
      const bounds = sections.map((section) => section.getBoundingClientRect());
      return {
        headings: sections.map((section) => section.querySelector('h2')?.textContent),
        stacked: bounds.every((box, i) => !i || box.top >= bounds[i - 1].bottom - 1),
        fullWidth: bounds.every((box) => Math.abs(box.width - page.clientWidth) <= 1),
        fits: page.scrollWidth <= page.clientWidth + 1,
      };
    });
    const contact = page.getByRole('region', { name: 'Ways to get in touch' });
    const targets = await contact.locator('a, button').evaluateAll((controls) =>
      controls.map((control) => {
        const { width, height } = control.getBoundingClientRect();
        return { width, height };
      }),
    );
    assert.equal(targets.length, 8);
    assert.ok(targets.every(({ width, height }) => height >= 44 && Math.abs(width - targets[0].width) <= 1));
    assert.deepEqual(layout.headings.slice(0, 3), ['Pick an amount', 'Sponsors', 'VoiceStudio Pro']);
    assert.equal(layout.headings.length, 4);
    assert.ok(layout.stacked && layout.fullWidth && layout.fits, JSON.stringify(layout));
  }
  assert.equal(
    await page.getByRole('link', { name: 'PayPal', exact: true }).getAttribute('href'),
    'https://paypal.me/palashCoder',
  );
  assert.equal(
    await page.getByRole('link', { name: 'GitHub Sponsors', exact: true }).first().getAttribute('href'),
    'https://github.com/sponsors/debpalash',
  );
  await page.getByRole('button', { name: '$50', exact: true }).click();
  assert.equal(
    await page.getByRole('link', { name: 'PayPal', exact: true }).getAttribute('href'),
    'https://paypal.me/palashCoder/50',
  );
  await page.getByRole('button', { name: 'Custom', exact: true }).click();
  assert.equal(
    await page.getByRole('link', { name: 'Report privately', exact: true }).getAttribute('href'),
    'https://github.com/VoiceStudio-Labs/VoiceStudio/security/advisories/new',
  );
  console.log(
    'Support navigation, amount selection and private security destination passed; no external page opened.',
  );
} finally {
  await browser.close();
}
