import languageCodes from '@shared/language-codes.json';
import languageRegions from '@shared/language-regions.json';
import { LANG_CODES } from '@shared/utils/languages';
import { TARGET_ONLY_LANGUAGES } from './translation-targets';
import { normalizeSearch, type SearchOption } from './language-search';
import type { QueryClient } from '@tanstack/react-query';
import type { EnginesResponse } from './api/types';
import { LANGUAGE_VARIANTS } from './language-variants';

const codes: Record<string, string> = {
  ...languageCodes,
  ...Object.fromEntries(LANG_CODES.map((item) => [item.label.toLowerCase(), item.code])),
  ...Object.fromEntries(TARGET_ONLY_LANGUAGES.map((item) => [item.label.toLowerCase(), item.code])),
  // #3143: regional choices carry their BCP-47 tag for names, flags and search.
  ...Object.fromEntries(
    Object.entries(LANGUAGE_VARIANTS).map(([name, variant]) => [
      name.toLowerCase(),
      variant.dialect,
    ]),
  ),
};
// Codes compare case-insensitively: dub segments store picker tags such as
// "cmn-Hans", which must meet the engine's "chinese (simplified)" (#3685).
const codeValues = new Set(Object.values(codes).map((code) => code.toLowerCase()));
// These display names are accepted by the backend; keep persisted values unchanged.
export function languageCode(name: string) {
  const key = name.toLowerCase();
  return Object.hasOwn(codes, key) ? codes[key] : '';
}

/** Names and codes of one engine's list; pickers check every language against it per render. */
const supportedIndex = new WeakMap<readonly string[], { names: Set<string>; codes: Set<string> }>();
function indexSupported(supported: readonly string[]) {
  let index = supportedIndex.get(supported);
  if (!index) {
    const names = new Set<string>();
    const codes = new Set<string>();
    for (const candidate of supported) {
      const other = candidate.toLowerCase();
      names.add(other);
      codes.add(languageCode(candidate).toLowerCase() || other);
    }
    index = { names, codes };
    supportedIndex.set(supported, index);
  }
  return index;
}

export function languageSupported(name: string, supported?: readonly string[] | null) {
  const key = name.toLowerCase();
  if (key === 'auto' || supported == null) return true;
  const code = languageCode(name).toLowerCase() || (codeValues.has(key) ? key : '');
  const index = indexSupported(supported);
  return index.names.has(key) || Boolean(code && index.codes.has(code));
}

/** Shared guard for persisted selections after an engine switch. Unknown metadata remains open. */
export function ttsLanguagesSupported(
  data:
    | {
        tts?: {
          active: string | null;
          backends: { id: string; supported_language_names?: string[] | null }[];
        };
      }
    | undefined,
  languages: string[],
) {
  const selected = data?.tts?.backends.find((engine) => engine.id === data.tts?.active);
  return languages.every((language) =>
    languageSupported(language, selected?.supported_language_names),
  );
}

export function cachedTtsLanguagesSupported(
  client: QueryClient,
  _operation: string,
  languages: string[],
) {
  const state = client.getQueryState(['engines']);
  if (state?.status === 'error' || state?.isInvalidated) return true;
  return ttsLanguagesSupported(client.getQueryData<EnginesResponse>(['engines']), languages);
}

export interface LanguageOption extends SearchOption {
  code: string;
  native: string;
}
const cache = new Map<string, Map<string, LanguageOption>>();
export function languageOptions(
  names: string[],
  locale: string,
  autoLabel: string,
): LanguageOption[] {
  let entries = cache.get(locale);
  if (!entries) {
    entries = new Map();
    cache.set(locale, entries);
  }
  const display = new Intl.DisplayNames([locale, 'en'], { type: 'language', fallback: 'none' });
  const regionDisplay = new Intl.DisplayNames([locale, 'en'], { type: 'region', fallback: 'none' });
  const englishRegions = new Intl.DisplayNames(['en'], { type: 'region', fallback: 'none' });
  return [...new Set(names)].map((value) => {
    if (value.toLowerCase() === 'auto')
      return {
        value,
        label: autoLabel,
        native: '',
        code: '',
        search: [normalizeSearch(autoLabel), 'auto'],
        pinned: true,
      };
    const cached = entries.get(value);
    if (cached) return cached;
    const code = languageCode(value);
    let label = value,
      native = '';
    if (code) {
      try {
        label = display.of(code) || value;
        native =
          new Intl.DisplayNames([code], { type: 'language', fallback: 'none' }).of(code) || '';
      } catch {
        /* A language without ICU data retains its canonical name. */
      }
    }
    const region = (languageRegions as Record<string, string>)[code === 'zh' ? 'cmn-Hans' : code];
    const flagAliases =
      region && /^[A-Z]{2}$/.test(region)
        ? [
            region,
            regionDisplay.of(region) || '',
            englishRegions.of(region) || '',
            String.fromCodePoint(...[...region].map((char) => char.charCodeAt(0) + 127397)),
          ]
        : [];
    // Regional/script variants (pt-BR, cmn-Hant) group under their primary language.
    const family = code.includes('-') ? code.split('-')[0] : undefined;
    let familyLabel = '';
    if (family) {
      try {
        familyLabel = display.of(family) || '';
      } catch {
        /* Fall back to the canonical name's base below. */
      }
      familyLabel ||= value.replace(/\s*\(.*\)$/, '');
    }
    const aliases =
      code === 'zh' ? ['mandarin'] : code === 'tl' ? ['tagalog'] : code === 'ckb' ? ['sorani'] : [];
    const option = {
      value,
      label,
      code,
      native,
      ...(family ? { family, familyLabel } : {}),
      search: [
        ...new Set(
          [value, label, native, code, ...flagAliases, ...aliases]
            .map(normalizeSearch)
            .filter(Boolean),
        ),
      ],
    };
    entries.set(value, option);
    return option;
  });
}

/** The app keeps languages by English name or code; this is the one to show. */
export function languageDisplayName(language: string, locale: string): string {
  if (languageCode(language)) return languageOptions([language], locale, language)[0].label;
  if (!/^[a-z]{2,3}(-[A-Za-z0-9]+)*$/.test(language)) return language;
  try {
    return (
      new Intl.DisplayNames([locale, 'en'], { type: 'language', fallback: 'none' }).of(language) ||
      language
    );
  } catch {
    return language;
  }
}
