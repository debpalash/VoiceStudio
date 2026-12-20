import { SearchIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Input } from '@/components/ui/input';

export function WorkspaceSearch({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <label className="relative block min-w-0">
      <SearchIcon
        aria-hidden="true"
        className="pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
      />
      <Input
        type="search"
        className="ps-9"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={t('common.search')}
        aria-label={t('common.search')}
      />
    </label>
  );
}
