import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, readFileSync, realpathSync, rmSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { withApp } from './desktop-harness.mjs';
import { ROUTES } from './fixtures/routes.mjs';
import { STAR_COUNT_URL } from './local-first.mjs';

const bridgeFacts = (page) =>
  page.evaluate(() => ({
    title: document.title,
    platform: window.voicestudio?.app?.platform,
    saveData: typeof window.voicestudio?.files?.saveData,
  }));

test('launch: window, title and bridge match the real OS', async (t) => {
  await withApp(t, {}, async ({ page }) => {
    await page.waitForFunction(() => Boolean(window.voicestudio?.files?.saveData));
    const facts = await bridgeFacts(page);
    assert.match(facts.title, /VoiceStudio/);
    assert.equal(facts.platform, process.platform);
    assert.equal(facts.saveData, 'function');
  });
});

test('all first-run UI scale buttons clear the native title bar', async (t) => {
  await withApp(t, { seed: false }, async ({ app, page }) => {
    await app.evaluate(({ BrowserWindow }) => {
      const win = BrowserWindow.getAllWindows()[0];
      win.setSize(...win.getMinimumSize());
    });
    await page.getByRole('button', { name: 'Advanced', exact: true }).click();
    const titlebar = await page.locator('header.workspace-titlebar').boundingBox();
    for (const scale of [90, 100, 110, 125]) {
      const button = page.getByRole('button', { name: `${scale}%`, exact: true });
      const box = await button.boundingBox();
      assert.ok(box && box.y >= titlebar.y + titlebar.height, `${scale}% overlaps the title bar`);
      await button.click();
      assert.equal(await button.getAttribute('aria-pressed'), 'true');
      assert.equal(await page.evaluate(() => document.documentElement.style.fontSize), `${scale}%`);
    }
  });
});

test('guard: a main-process request leaving the machine fails the run', async (t) => {
  await assert.rejects(
    withApp(t, {}, async ({ app }) => {
      await app.evaluate(({ net }) => net.fetch('https://example.com/leak').catch(() => {}));
    }),
    /Requests left the machine/,
  );
});

test('guard: a disallowed request is cancelled, not just recorded', async (t) => {
  let outcome;
  await assert.rejects(
    withApp(t, {}, async ({ app }) => {
      outcome = await app.evaluate(({ net }) =>
        net.fetch('https://example.com/leak').then(
          () => 'sent',
          (error) => String(error),
        ),
      );
    }),
    /Requests left the machine/,
  );
  assert.match(outcome, /ERR_BLOCKED_BY_CLIENT/);
});

test('guard: a main-process star-count request is not exempt', async (t) => {
  // Only the renderer's star badge is stubbed by a Playwright route; main has no such stub.
  let outcome;
  await assert.rejects(
    withApp(t, {}, async ({ app }) => {
      outcome = await app.evaluate(
        ({ net }, url) => net.fetch(url).then(() => 'sent', String),
        STAR_COUNT_URL,
      );
    }),
    /Requests left the machine/,
  );
  assert.match(outcome, /ERR_BLOCKED_BY_CLIENT/);
});

test('guard: a Node-level main-process request fails the run', async (t) => {
  // Node's own fetch (undici) bypasses Chromium's session, so it needs its own hook.
  await assert.rejects(
    withApp(t, {}, async ({ app }) => {
      await app.evaluate(() => fetch('http://leak.invalid/node-fetch').catch(() => {}));
    }),
    /Requests left the machine/,
  );
});

test('guard: a run that observed no requests fails', async (t) => {
  await assert.rejects(
    withApp(t, {}, async ({ app, page }) => {
      await page.waitForFunction(() => Boolean(window.voicestudio?.files?.saveData));
      await app.evaluate(async ({ BrowserWindow, net }) => {
        // Detach the observed log: clearing the live array races late requests.
        globalThis.__requestLog = [];
        // A late app request must not undo the simulated missing hook.
        await net.fetch(BrowserWindow.getAllWindows()[0].webContents.getURL());
      });
    }),
    /observed no app requests/,
  );
});

test('guard: a renderer request leaving the machine fails the run', async (t) => {
  // The app's CSP blocks it; the console error is what the harness reports.
  await assert.rejects(
    withApp(t, {}, async ({ page }) => {
      await page.waitForFunction(() => Boolean(window.voicestudio?.files?.saveData));
      await page.evaluate(() => fetch('https://example.com/leak').catch(() => {}));
    }),
    /Renderer reported errors/,
  );
});

