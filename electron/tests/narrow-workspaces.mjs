import assert from 'node:assert/strict';

async function reachable(control) {
  await control.scrollIntoViewIfNeeded();
  const result = await control.evaluate((element) => {
    const rect = element.getBoundingClientRect();
    return [0.1, 0.5, 0.9].every((fraction) =>
      element.contains(document.elementFromPoint(rect.left + rect.width * fraction, rect.top + rect.height / 2)),
    );
  });
  assert(result, `Covered or clipped control ${control}`);
}

export async function checkNarrowWorkspaces(page, base) {
  await page.setViewportSize({ width: 390, height: 720 });
  const main = page.locator('[data-slot=workspace-content]:visible');
  const button = (name) => main.getByRole('button', { name, exact: true });
  await page.goto(base + '/#/');
  // Model web deployment at phone width, where there are no native caption buttons.
  const style = await page.addStyleTag({ content: `
    .app-surface { --native-controls-width: 0.875rem; }
    [data-slot=account-corner] { right: var(--native-controls-width); }
  ` });
  const header = main.locator('[data-slot=workspace-header]');
  await header.getByRole('button', { name: 'More actions', exact: true }).waitFor();
  await reachable(header.getByRole('link', { name: 'Projects' }));
  await reachable(header.getByRole('heading', { name: 'Home' }));
  for (const [route, name] of [
    ['projects', 'Project handoff and backup'],
    ['batch', 'Refresh'],
    ['settings/appearance', 'Reset to default'],
  ]) {
    await page.goto(base + '/#/' + route);
    // Refresh ignores pointer events during the initial queue fetch.
    await button(name).click({ trial: true });
    await reachable(button(name));
  }
  await page.goto(base + '/#/settings/performance');
  await main.locator('summary').filter({ hasText: 'Python runtime' }).click();
  await reachable(button('Quick search'));
  await reachable(button('Choose interpreter'));
  await page.goto(base + '/#/gallery');
  const zones = main.getByRole('group').filter({ has: page.getByRole('button', { name: 'My Imports' }) }).getByRole('button');
  await zones.first().focus();
  for (const [index, key] of [[0, null], [1, 'Tab'], [2, 'Tab'], [1, 'Shift+Tab'], [0, 'Shift+Tab']]) {
    if (key) await page.keyboard.press(key);
    await reachable(zones.nth(index));
    assert(await zones.nth(index).evaluate((element) => document.activeElement === element));
  }

  await page.goto(base + '/#/workflows');
  const more = button('Workflows · More actions');
  await reachable(more);
  await more.press('Enter');
  const duplicate = page.getByRole('menuitem', { name: 'Duplicate' });
  await reachable(duplicate);
  await duplicate.press('Enter');
  await more.press('Enter');
  const remove = page.getByRole('menuitem', { name: 'Delete' });
  await reachable(remove);
  assert(await remove.isEnabled());
  await page.keyboard.press('Escape');
  await style.evaluate((node) => node.remove());
}
