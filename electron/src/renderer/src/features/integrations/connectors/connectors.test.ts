import { expect, it } from 'vitest';
import genericLogo from '@shared/assets/integrations/integration-generic.svg';
import { integrationSlug } from '@shared/config/integration-catalog';
import { CONNECTORS } from '.';
import { connectorSetup } from './build';
import { TOP_INTEGRATIONS } from './priority';
import { INTEGRATION_SETUPS } from '../setup-registry';
import { directoryEntries } from '../directory';

const LOCAL = 'http://127.0.0.1:3900';
const REMOTE = 'https://voice.example.com';

const slugs = CONNECTORS.map((entry) => integrationSlug(entry.name));

it('gives every connector a unique slug that no hand-written setup already owns', () => {
  expect(new Set(slugs).size).toBe(slugs.length);
  for (const slug of slugs) {
    // connectorSetups() is spread first, so a hand-written key would silently win.
    expect(INTEGRATION_SETUPS[slug], slug).toBeDefined();
    expect(INTEGRATION_SETUPS[slug].docs, slug).toBe(
      connectorSetup(CONNECTORS[slugs.indexOf(slug)]).docs,
    );
  }
});

it('links only https official pages and ships a real bundled logo', () => {
  for (const entry of CONNECTORS) {
    expect(entry.url, entry.name).toMatch(/^https:\/\//);
    expect(entry.docs, entry.name).toMatch(/^https:\/\//);
    expect(entry.logo, entry.name).toBeTruthy();
    expect(entry.logo, entry.name).not.toBe(genericLogo);
    expect(entry.capabilities.length, entry.name).toBeGreaterThan(0);
  }
});

it('renders setup for local and remote backends without exporting a credential', () => {
  for (const entry of CONNECTORS) {
    for (const base of [LOCAL, REMOTE]) {
      const blocks = connectorSetup(entry).blocks(base);
      expect(blocks, `${entry.name} @ ${base}`).not.toBeNull();
      expect(blocks!.length, entry.name).toBeGreaterThan(0);
      const text = blocks!.map((block) => block.text).join('\n');
      expect(text, entry.name).toContain(base);
      expect(text, entry.name).not.toMatch(/sk-[A-Za-z0-9]{8,}|Bearer [A-Za-z0-9_-]{16,}/);
    }
    expect(connectorSetup(entry).blocks('ftp://nope'), entry.name).toBeNull();
  }
});

it('lists at least 200 connectable integrations, the top 50 first and in order', () => {
  const visible = directoryEntries();
  expect(visible.length).toBeGreaterThanOrEqual(200);
  expect(visible.slice(0, TOP_INTEGRATIONS.length).map((entry) => entry.slug)).toEqual([
    ...TOP_INTEGRATIONS,
  ]);
});