test('first run: setup gate completes to home', async (t) => {
  await withApp(t, { seed: false }, async ({ page }) => {
    await page.getByRole('heading', { name: 'System check', exact: true }).first().waitFor();
    const next = page.getByRole('button', { name: 'Continue', exact: true });
    // System check -> Model packs -> Privacy -> Enter studio
    for (const heading of ['Model packs', 'Privacy', 'Enter studio']) {
      await next.click();
      await page.getByRole('heading', { name: heading, exact: true }).first().waitFor();
      if (heading === 'Privacy') {
        // A fresh profile is asked about the optional account (equal-weight Yes/No, owner rule
        // 2026-10-16) and Next stays disabled until it answers. Main reports availability
        // asynchronously, so wait for the question rather than reading it once.
        const local = page.getByRole('button', { name: 'Keep everything local', exact: true });
        const asked = await local
          .waitFor({ timeout: 5000 })
          .then(() => true)
          .catch(() => false);
        if (asked) {
          const yes = page.getByRole('button', { name: 'Turn on account features', exact: true });
          assert.equal(await yes.isVisible(), true, 'Both choices must carry equal weight');
          await local.click();
          await local.and(page.locator('[aria-pressed="true"]')).waitFor();
        }
      }
    }
    await page.getByRole('button', { name: 'Enter studio', exact: true }).last().click();
    await page.getByRole('heading', { name: 'Home', exact: true }).waitFor();
    assert.equal(
      await page.evaluate(() => localStorage.getItem('voicestudio.setup.complete.v1')),
      '1',
    );
    assert.match(await page.evaluate(() => location.hash), /^(#\/?)?$/);
  });
});

test('consent: declining analytics keeps the app usable and sends nothing', async (t) => {
  const prompted = { available: true, prompted: false, opted_in: false };
  await withApp(
    t,
    { fixtures: { '/api/settings/analytics': prompted } },
    async ({ page, backend }) => {
      const yes = page.getByRole('button', { name: 'Yes, share anonymous stats', exact: true });
      const no = page.getByRole('button', { name: 'No thanks', exact: true });
      const prompt = page.getByRole('complementary', { name: 'Help improve VoiceStudio?' });
      const disclosure = prompt.locator('summary');
      await disclosure.waitFor();
      assert.equal(await yes.isVisible(), false);
      assert.equal(await no.isVisible(), false);
      await disclosure.focus();
      await disclosure.press('Enter');
      await yes.waitFor();
      assert.equal(await no.isVisible(), true, 'Both choices must carry equal weight');
      await no.click();
      await yes.waitFor({ state: 'detached' });
      const writes = backend.requests.filter(
        (r) => r.method === 'PUT' && r.path === '/api/settings/analytics',
      );
      assert.deepEqual(
        writes.map((r) => JSON.parse(r.body)),
        [{ enabled: false }],
      );
      await page.getByRole('heading', { name: 'Home', exact: true }).waitFor();
      // withApp's request guard fails the run if any analytics host was contacted.
    },
  );
});

test('backend down: app shows the connecting state without crashing', async (t) => {
  await withApp(t, { backend: 'down' }, async ({ page }) => {
    await page.getByText('Connecting to the running engine…').waitFor();
    assert.equal(await page.evaluate(() => typeof window.voicestudio?.files?.saveData), 'function');
  });
});

test('closing the dictation shortcut recorder releases keyboard navigation', async (t) => {
  await withApp(t, {}, async ({ page }) => {
    await page.evaluate(() => { location.hash = '/settings/models/dictation'; });
    const summary = page.locator('summary').filter({ hasText: /^Dictation shortcut$/ });
    await summary.click();
    await page.getByRole('button', { name: 'Record shortcut', exact: true }).click();
    const immediate = await summary.evaluate((el) => {
      const send = (key) => {
        const event = new KeyboardEvent('keydown', { key, cancelable: true });
        window.dispatchEvent(event);
        return event.defaultPrevented;
      };
      const recording = send('Control');
      el.click();
      // The native details element has closed but its toggle event is queued.
      return { recording, closed: !el.parentElement.open, prevented: send('Tab') };
    });
    assert.deepEqual(immediate, { recording: true, closed: true, prevented: false });
    // macOS can focus the summary on this Tab after a pointer click. Observe
    // the native event itself: an active recorder prevents its default action.
    await page.evaluate(() => {
      window.addEventListener('keydown', (event) => { window.dictationTestKey = event; }, {
        capture: true,
        once: true,
      });
    });
    await page.keyboard.press('Tab');
    assert.deepEqual(await page.evaluate(() => ({
      key: window.dictationTestKey?.key,
      prevented: window.dictationTestKey?.defaultPrevented,
    })), { key: 'Tab', prevented: false });
  });
});

test('routes: every route renders', async (t) => {
  await withApp(t, {}, async ({ page, backend }) => {
    const crashed = [];
    const accountAvailable = await page.evaluate(async () => (await window.voicestudio.account.get()).available);
    for (const route of ROUTES) {
      await page.evaluate((path) => {
        location.hash = '#' + path;
      }, route);
      // Disabled cloud accounts redirect to General, outside the requested path.
      const expected = route === '/settings/account' && !accountAvailable ? '/settings/general' : route;
      const selector = route === '/settings'
        ? '[data-workspace-route^="/settings/"]'
        : `[data-workspace-route="${expected}"]`;
      const crashedView = page.getByText('This tab hit a snag.', { exact: true });
      await page.locator(`${selector} [data-slot=workspace-content]:visible`).or(crashedView).first().waitFor();
      if (await crashedView.isVisible()) {
        crashed.push(route);
        // The boundary outlives route changes; reload so later routes are judged on their own.
        await page.reload();
      }
    }
    assert.deepEqual(crashed, [], 'Routes rendered the error boundary');
    const missing = [
      ...new Set(
        backend.requests.filter((r) => r.status === 404).map((r) => `${r.method} ${r.path}`),
      ),
    ];
    assert.deepEqual(missing, [], 'Routes requested backend paths the fake backend lacks');
  });
});

// Symlink-resolved, NFC-normalised, case-folded on Windows: temp dirs are symlinks or 8.3 short
// names on macOS and Windows runners, and the app reports the resolved form.
const canonical = (path) => {
  const real = realpathSync.native(path).normalize('NFC');
  return process.platform === 'win32' ? real.toLowerCase() : real;
};
const insideProfile = (path, profile) => canonical(path).startsWith(canonical(profile));

test('settings: theme and language survive restart, user data stays in the profile', async (t) => {
  await withApp(t, {}, async (session) => {
    const { page, profile } = session;
    await page.evaluate(() => {
      location.hash = '#/settings/appearance';
    });
    const dark = page.getByRole('group', { name: 'Dark', exact: true });
    // VoiceStudio Classic is the default palette, so pick the other one to make the change observable.
    const original = dark.getByRole('button', { name: 'VoiceStudio Original', exact: true });
    await original.click();
    await original.and(page.locator('[aria-pressed="true"]')).waitFor();

    await page.evaluate(() => {
      location.hash = '#/settings/general';
    });
    await page.getByRole('button', { name: 'Language', exact: true }).click();
    await page.getByRole('option', { name: 'Deutsch', exact: true }).click();
    await page.waitForFunction(() => localStorage.getItem('voicestudio.locale') === 'de');

    const paths = await session.app.evaluate(({ app }) => [
      app.getPath('userData'),
      app.getPath('sessionData'),
    ]);
    for (const path of paths) {
      assert.equal(insideProfile(path, profile), true, `${path} is outside ${profile}`);
    }

    const restarted = await session.relaunch();
    const saved = await restarted.page.evaluate(() => ({
      locale: localStorage.getItem('voicestudio.locale'),
      theme: JSON.parse(localStorage.getItem('voicestudio.theme.v2') || '{}'),
    }));
    assert.equal(saved.locale, 'de');
    assert.equal(saved.theme.dark, 'signal');
    await restarted.page.waitForFunction(
      () => document.documentElement.dataset.themeId === 'signal',
    );
  });
});

test('guard: an unexpected desktop exit fails the run', async (t) => {
  await assert.rejects(
    withApp(t, {}, async ({ app }) => {
      await app.close();
    }),
    /Desktop process exited unexpectedly/,
  );
});

test('guard: requests before an intentional crash still fail after relaunch', async (t) => {
  await assert.rejects(
    withApp(t, {}, async (session) => {
      await session.app.evaluate(({ net }) => net.fetch('https://example.com/leak').catch(() => {}));
      await session.crash();
      await session.relaunch();
    }),
    /Requests left the machine/,
  );
});

test('unclean exit: relaunch on the same profile starts normally', async (t) => {
  await withApp(t, {}, async (session) => {
    await session.crash();
    const restarted = await session.relaunch();
    await restarted.page.waitForFunction(() => Boolean(window.voicestudio?.files?.saveData));
    const facts = await bridgeFacts(restarted.page);
    assert.equal(facts.platform, process.platform);
  });
});

test('dialogs: open and save round-trip through the main process', async (t) => {
  await withApp(t, {}, async ({ app, page, profile }) => {
    await page.waitForFunction(() => Boolean(window.voicestudio?.files?.saveData));
    const stub = (method, result) =>
      app.evaluate(
        ({ dialog }, [name, value]) => {
          dialog[name] = async () => value;
        },
        [method, result],
      );

    // Open: a chosen directory comes back authorized; a cancel comes back as null.
    const models = join(profile, 'models');
    await stub('showOpenDialog', { canceled: false, filePaths: [models] });
    const picked = await page.evaluate(() => window.voicestudio.files.authorizeModelsDirectory());
    assert.equal(canonical(picked.path), canonical(models));
    assert.match(picked.authorization, /^[a-f0-9]{64}$/);
    await stub('showOpenDialog', { canceled: true, filePaths: [] });
    assert.equal(
      await page.evaluate(() => window.voicestudio.files.authorizeModelsDirectory()),
      null,
    );

    // Save: the bytes land at the chosen path; a cancel writes nothing.
    const output = join(profile, 'out', 'dialog-test.txt');
    mkdirSync(dirname(output), { recursive: true });
    await stub('showSaveDialog', { canceled: false, filePath: output });
    const saved = await page.evaluate(() =>
      window.voicestudio.files.saveData({
        data: new TextEncoder().encode('VoiceStudio desktop test'),
        suggestedName: 'dialog-test.txt',
      }),
    );
    assert.deepEqual(saved, { canceled: false, path: output });
    assert.equal(readFileSync(output, 'utf8'), 'VoiceStudio desktop test');

    rmSync(output);
    await stub('showSaveDialog', { canceled: true });
    const cancelled = await page.evaluate(() =>
      window.voicestudio.files.saveData({
        data: new TextEncoder().encode('never written'),
        suggestedName: 'dialog-test.txt',
      }),
    );
    assert.deepEqual(cancelled, { canceled: true });
    assert.equal(existsSync(output), false);
  });
});

test('harness: seeding survives a document without storage access', async (t) => {
  // The seed script runs on every document, including ones where localStorage throws
  // (data: URLs, the blank-window fallback). It must not raise a page error there.
  await withApp(t, {}, async ({ page }) => {
    await page.goto('data:text/html,<p>no storage here</p>');
    await page.getByText('no storage here').waitFor();
  });
});

test('reloading an API reference section keeps desktop assets and navigation working', async (t) => {
  await withApp(t, {}, async ({ page }) => {
    await page.evaluate(() => { location.hash = '/settings/openapi'; });
    await page.waitForFunction(() => location.pathname.startsWith('/api-reference/'));
    await page.reload();
    await page.locator('.scalar-app').first().waitFor();
    assert.equal(await page.evaluate(() => location.hash), '#/settings/openapi');
    await page.evaluate(() => { location.hash = '/projects'; });
    await page.getByRole('searchbox', { name: /Search dubs/ }).waitFor();
  });
});

test('reload keeps the bridge working', async (t) => {
  await withApp(t, {}, async ({ page }) => {
    await page.reload();
    await page.waitForFunction(() => Boolean(window.voicestudio?.files?.saveData));
    const facts = await bridgeFacts(page);
    assert.equal(facts.platform, process.platform);
    assert.equal(facts.saveData, 'function');
  });
});

// Install logs use the real native status channel. This once exhausted React's
// nested-update budget because every elapsedMs change also queued passive state.
test('runtime install status bursts keep the renderer and lifecycle usable', async (t) => {
  await withApp(t, { seed: false }, async ({ app, page }) => {
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    const ready = await page.evaluate(() => window.voicestudio.backend.getStatus());
    const installing = {
      ...ready,
      stage: 'installing',
      managed: false,
      elapsedMs: 80_000,
      setupPhase: 'installing_deps',
      logTail: [],
    };
    // Override only this owned test app's getter before remounting its real UI.
    await app.evaluate(({ ipcMain }, status) => {
      globalThis.__installStatusFixture = status;
      ipcMain.removeHandler('backend:getStatus');
      ipcMain.handle('backend:getStatus', () => globalThis.__installStatusFixture);
    }, installing);
    await page.context().addInitScript(() => localStorage.setItem('voicestudio.locale', 'en'));
    await page.reload();
    // The install clock keeps ticking while reload waits for the page to load.
    const installClock = page
      .locator('section')
      .filter({ has: page.getByRole('button', { name: 'Cancel', exact: true }) })
      .getByText(/^Elapsed(?: \d+[hms])+$/);
    await installClock.waitFor();
    const shown = Object.fromEntries(
      [...(await installClock.innerText()).matchAll(/(\d+)([hms])/g)].map(([, n, unit]) => [
        unit,
        +n,
      ]),
    );
    const seconds = (shown.h ?? 0) * 3600 + (shown.m ?? 0) * 60 + (shown.s ?? 0);
    assert.ok(seconds >= installing.elapsedMs / 1000, `${seconds}s shown`);
    await app.evaluate(async ({ BrowserWindow }, initial) => {
      const contents = BrowserWindow.getAllWindows()[0].webContents;
      for (let i = 0; i < 4000; i += 1) {
        const status = {
          ...initial,
          elapsedMs: 80_000 + i * 7,
          // Real installs stamp every log line.
          setupProgress: { completedDownloads: 0, activityUpdatedAt: Date.now() + i },
          setupPhase: i % 73 === 0 ? 'downloading_uv' : 'installing_deps',
          logTail: Array.from({ length: 30 }, (_, j) => `Fixture ${i}-${j}`),
        };
        globalThis.__installStatusFixture = status;
        contents.send('backend:status', status);
        if (i % 50 === 0) await new Promise((resolve) => setTimeout(resolve, 0));
      }
    }, installing);
    const send = (status) =>
      app.evaluate(({ BrowserWindow }, next) => {
        globalThis.__installStatusFixture = next;
        BrowserWindow.getAllWindows()[0].webContents.send('backend:status', next);
      }, status);
    await send({ ...ready, stage: 'starting', elapsedMs: 1000 });
    // 'starting' keeps counting on the renderer's own one-second clock, so a
    // slow runner can already show 2s or more. Any value under 80s proves the
    // burst's 80s+ install clock was replaced instead of carried over.
    await page
      .getByTestId('backend-status-pill')
      .getByText(/^Elapsed (?:[1-9]s|[1-5]\ds|1m(?: 1?\ds)?)$/)
      .waitFor();
    await send({ ...ready, stage: 'crashed', message: 'Fixture process exited', exitCode: 1 });
    await page.locator('[data-testid="backend-status-pill"][data-state="failed"]').waitFor();
    await send(ready);
    await page.getByTestId('backend-gate-scroll').waitFor({ state: 'hidden' });
    assert.deepEqual(errors, [], 'status burst must not crash the real renderer');
  });
});

test('a zoomed settings picker keeps the last keyboard option on screen', async (t) => {
  await withApp(t, {}, async ({ app, page }) => {
    const window = await app.browserWindow(page);
    await window.evaluate((w) => {
      w.setMinimumSize(480, 360);
      w.unmaximize();
      w.setContentSize(900, 600);
      w.setResizable(false);
      w.webContents.setZoomFactor(1.5);
    });
    await page.evaluate(() => { location.hash = '/settings/general'; });
    const picker = page.getByRole('button', { name: 'Language', exact: true });
    await picker.scrollIntoViewIfNeeded();
    await picker.click();
    const input = page.getByRole('combobox', { name: 'Language', exact: true });
    const list = page.getByRole('listbox', { name: 'Language', exact: true });
    const options = list.getByRole('option');
    const bounds = await list.evaluate((listbox) => {
      const { top, bottom } = listbox.parentElement.getBoundingClientRect();
      return { top, bottom, height: innerHeight };
    });
    assert.ok(bounds.top >= 0 && bounds.bottom <= bounds.height + 1,
      'The complete popup should fit the viewport: ' + JSON.stringify(bounds));
    const count = await options.count();
    assert.ok(count > 1);
    for (let index = 0; index < count; index++) await input.press('ArrowDown');
    const last = options.last();
    assert.equal(await input.getAttribute('aria-activedescendant'), await last.getAttribute('id'));
    const optionVisible = () => last.evaluate((el) => {
      const { x, y, width, height } = el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(x + width / 2, y + height / 2));
    });
    assert.ok(await optionVisible(), 'The highlighted option should be visible and reachable by pointer');

    await window.evaluate((w) => {
      w.setResizable(true);
      w.setContentSize(900, 480);
      w.setResizable(false);
    });
    await page.waitForFunction(() => {
      const list = document.querySelector('[role="listbox"]');
      return innerHeight <= 322 && list && list.getBoundingClientRect().bottom <= innerHeight;
    });
    assert.equal(await input.getAttribute('aria-activedescendant'), await last.getAttribute('id'));
    assert.ok(await optionVisible(), 'Resizing should keep the active keyboard option in view');
    // The secondary English name is hidden from assistive technology.
    const locale = await last.locator('[lang]:not([aria-hidden="true"])').getAttribute('lang');
    await input.press('Enter');
    await page.waitForFunction((chosen) => document.documentElement.lang === chosen, locale);
  });
});
