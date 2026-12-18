// @ts-expect-error Shared JSX component has no declaration file.
import SearchableSelect from '@shared/components/SearchableSelect';
// @ts-expect-error Shared JSX component has no declaration file.
import LanguageFlag from '@shared/components/LanguageFlag';
import { GlobeIcon } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { APP_LANGUAGE_ITEMS, setAppLanguage, type AppLocale } from '@/i18n';
import { buttonVariants } from '@/components/ui/button';

type Language = (typeof APP_LANGUAGE_ITEMS)[number];

function languageLabel({ value, label }: Language) {
  return (
    <span className="flex min-w-0 items-center gap-2 text-sm">
      <LanguageFlag code={value} />
      <span lang={value} dir="auto" className="truncate">
        {label}
      </span>
    </span>
  );
}

// SearchableSelect uses its text label for both filtering and the trigger's title.
// Keep the native name as the option's accessible name in every interface language.
function searchableName({ label, englishLabel }: Language) {
  return label === englishLabel ? label : `${label} · ${englishLabel}`;
}

function languageOption(item: Language) {
  return (
    <span className="flex min-w-0 items-center gap-2 text-sm">
      <LanguageFlag code={item.value} />
      <span className="min-w-0">
        <span lang={item.value} dir="auto" className="block whitespace-normal break-words">
          {item.label}
        </span>
        {item.englishLabel !== item.label && (
          <span
            aria-hidden="true"
            lang="en"
            dir="ltr"
            className="block truncate text-xs text-muted-foreground"
          >
            {item.englishLabel}
          </span>
        )}
      </span>
    </span>
  );
}

export function AppLanguageSelect({
  compact = false,
  portalContainer,
}: {
  compact?: boolean;
  portalContainer?: HTMLElement | null;
}) {
  const { t, i18n } = useTranslation();
  const [failed, setFailed] = useState(false);
  const current = i18n.resolvedLanguage || i18n.language;
  const label = APP_LANGUAGE_ITEMS.find(({ value }) => value === current)?.label;
  return (
    <div className={compact ? 'app-no-drag size-7 shrink-0' : 'min-w-0'}>
      <SearchableSelect
        ariaLabel={
          compact ? `${t('settings.language_desc')} ${label || current}` : t('settings.language')
        }
        value={current}
        options={APP_LANGUAGE_ITEMS}
        buttonClassName={
          compact
            ? buttonVariants({
                variant: 'ghost',
                size: 'icon-sm',
                className:
                  'app-no-drag text-muted-foreground hover:text-foreground aria-expanded:text-primary [&>span]:text-inherit [&>svg]:hidden',
              })
            : undefined
        }
        renderLabel={searchableName}
        renderValue={
          compact
            ? () => <GlobeIcon aria-hidden="true" className="mx-auto size-4" />
            : languageLabel
        }
        renderOption={languageOption}
        onOpenChange={(open: boolean) => {
          if (open) setFailed(false);
        }}
        onChange={async (locale: AppLocale) => {
          setFailed(false);
          if ((await setAppLanguage(locale)) === false) setFailed(true);
        }}
        menuPortal={portalContainer ?? true}
      />
      {failed && (
        <p
          role="alert"
          className={
            compact
              ? 'fixed inset-x-2 top-14 z-50 mx-auto w-fit max-w-[90vw] rounded-md bg-popover px-3 py-2 text-xs text-destructive shadow-md ring-1 ring-border'
              : 'mt-1 text-xs text-destructive'
          }
        >
          {t('settings.save_failed')}
        </p>
      )}
    </div>
  );
}
