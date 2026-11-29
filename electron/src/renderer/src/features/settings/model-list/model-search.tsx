import { SearchIcon, XIcon } from 'lucide-react';
import { useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Input } from '@/components/ui/input';

export function ModelSearch({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation();
  const input = useRef<HTMLInputElement>(null);
  return (
    <div className="flex h-9 min-w-0 items-center gap-2 rounded-full border border-border bg-card px-3 focus-within:border-ring">
      <SearchIcon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
      <Input
        ref={input}
        type="search"
        aria-label={t('modelSettings.searchModels')}
        placeholder={t('modelSettings.searchModels')}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') onChange('');
        }}
        className="h-7 min-w-0 border-0 bg-transparent p-0 text-sm shadow-none focus-visible:ring-0 dark:bg-transparent [&::-webkit-search-cancel-button]:hidden"
      />
      {value && (
        <button
          type="button"
          aria-label={t('common.clear')}
          className="grid size-6 shrink-0 place-items-center rounded-full hover:bg-accent focus-visible:outline-ring"
          onClick={() => {
            onChange('');
            input.current?.focus();
          }}
        >
          <XIcon aria-hidden="true" className="size-3.5" />
        </button>
      )}
    </div>
  );
}
