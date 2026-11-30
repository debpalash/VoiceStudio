/** Open a named Settings section just as a keyboard or pointer user would. */
export async function openSettingsSection(page, title) {
  const summary = page.locator('summary').filter({ hasText: title });
  const section = summary.locator('..');
  if ((await section.getAttribute('open')) === null) await summary.click();
  return section;
}

export async function openModelRow(row) {
  const toggle = row.locator('button[aria-expanded][aria-controls]').first();
  if ((await toggle.getAttribute('aria-expanded')) === 'false') await toggle.click();
  return row;
}
