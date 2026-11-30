import { useState } from 'react';
import { ArrowRightIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { isImeComposing } from '@/lib/ime';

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
      <label className="flex items-center gap-2">
        {t('dub.issue_locate')}
        <Input
          name="cue"
          type="number"
          min={1}
          max={count}
          required
          value={entry ?? (selectedIndex < 0 ? '' : selectedIndex + 1)}
          onChange={(event) => setEntry(event.currentTarget.value)}
          placeholder="1"
          className="h-7 w-[4.5rem] bg-background/70 tabular-nums"
          onFocus={(event) => event.currentTarget.select()}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && isImeComposing(event)) event.preventDefault();
          }}
        />
      </label>
      <span className="tabular-nums" title={t('dub.segment_count', { count })}>
        / {count}
      </span>
      <Button size="icon-xs" variant="ghost" type="submit" aria-label={t('dub.issue_locate')}>
        <ArrowRightIcon className="rtl:rotate-180" />
      </Button>
    </form>
  );
}
