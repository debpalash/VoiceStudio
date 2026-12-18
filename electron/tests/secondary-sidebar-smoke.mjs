import { chromium } from "playwright";
import assert from "node:assert/strict";
const browser = await chromium.launch({
  ...(process.env.PLAYWRIGHT_EXECUTABLE_PATH
    ? { executablePath: process.env.PLAYWRIGHT_EXECUTABLE_PATH }
    : process.env.PLAYWRIGHT_BUNDLED === '1'
      ? {}
      : { channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge' }),
  headless: true,
});
const page = await browser.newPage();
const baseUrl = process.env.VOICESTUDIO_UI_URL || "http://localhost:3912";
await page.addInitScript(() => {
  localStorage.setItem("voicestudio.setup.complete.v1", "1");
  localStorage.setItem("omni_transcriptions", JSON.stringify([{ id: 1, text: "Saved transcript", timestamp: "2026-01-01T12:00:00Z" }]));
});
async function checkGalleryFilters() {
  const filters = page.getByRole("button", { name: "Filters", exact: true });
  await filters.click();
  const popup = page.getByRole("dialog", { name: "Filters" });
  await popup.waitFor();
  const box = await popup.boundingBox();
  assert(box.x >= 0 && box.x + box.width <= page.viewportSize().width);
  await page.keyboard.press("Escape");
  await popup.waitFor({ state: "hidden" });
}

try {
  for (const width of [1920, 1440, 960]) {
    await page.setViewportSize({ width, height: 900 });
    for (const route of [
      "stories",
      "audiobook",
      "tools",
      "batch",
      "gallery",
      "projects",
      "dub",
      "design",
      "transcriptions",
    ]) {
      await page.goto(baseUrl + "/#/" + route);
      if (route === "gallery") {
        await checkGalleryFilters();
        continue;
      }
      if (route === "tools") {
        const group = page.locator("[data-slot=workspace-navigation]").getByRole("button", { name: "Tools", exact: true });
        await group.waitFor();
        if (await group.getAttribute("aria-expanded") !== "true") await group.click();
        await page.locator('a[href*="tool=probe"]:visible').first().click();
        await page.waitForURL(/tool=probe/);
        await page.getByLabel("Upload audio or video", { exact: true }).waitFor();
        assert.equal(await page.locator("[data-slot=secondary-sidebar]:visible").count(), 0);
        continue;
      }
      await page.waitForTimeout(100);
      const sideCandidates = page.locator("[data-slot=secondary-sidebar]");
      await sideCandidates.first().waitFor({ state: "attached" });
      if (route === "dub") {
        const projectSetup = page.getByRole("button", { name: "Project setup", exact: true });
        // Dubbing is kept alive between visits: it starts closed, then reopens as it was left.
        const expanded = await projectSetup.getAttribute("aria-expanded");
        if (width === 1920) assert.equal(expanded, "false");
        if (expanded === "false") await projectSetup.click();
      }
      await sideCandidates.first().getByRole("separator").waitFor({ state: "visible" });
      const compactMain = page.locator("[data-slot=compact-main-sidebar]");
      // A section with its own pane keeps navigation to the icon rail at every width.
      await compactMain.waitFor();
      assert.equal(Math.round((await compactMain.boundingBox()).width), 48);
      // The notifications bell lives in the top-right account corner on every page and
      // platform, not in the sidebar.
      assert.equal(await compactMain.locator("button .lucide-bell").count(), 0);
      assert.equal(
        await page.locator('[data-slot="account-corner"] button .lucide-bell').count(),
        1,
      );
      // The rail exposes its six groups (Voice, Stories, Music, Dubbing, Tools, Automate) and three links (Home, Transcribe, Projects).
      const compactNav = compactMain.getByRole("navigation", {
        name: "Workspaces",
      });
      assert.equal(await compactNav.getByRole("button").count(), 6);
      assert.equal(await compactNav.getByRole("link").count(), 3);
      assert.equal(
        await page.locator(".brand-sidebar:not([data-slot=compact-main-sidebar])")
          .count(),
        0,
      );
      const openMain = compactMain.getByRole("button", {
        name: "Toggle sidebar",
      });
      await openMain.click();
      await compactMain.waitFor({ state: "detached" });
      const expandedMain = page.locator(".brand-sidebar:not([data-slot=compact-main-sidebar])");
      await expandedMain.waitFor();
      const before = await expandedMain.boundingBox();
      const separator = expandedMain.getByRole("separator");
      await separator.focus();
      const currentWidth = Number(
        await separator.getAttribute("aria-valuenow"),
      );
      const minimumWidth = Number(
        await separator.getAttribute("aria-valuemin"),
      );
      const maximumWidth = Number(
        await separator.getAttribute("aria-valuemax"),
      );
      const grow = currentWidth <= minimumWidth;
      await separator.press(grow ? "ArrowRight" : "ArrowLeft");
      const after = await expandedMain.boundingBox();
      const resizeDelta = Math.round(Math.abs(before.width - after.width));
      assert.ok(
        resizeDelta > 0 && resizeDelta <= 20,
        `${route} main sidebar did not resize: ${before.width}px -> ${after.width}px (now ${currentWidth}, min ${minimumWidth}, max ${maximumWidth})`,
      );
      await expandedMain.getByRole("button", { name: "Close" }).click();
      await compactMain.waitFor();
      await page.waitForFunction(() => {
        // Count rendered sidebars only: a page kept alive (Dubbing) stays in the
        // document, hidden, with its own sidebar.
        const elements = [
          ...document.querySelectorAll('[data-slot="secondary-sidebar"]'),
        ].filter((element) => element.getClientRects().length > 0);
        return (
          elements.length === 1 &&
          elements[0].getBoundingClientRect().width >= 192
        );
      });
      const side = sideCandidates.first();
      // Let the shell toggle and ResizeObserver settle before recording the width.
      await page.waitForTimeout(200);
      const expanded = await side.evaluate((element) => {
        const bounds = element.getBoundingClientRect();
        return { width: bounds.width, height: bounds.height };
      });
      assert.ok(
        expanded.width >= 192 && expanded.width <= 512,
        `${route} secondary sidebar width was ${expanded.width}px at ${width}px viewport`,
      );
      if (route === "dub") {
        const transcript = await page
          .locator("[data-slot=dub-transcript]")
          .boundingBox();
        assert.ok(
          transcript && transcript.width >= 480,
          `Dubbing transcript was squeezed to ${transcript?.width ?? 0}px at ${width}px viewport`,
        );
      }
      if (route === "dub") {
        // Dubbing opens and closes its pane from the title bar: no header, no collapsed rail.
        assert.equal(await side.locator("[data-slot=secondary-sidebar-header]").count(), 0);
        const setup = page.getByRole("button", { name: "Project setup", exact: true });
        if ((await setup.getAttribute("aria-expanded")) !== "true") await setup.click();
        await setup.click();
        await side.waitFor({ state: "hidden" });
        await setup.click();
        await side.waitFor({ state: "visible" });
      } else {
        await side.getByRole("button", { name: "Collapse pane", exact: true }).click();
        assert.ok(
          await side.evaluate(
            (element) => element.getBoundingClientRect().width < 50,
          ),
        );
        // Collapsed, the pane has one expand control and an empty titlebar row.
        assert.equal(await side.locator("[data-slot=secondary-sidebar-header] button").count(), 0);
        await side.locator("[data-slot=secondary-sidebar-expand]").click();
        await page.waitForFunction((expected) =>
          document.querySelector("[data-slot=secondary-sidebar]")?.getBoundingClientRect().width === expected,
          expanded.width,
        );
      }
      assert.ok(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      );
    }
  }
  await page.setViewportSize({ width: 960, height: 900 });
  await page.goto(baseUrl + "/#/audiobook");
  await page
    .locator("[data-slot=compact-main-sidebar]")
    .getByRole("button", { name: "Voice", exact: true })
    .click();
  await page.getByRole("link", { name: "Clone", exact: true }).click();
  await page.waitForURL("**/#/clone");
  // Clone keeps the icon rail while the chooser presents saved voices in the workspace.
  assert.equal(
    await page.locator("[data-slot=compact-main-sidebar]").count(),
    1,
  );
  const chooser = page.locator("[data-slot=voice-chooser]");
  await chooser.getByRole("heading", { name: "Saved voices", exact: true }).waitFor();
  const library = page.locator('[data-slot=secondary-sidebar][data-variant=library]');
  await library.waitFor({ state: "attached" });
  assert.equal(await library.isVisible(), false, "The chooser already lists saved voices");
  await page.getByRole("button", { name: "Recent takes", exact: true }).click();
  await library.getByRole("tab", { name: "Saved voices", exact: true }).waitFor();
  await page.setViewportSize({ width: 640, height: 900 });
  for (const route of [
    "stories",
    "audiobook",
    "tools",
    "batch",
    "gallery",
    "projects",
    "dub",
    "design",
    "transcriptions",
  ]) {
    await page.goto(baseUrl + "/#/" + route);
    if (route === "gallery") {
      await checkGalleryFilters();
      continue;
    }
    if (route === "tools") {
      const group = page.locator("[data-slot=workspace-navigation]").getByRole("button", { name: "Tools", exact: true });
      await group.waitFor();
      if (await group.getAttribute("aria-expanded") !== "true") await group.click();
      await page.locator('a[href*="tool=probe"]:visible').first().click();
      await page.waitForURL(/tool=probe/);
      await page.getByLabel("Upload audio or video", { exact: true }).waitFor();
      assert.equal(await page.locator("[data-slot=secondary-sidebar]:visible").count(), 0);
      continue;
    }
    await page.locator("[data-slot=compact-main-sidebar]").waitFor();
    if (route === "dub") {
      const projectSetup = page.getByRole("button", { name: "Project setup", exact: true });
      if ((await projectSetup.getAttribute("aria-expanded")) === "false") await projectSetup.click();
    }
    const side = page.locator("[data-slot=secondary-sidebar]").first();
    const narrowSide = await side.boundingBox();
    const primary = side.locator("xpath=following-sibling::*[1]");
    const narrowPrimary = await primary.boundingBox();
    assert.ok(
      narrowSide && narrowSide.width >= 580 && narrowSide.height <= 360,
      `${route} controls did not stack above its workspace`,
    );
    // Routes with their own tab bar (Gallery) push the stack down by that bar's height.
    const extraChrome = narrowSide ? Math.max(0, narrowSide.y - 52) : 0;
    assert.ok(
      narrowPrimary && narrowPrimary.width >= 580 && narrowPrimary.height >= 480 - extraChrome,
      `${route} primary workspace disappeared at compact width`,
    );
    assert.ok(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      `${route} overflowed horizontally at compact width`,
    );
  }
  for (const width of [1920, 960, 640, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(baseUrl + "/#/settings/appearance");
    const row = page.locator("[data-slot=settings-row]").first();
    await row.waitFor();
    const bounds = await row.boundingBox();
    const pane = await page.getByRole('main').boundingBox();
    // The content column is centered and capped on wide windows. On smaller
    // windows it uses the available pane width, allowing for gutters and scrollbars.
    assert.ok(bounds.width >= Math.min(pane.width, 1152) - 120, 'Settings row width');
    assert.ok(Math.abs((bounds.x + bounds.width / 2) - (pane.x + pane.width / 2)) < 20,
      'Settings content should be centered in its pane');
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    );
    if (width === 390) {
      await row.getByRole('button', { name: 'Reset to default' }).click({ trial: true });
      const back = page.getByRole('main').getByRole('button', { name: 'Back', exact: true });
      await back.click();
      const search = page.locator('.settings-sidebar').getByRole('searchbox');
      await search.fill('perf');
      await page.getByRole('link', { name: 'Performance', exact: true }).click();
      await page.getByRole('heading', { level: 1, name: 'Performance' }).waitFor();
      await back.click();
      assert.equal(await search.inputValue(), 'perf');
    }
    if (width === 960) {
      const labels = page.locator('[data-slot=settings-nav-label]');
      const states = await labels.evaluateAll((elements) =>
        elements.map((element) => {
          const style = getComputedStyle(element);
          return {
            clipped: element.scrollWidth > element.clientWidth,
            overflow: style.overflow,
            textOverflow: style.textOverflow,
          };
        }),
      );
      assert.ok(states.some((state) => state.clipped), 'Expected a narrow Settings label');
      assert.ok(
        states.filter((state) => state.clipped).every(
          (state) => state.overflow === 'hidden' && state.textOverflow === 'ellipsis',
        ),
        'Narrow Settings labels must end with an ellipsis instead of hard clipping',
      );
    }
  }
  console.log(
    "Responsive settings width, compact main rail, and secondary sidebar checks passed.",
  );
} finally {
  await browser.close();
}
