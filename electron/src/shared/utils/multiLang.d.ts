export interface MultiLanguageTarget {
  lang: string;
  code: string;
}

interface TranslationCue {
  text?: string;
  text_original?: string;
  translations?: Record<string, string>;
  silentTranslationLanguages?: string[];
  translate_errors?: Record<string, string>;
  translate_error?: string;
}

export function hasCompleteTranslation(
  segments: TranslationCue[],
  languageCode: string,
): boolean;

export function multiLangTargets(
  activeLanguage: string,
  activeCode: string,
  selected: MultiLanguageTarget[],
): MultiLanguageTarget[];

export function translationProgressByCode(
  segments: TranslationCue[],
  targets: MultiLanguageTarget[],
): Record<string, { ready: number; total: number }>;
