import i18next from 'i18next';
import { initReactI18next } from 'react-i18next';
import en from './locales/en.json';
import { browserLocale, matchLocale, SUPPORTED_LOCALES, type AppLocale } from './locale-match';
import { onStorageKey } from '@/lib/storage-events';

export { SUPPORTED_LOCALES, type AppLocale };

const LOCALE_KEY = 'voicestudio.locale';
const localeModules = import.meta.glob<{ default: Record<string, unknown> }>([
  './locales/*.json',
  '!./locales/en.json',
]);
const loading = new Map<AppLocale, Promise<void>>();

function normalizeLocale(value: string | null | undefined): AppLocale | null {
  return matchLocale(value, SUPPORTED_LOCALES);
}

function initialLocale(): AppLocale {
  try {
    const saved = normalizeLocale(localStorage.getItem(LOCALE_KEY));
    if (saved) return saved;
  } catch {
    // Storage can be unavailable in hardened browser contexts.
  }
  return browserLocale();
}

async function loadLocale(locale: AppLocale): Promise<void> {
  if (locale === 'en' || i18next.hasResourceBundle(locale, 'translation')) return;
  const pending = loading.get(locale);
  if (pending) return pending;
  const load = localeModules[`./locales/${locale}.json`];
  if (!load) throw new Error(`Missing UI locale bundle: ${locale}`);
  const promise = load()
    .then((module) => {
      i18next.addResourceBundle(locale, 'translation', module.default, true, true);
      // On first load, i18next may have resolved English while the requested
      // language was downloading. Re-resolve only if it is still selected.
      if (i18next.language === locale && i18next.resolvedLanguage !== locale) {
        return i18next.changeLanguage(locale).then(() => undefined);
      }
    })
    .finally(() => loading.delete(locale));
  loading.set(locale, promise);
  return promise;
}

function applyDocumentLanguage(locale: string) {
  if (typeof document === 'undefined') return;
  document.documentElement.lang = locale;
  document.documentElement.dir = i18next.dir(locale);
}

const selectedLocale = initialLocale();

void i18next
  .use(initReactI18next)
  .init({
    resources: { en: { translation: en } },
    lng: selectedLocale,
    fallbackLng: 'en',
    partialBundledLanguages: true,
    interpolation: { escapeValue: false },
    returnNull: false,
    react: { bindI18n: 'languageChanged', bindI18nStore: 'added' },
  })
  .catch(() => {});

i18next.on('languageChanged', (locale) => {
  applyDocumentLanguage(locale);
  const normalized = normalizeLocale(locale);
  if (normalized) void loadLocale(normalized).catch(() => {});
});
applyDocumentLanguage(selectedLocale);
void loadLocale(selectedLocale).catch(() => {});

// Native labels should remain recognizable even on a device without a
// matching Intl.DisplayNames locale. Distinguish Chinese by script.
const LANGUAGES: Record<AppLocale, [native: string, english: string]> = {
  en: ['English', 'English'],
  af: ['Afrikaans', 'Afrikaans'],
  ar: ['العربية', 'Arabic'],
  bn: ['বাংলা', 'Bengali'],
  bg: ['Български', 'Bulgarian'],
  ca: ['Català', 'Catalan'],
  'zh-CN': ['简体中文', 'Chinese (Simplified)'],
  'zh-TW': ['繁體中文', 'Chinese (Traditional)'],
  hr: ['Hrvatski', 'Croatian'],
  cs: ['Čeština', 'Czech'],
  da: ['Dansk', 'Danish'],
  nl: ['Nederlands', 'Dutch'],
  et: ['Eesti', 'Estonian'],
  fil: ['Filipino', 'Filipino'],
  fi: ['Suomi', 'Finnish'],
  fr: ['Français', 'French'],
  gl: ['Galego', 'Galician'],
  de: ['Deutsch', 'German'],
  el: ['Ελληνικά', 'Greek'],
  gu: ['ગુજરાતી', 'Gujarati'],
  he: ['עברית', 'Hebrew'],
  hi: ['हिन्दी', 'Hindi'],
  hu: ['Magyar', 'Hungarian'],
  id: ['Bahasa Indonesia', 'Indonesian'],
  it: ['Italiano', 'Italian'],
  ja: ['日本語', 'Japanese'],
  kn: ['ಕನ್ನಡ', 'Kannada'],
  ko: ['한국어', 'Korean'],
  ms: ['Bahasa Melayu', 'Malay'],
  ml: ['മലയാളം', 'Malayalam'],
  mr: ['मराठी', 'Marathi'],
  ne: ['नेपाली', 'Nepali'],
  nb: ['Norsk bokmål', 'Norwegian Bokmål'],
  fa: ['فارسی', 'Persian'],
  pl: ['Polski', 'Polish'],
  pt: ['Português', 'Portuguese'],
  pa: ['ਪੰਜਾਬੀ', 'Punjabi'],
  ro: ['Română', 'Romanian'],
  ru: ['Русский', 'Russian'],
  sr: ['Српски', 'Serbian'],
  sk: ['Slovenčina', 'Slovak'],
  es: ['Español', 'Spanish'],
  sw: ['Kiswahili', 'Swahili'],
  sv: ['Svenska', 'Swedish'],
  ta: ['தமிழ்', 'Tamil'],
  te: ['తెలుగు', 'Telugu'],
  th: ['ไทย', 'Thai'],
  tr: ['Türkçe', 'Turkish'],
  uk: ['Українська', 'Ukrainian'],
  ur: ['اردو', 'Urdu'],
  vi: ['Tiếng Việt', 'Vietnamese'],
};

export const APP_LANGUAGES = SUPPORTED_LOCALES.map((code) => {
  const [label, englishLabel] = LANGUAGES[code];
  return { code, label, englishLabel };
});
export const APP_LANGUAGE_ITEMS = APP_LANGUAGES.map(({ code, label, englishLabel }) => ({
  value: code,
  label,
  englishLabel,
}));

let languageRequest = 0;

// A language pulled by Cloud sync (or chosen in another window) applies here too.
onStorageKey(LOCALE_KEY, () => {
  let saved: AppLocale | null = null;
  try {
    saved = normalizeLocale(localStorage.getItem(LOCALE_KEY));
  } catch {
    return;
  }
  if (saved && saved !== i18next.language) void setAppLanguage(saved);
});

export async function setAppLanguage(locale: AppLocale) {
  const request = ++languageRequest;
  try {
    await loadLocale(locale);
  } catch {
    return request === languageRequest ? false : undefined;
  }
  // Bundles may finish out of order; only the latest user choice may apply.
  if (request !== languageRequest) return;
  try {
    await i18next.changeLanguage(locale);
  } catch {
    return request === languageRequest ? false : undefined;
  }
  if (request !== languageRequest) return;
  try {
    localStorage.setItem(LOCALE_KEY, locale);
  } catch {
    // The in-memory choice still applies for this session.
  }
  return true;
}

export default i18next;
