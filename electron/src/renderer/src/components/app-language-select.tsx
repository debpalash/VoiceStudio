// @ts-expect-error Shared JSX component has no declaration file.
import SearchableSelect from '@shared/components/SearchableSelect';
// @ts-expect-error Shared JSX component has no declaration file.
import LanguageFlag from '@shared/components/LanguageFlag';
import { useState } from 'react';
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
  const [failed, setFailed] = useState(false);
  return (
    <div className="min-w-0">
      <SearchableSelect
        ariaLabel={t('settings.language')}
        value={i18n.resolvedLanguage || i18n.language}
        options={APP_LANGUAGE_ITEMS}
        renderValue={languageLabel}
        renderOption={languageLabel}
        onChange={async (locale: AppLocale) => {
          setFailed(false);
          if ((await setAppLanguage(locale)) === false) setFailed(true);
        }}
        menuPortal
      />
      {failed && <p role="alert" className="mt-1 text-xs text-destructive">{t('settings.save_failed')}</p>}
    </div>
  );
}
