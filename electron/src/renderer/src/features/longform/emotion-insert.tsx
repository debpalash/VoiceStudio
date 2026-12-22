import { HeartPulseIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import type { ExpressionCaps } from '@/lib/api/types';

export function EmotionInsert({
  caps,
  engine,
  disabled,
  insert,
}: {
  caps: ExpressionCaps;
  engine: string;
  disabled: boolean;
  insert: (tag: string) => void;
}) {
  const { t } = useTranslation();
  const supported = caps.emotion === 'graded' || caps.emotion === 'direction';
  return (
    <Button
      size="xs"
      variant="ghost"
      disabled={disabled}
      aria-disabled={!supported || undefined}
      title={
        supported
          ? undefined
          : caps.emotion === 'preset'
            ? t('convert.cloning_required')
            : t('expression.unsupported', { engine })
      }
      className="aria-disabled:opacity-45"
      onClick={() => {
        if (supported) insert('[emotion:]');
      }}
    >
      <HeartPulseIcon />
      {t('cloneEmotion.title')}
    </Button>
  );
}

export function emotionEdit(text: string, start: number, end: number, tag: string) {
  const snippet = start === end ? tag : tag + text.slice(start, end) + tag;
  return { snippet, caret: start + tag.length - 1 };
}
