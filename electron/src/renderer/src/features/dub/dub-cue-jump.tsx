import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Input } from '@/components/ui/input';
import { isImeComposing } from '@/lib/ime';

/** Jump to a cue by number; Enter goes there. */
export function DubCueJump({
  count,
  selectedIndex,
  onJump,
}: {
  count: number;
  selectedIndex: number;
  onJump: (index: number) => void;
}) {
  const { t } = useTranslation();
  const [entry, setEntry] = useState<string | null>(null);
  return (
    <form
      className="flex shrink-0 items-center gap-1 text-xs text-muted-foreground"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setEntry(null);
      }}
      onSubmit={(event) => {
        event.preventDefault();
        const field = event.currentTarget.elements.namedItem('cue');
        if (!(field instanceof HTMLInputElement)) return;
        const number = field.valueAsNumber;
        if (Number.isInteger(number) && number >= 1 && number <= count) {
          setEntry(null);
          onJump(number - 1);
        }
      }}
    >
      <Input
        name="cue"
        type="number"
        min={1}
        max={count}
        required
        aria-label={t('dub.issue_locate')}
        title={t('dub.issue_locate')}
        value={entry ?? (selectedIndex < 0 ? '' : selectedIndex + 1)}
        onChange={(event) => setEntry(event.currentTarget.value)}
        placeholder="1"
        className="h-7 w-12 bg-background/70 px-1 text-center tabular-nums [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
        onFocus={(event) => event.currentTarget.select()}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && isImeComposing(event)) event.preventDefault();
        }}
      />
      <span
        className="hidden tabular-nums @min-[40rem]/script:inline"
        title={t('dub.segment_count', { count })}
      >
        / {count}
      </span>
    </form>
  );
}
