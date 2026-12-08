import { expect, it } from 'vitest';
import genericLogo from '@shared/assets/integrations/integration-generic.svg';
import { integrationSlug } from '@shared/config/integration-catalog';
import { CONNECTORS } from '.';
import { connectorSetup } from './build';
import { TOP_INTEGRATIONS } from './priority';
import { INTEGRATION_SETUPS } from '../setup-registry';
import { directoryEntries } from '../directory';
import type { SetupBlock } from '../setup-registry';
import en from '@/i18n/locales/en.json';

const LOCAL = 'http://127.0.0.1:3900';
const REMOTE = 'https://voice.example.com';
const INSECURE = 'http://voice.example.com';

/** The English text of a catalog key such as `integrationCatalog.steps.pasteUrl`. */
function english(key: string): string {
  const value = key.split('.').reduce<unknown>(
    (node, part) => (node as Record<string, unknown> | undefined)?.[part],
    en,
  );
  expect(typeof value, `missing en.json key ${key}`).toBe('string');
  return value as string;
}

/** Everything a user reads in a block: its copyable text plus translated prose. */
function readable(block: SetupBlock): { text: string; prose: string[] } {
  return {
    text: block.text,
    prose: [
      ...(block.hintKey ? [block.hintKey] : []),
      ...(block.steps ?? []).map((step) => step.key),
      ...(block.notes ?? []).map((note) => note.key),
    ].map(english),
  };
}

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
      const withheld = blocks![0].hintKey === 'integrationCatalog.keylessRemoteHint';
      if (!withheld) expect(text, entry.name).toContain(base);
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

it('gives a remote https backend its API key, or withholds setup the client cannot authenticate', () => {
  for (const entry of CONNECTORS) {
    // Hosted connector UIs take the URL; the key goes in the vendor's auth field (mcpUiHint).
    if (entry.shape.kind === 'mcpUi') continue;
    const blocks = connectorSetup(entry).blocks(REMOTE)!;
    if (entry.shape.kind === 'custom' && entry.shape.keyless) {
      expect(blocks, entry.name).toEqual([
        expect.objectContaining({ hintKey: 'integrationCatalog.keylessRemoteHint', text: '' }),
      ]);
      continue;
    }
    const text = blocks.map((block) => block.text).join('\n');
    expect(text, `${entry.name} cannot authenticate`).toContain('OMNIVOICE_API_KEY');
  }
});

it('never asks for an API key when the backend takes none (loopback) or must not get one (plain http)', () => {
  for (const entry of CONNECTORS) {
    for (const base of [LOCAL, INSECURE]) {
      for (const block of connectorSetup(entry).blocks(base)!) {
        expect(block.text, `${entry.name} @ ${base}`).not.toContain('OMNIVOICE_API_KEY');
        // What the user is told to do (the copyable values and the steps) never
        // involves a key; hints and notes may still explain why none is used.
        const instructions = [block.text, ...(block.steps ?? []).map((step) => english(step.key))];
        for (const line of instructions) {
          expect(line, `${entry.name} @ ${base}`).not.toMatch(/API key|Bearer token|Secret Token/i);
        }
      }
    }
  }
});

it('keeps walkthrough prose in the locale catalog, not in copyable text', () => {
  for (const entry of CONNECTORS) {
    for (const base of [LOCAL, REMOTE, INSECURE]) {
      for (const block of connectorSetup(entry).blocks(base)!) {
        readable(block); // every hint, step and note key resolves in en.json
        // A numbered step written into the snippet would stay English in every language.
        expect(block.text, `${entry.name} @ ${base}`).not.toMatch(/^\d+\. /m);
      }
    }
  }
});
