import { LightbulbIcon, XIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { Button, buttonVariants } from '@/components/ui/button';
import { useLatestOutput } from '@/lib/store/output';

const STORAGE_KEY = 'voicestudio.clone.expression-tip.v1';

function readSeen(): boolean {
  try {
    return typeof localStorage !== 'undefined' && localStorage.getItem(STORAGE_KEY) === 'seen';
  } catch {
    return false;
  }
}

const tipStore = new Store<boolean>(readSeen());

/** Hide the tip for good: dismissed, or the user found Emotion on their own. */
export function markExpressionTipSeen(): void {
  if (tipStore.state) return;
  tipStore.setState(() => true);
  try {
    localStorage.setItem(STORAGE_KEY, 'seen');
  } catch {
    // Private mode: the tip stays hidden for this session.
  }
}

/** One-time pointer to expressive controls after the first take (#3422). */
export function ExpressionTip() {
  const { t } = useTranslation();
  const seen = useStore(tipStore);
  const { result } = useLatestOutput();
  if (seen || !result) return null;
  return (
    <Popover>
      <PopoverTrigger
        aria-label={t('expression.tip')}
        title={t('expression.tip')}
        className={buttonVariants({ variant: 'ghost', size: 'icon-sm', className: 'text-primary' })}
      >
        <LightbulbIcon aria-hidden="true" />
      </PopoverTrigger>
      <PopoverContent
        side="top"
        aria-label={t('cloneEmotion.title')}
        className="flex w-64 max-w-[var(--available-width)] items-start gap-2 p-3"
      >
        <p role="status" className="min-w-0 flex-1 text-sm">
          {t('expression.tip')}
        </p>
        <Button
          type="button"
          variant="ghost"
          size="icon-xs"
          aria-label={t('common.dismiss')}
          onClick={markExpressionTipSeen}
        >
          <XIcon aria-hidden="true" />
        </Button>
      </PopoverContent>
    </Popover>
  );
}
