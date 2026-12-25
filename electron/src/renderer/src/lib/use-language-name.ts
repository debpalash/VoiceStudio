import { useTranslation } from 'react-i18next';
import { languageDisplayName } from './language-options';

/** Words a stored language ("Spanish" or "es") in the language of the app. */
export function useLanguageName() {
  const { i18n } = useTranslation();
  return (language: string) => languageDisplayName(language, i18n?.language || 'en');
}
