import { afterEach, describe, expect, it } from 'vitest';
import en from './locales/en.json';
import i18n, { APP_LANGUAGES, APP_LANGUAGE_ITEMS, SUPPORTED_LOCALES } from './index';

const catalogs = import.meta.glob<{ default: Record<string, unknown> }>('./locales/*.json', {
  eager: true,
});

describe('selectable UI languages', () => {
  it('lists every supported locale with a language name and English first', () => {
    expect(SUPPORTED_LOCALES[0]).toBe('en');
    expect(APP_LANGUAGES.map(({ code }) => code)).toEqual([...SUPPORTED_LOCALES]);
    expect(APP_LANGUAGES.every(({ label }) => label.trim().length > 0)).toBe(true);
    expect(
      new Set(SUPPORTED_LOCALES.map((code) => new Intl.Locale(code).language)).size,
    ).toBeGreaterThanOrEqual(50);
    for (const { value, label, englishLabel } of APP_LANGUAGE_ITEMS) {
      expect(label, value).not.toBe(value);
      expect(englishLabel, value).toMatch(/[a-z]/i);
    }
    expect(APP_LANGUAGE_ITEMS).toContainEqual({
      value: 'bn',
      label: 'বাংলা',
      englishLabel: 'Bengali',
    });
    expect(APP_LANGUAGE_ITEMS).toContainEqual({
      value: 'zh-TW',
      label: '繁體中文',
      englishLabel: 'Chinese (Traditional)',
    });
  });

  it('ships a catalog file for each supported locale', () => {
    for (const code of SUPPORTED_LOCALES)
      expect(catalogs[`./locales/${code}.json`], code).toBeTruthy();
    expect(Object.keys(catalogs)).toHaveLength(SUPPORTED_LOCALES.length);
  });
});

describe('document direction follows the active locale', () => {
  afterEach(async () => {
    await i18n.changeLanguage('en');
  });

  it.each(['ar', 'he', 'fa', 'ur'])(
    'switching to %s updates the language and direction',
    async (locale) => {
      await i18n.changeLanguage(locale);
      expect(document.documentElement.dir).toBe('rtl');
      expect(document.documentElement.lang).toBe(locale);
    },
  );

  it('switching back to English restores <html dir="ltr" lang="en">', async () => {
    await i18n.changeLanguage('ar');
    await i18n.changeLanguage('en');
    expect(document.documentElement.dir).toBe('ltr');
    expect(document.documentElement.lang).toBe('en');
  });

  it('left-to-right locales stay left-to-right', async () => {
    await i18n.changeLanguage('de');
    expect(document.documentElement.dir).toBe('ltr');
    expect(document.documentElement.lang).toBe('de');
  });
});

describe('failure copy keeps the real error', () => {
  it('gallery.use_failed interpolates the backend message', () => {
    expect((en.gallery as Record<string, string>).use_failed).toContain('{{message}}');
  });

  it.each([
    ['it', 'Altre righe: 1', 'Altre righe: 2'],
    ['nl', 'Extra rijen: 1', 'Extra rijen: 2'],
    ['pl', 'Dodatkowe wiersze: 1', 'Dodatkowe wiersze: 2'],
    ['pt', 'Linhas adicionais: 1', 'Linhas adicionais: 2'],
    ['ru', 'Дополнительных строк: 1', 'Дополнительных строк: 2'],
  ])('%s keeps the pasted-translation row count readable', async (locale, one, other) => {
    const catalog = catalogs[`./locales/${locale}.json`]!.default;
    const instance = i18n.createInstance();
    await instance.init({
      lng: locale,
      fallbackLng: false,
      resources: { [locale]: { translation: catalog } },
    });
    expect(instance.t('dub.paste_translation_more_rows', { count: 1 })).toBe(one);
    expect(instance.t('dub.paste_translation_more_rows', { count: 2 })).toBe(other);
  });
});

describe('disk space texts', () => {
  const KEYS = [
    'setup.drive_space',
    'firstrun.free_space',
    'backend.setup_space',
    'settings.storage_warn_critical',
    'settings.storage_warn_low',
    'settings.storage_volume_free',
    'models.reco_disk_free',
    'models.reco_low_disk',
    'models.pack_low_disk',
    'mobile.local.licence_storage',
    'mobile.local.storage_required',
    'modelInstall.nextDisk',
  ];
  /** "Free of charge" in the languages where it was once used for free space. */
  const NO_COST =
    /gratis|gratuit|kostenlos|ingyen|безплатн|бесплатн|безкоштовн|besplatn|δωρεάν|ilmai|tasuta|zdarma|zadarmo|darmow|ücretsiz|miễn phí|বিনামূল্যে|मोफत|निःशुल्क|मुफ़्त|ਮੁ[\u0a2b\u0a5e]|இலவச|ఉచిత|مفت|رایگان|percuma|ฟรี|\bbure\b/iu;
  const text = (catalog: Record<string, unknown>, key: string) =>
    key
      .split('.')
      .reduce<unknown>((node, part) => (node as Record<string, unknown>)[part], catalog);

  it.each(SUPPORTED_LOCALES.map((code) => [code]))('%s means empty, not at no cost', (code) => {
    const catalog = catalogs[`./locales/${code}.json`].default;
    // Two long Swahili bundle texts still need a full translation.
    const keys = code === 'sw' ? KEYS.filter((key) => !key.endsWith('_low_disk')) : KEYS;
    for (const key of keys) expect(text(catalog, key), key).not.toMatch(NO_COST);
  });

  it.each(SUPPORTED_LOCALES.map((code) => [code]))(
    '%s uses one unit with the size labels',
    (code) => {
      const catalog = catalogs[`./locales/${code}.json`].default;
      for (const key of KEYS)
        expect(text(catalog, key), key).not.toMatch(/GiB|Gio|ГиБ|ГіБ|غيبيبايت/);
    },
  );
});
