import { expect, it } from 'vitest';
import { PRESETS } from '@shared/utils/constants';
import { PRESET_ICONS, plainLabel, presetIcon, presetLabel } from './voice-presets';

const catalogs = import.meta.glob<{ default: { clone: Record<string, string> } }>(
  '../i18n/locales/*.json',
  { eager: true },
);
const PICTOGRAPH = /[\p{Extended_Pictographic}\u{FE0F}]/u;

it('names every preset without emoji, in every language and in the shared list', () => {
  expect(Object.keys(catalogs).length).toBeGreaterThanOrEqual(22);
  for (const [file, catalog] of Object.entries(catalogs))
    for (const preset of PRESETS) {
      const label = catalog.default.clone[`preset_${preset.id}`];
      expect(label, `${file} preset_${preset.id}`).toBeTruthy();
      expect(PICTOGRAPH.test(label), `${file} preset_${preset.id}`).toBe(false);
    }
  for (const preset of PRESETS) expect(PICTOGRAPH.test(preset.name), preset.id).toBe(false);
});

it('draws every preset with an icon of its own', () => {
  for (const preset of PRESETS) expect(PRESET_ICONS[preset.id], preset.id).toBeDefined();
  expect(new Set(PRESETS.map((preset) => presetIcon(preset.id))).size).toBe(PRESETS.length);
});

it('strips emoji a saved or older label may still carry', () => {
  expect(plainLabel('🎙️ Authoritative')).toBe('Authoritative');
  expect(plainLabel('🌶️ Sichuan')).toBe('Sichuan');
  const t = ((key: string, options?: { defaultValue?: string }) =>
    key === 'clone.preset_narrator' ? '🎙️ Narrator' : (options?.defaultValue ?? key)) as never;
  expect(presetLabel(t, 'narrator')).toBe('Narrator');
});
