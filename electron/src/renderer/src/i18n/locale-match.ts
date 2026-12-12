// Keep this module independent of i18next, localStorage and the renderer. The
// shared preferences store and the main-process recovery page use it too.
export const SUPPORTED_LOCALES = [
  'en',
  'af',
  'ar',
  'bn',
  'bg',
  'ca',
  'zh-CN',
  'zh-TW',
  'hr',
  'cs',
  'da',
  'nl',
  'et',
  'fil',
  'fi',
  'fr',
  'gl',
  'de',
  'el',
  'gu',
  'he',
  'hi',
  'hu',
  'id',
  'it',
  'ja',
  'kn',
  'ko',
  'ms',
  'ml',
  'mr',
  'ne',
  'nb',
  'fa',
  'pl',
  'pt',
  'pa',
  'ro',
  'ru',
  'sr',
  'sk',
  'es',
  'sw',
  'sv',
  'ta',
  'te',
  'th',
  'tr',
  'uk',
  'ur',
  'vi',
] as const;

export type AppLocale = (typeof SUPPORTED_LOCALES)[number];

/** Match desktop/browser language tags to a bundled translation. */
export function matchLocale<T extends string>(
  value: string | null | undefined,
  supported: readonly T[],
): T | null {
  if (!value) return null;
  let locale: Intl.Locale;
  try {
    locale = new Intl.Locale(value.trim().replaceAll('_', '-'));
  } catch {
    return null;
  }
  const exact = supported.find((item) => item.toLowerCase() === locale.baseName.toLowerCase());
  if (exact) return exact;
  if (locale.language === 'zh') {
    const traditional = locale.script
      ? locale.script === 'Hant'
      : ['TW', 'HK', 'MO'].includes(locale.region ?? '');
    return supported.find((item) => item === (traditional ? 'zh-TW' : 'zh-CN')) ?? null;
  }
  // Intl.Locale canonicalizes iw to he and tl to fil. Generic Norwegian
  // tags still use no, while the bundled translation is Bokmål (nb).
  const language = supported.find((item) => item === locale.language);
  if (language) return language;
  return locale.language === 'no' ? (supported.find((item) => item === 'nb') ?? null) : null;
}

export function browserLocale(): AppLocale {
  if (typeof navigator === 'undefined') return 'en';
  const preferred = navigator.languages?.length ? navigator.languages : [navigator.language];
  for (const candidate of preferred) {
    const locale = matchLocale(candidate, SUPPORTED_LOCALES);
    if (locale) return locale;
  }
  return 'en';
}
