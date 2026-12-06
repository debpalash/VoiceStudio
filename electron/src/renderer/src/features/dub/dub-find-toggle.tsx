import { useEffect } from 'react';
import { SearchIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { isImeComposing } from '@/lib/ime';

/**
 * Transcript search behind one toolbar icon: it opens the find row, and so
 * does Ctrl/Cmd+F while the row is closed (the open row takes the shortcut
 * itself to refocus its field). Closing clears the search.
 */
export function DubFindToggle({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  useEffect(() => {
    if (open) return;
    const openOnShortcut = (event: KeyboardEvent) => {
      if (
        event.defaultPrevented ||
        isImeComposing(event) ||
        event.altKey ||
        event.shiftKey ||
        !(event.ctrlKey || event.metaKey) ||
        event.key.toLowerCase() !== 'f' ||
        document.querySelector('[aria-modal="true"], [role="dialog"][data-open], dialog[open]')
      )
        return;
      event.preventDefault();
      onOpenChange(true);
    };
    window.addEventListener('keydown', openOnShortcut);
    return () => window.removeEventListener('keydown', openOnShortcut);
  }, [onOpenChange, open]);
  return (
    <Button
      size="icon-sm"
      variant={open ? 'secondary' : 'ghost'}
      aria-label={t('segment.search_placeholder')}
      title={t('segment.search_placeholder')}
      aria-expanded={open}
      data-slot="dub-find-toggle"
      onClick={() => onOpenChange(!open)}
    >
      <SearchIcon />
    </Button>
  );
}
