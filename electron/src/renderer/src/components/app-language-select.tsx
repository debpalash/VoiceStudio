// @ts-expect-error Shared JSX component has no declaration file.
import SearchableSelect from '@shared/components/SearchableSelect';
// @ts-expect-error Shared JSX component has no declaration file.
import LanguageFlag from '@shared/components/LanguageFlag';
import { useTranslation } from 'react-i18next';
import { APP_LANGUAGE_ITEMS, setAppLanguage, type AppLocale } from '@/i18n';

function languageLabel({ value, label }: (typeof APP_LANGUAGE_ITEMS)[number]) {
  return (
    <span className="flex min-w-0 items-center gap-2 text-sm">
      <LanguageFlag code={value} />
      <span lang={value} dir="auto" className="truncate">
        {label}
      </span>
    </span>
  );
}

export function AppLanguageSelect() {
  const { t, i18n } = useTranslation();
  return (
    <SearchableSelect
      ariaLabel={t('settings.language')}
      value={i18n.resolvedLanguage || i18n.language}
      options={APP_LANGUAGE_ITEMS}
      renderValue={languageLabel}
      renderOption={languageLabel}
      onChange={(locale: AppLocale) => void setAppLanguage(locale)}
      menuPortal
    />
  );
}
