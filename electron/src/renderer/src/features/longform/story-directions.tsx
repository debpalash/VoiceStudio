import { EmotionInsert } from './emotion-insert';
import { useEngines } from '@/hooks/use-engines';
import { engineShortName, expressionCaps } from '@/lib/expression';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import {
  AnnoyedIcon,
  CircleCheckIcon,
  CircleQuestionMarkIcon,
  LaughIcon,
  WindIcon,
  ZapIcon,
} from 'lucide-react';

export const STORY_TONES = [
  { tag: '[laughter]', icon: LaughIcon, key: 'laugh' },
  { tag: '[sigh]', icon: WindIcon, key: 'sigh' },
  { tag: '[question-en]', icon: CircleQuestionMarkIcon, key: 'question' },
  { tag: '[surprise-wa]', icon: ZapIcon, key: 'surprise' },
  { tag: '[confirmation-en]', icon: CircleCheckIcon, key: 'confirm' },
  { tag: '[dissatisfaction-hnn]', icon: AnnoyedIcon, key: 'dissatisfaction' },
] as const;

export function StoryDirections({
  disabled,
  insert,
}: {
  disabled: boolean;
  insert: (tag: string) => void;
}) {
  const { t } = useTranslation();
  const { activeTts } = useEngines();
  const caps = expressionCaps(activeTts);
  const known = STORY_TONES.filter((tone) => caps.tags.includes(tone.tag));
  const tags = known.length ? known.map((tone) => tone.tag as string) : caps.tags;
  if (known.length && caps.tags.includes('[breath]')) tags.push('[breath]');
  return (
    <div className="flex flex-wrap gap-1 px-1">
      <EmotionInsert
        caps={caps}
        engine={engineShortName(activeTts) || t('engineSidebar.tts')}
        disabled={disabled}
        insert={insert}
      />
      {tags.map((tag) => {
        const tone = known.find((tone) => tone.tag === tag);
        const Icon = tone?.icon;
        return (
          <Button
            key={tag}
            size="xs"
            variant="outline"
            disabled={disabled}
            title={tag}
            onClick={() => insert(tag)}
          >
            {Icon && <Icon />}
            {tone ? t(`stories.tones.${tone.key}`) : tag}
          </Button>
        );
      })}
    </div>
  );
}
