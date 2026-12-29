import { SmileIcon, TriangleAlertIcon, XIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import type { EngineBackend } from '@/lib/api/types';
import { engineShortName, expressionCaps } from '@/lib/expression';
import { EmotionInsert } from './emotion-insert';
import { ChipPopover } from './story-chips';
import { STORY_TONES } from './story-directions';
import { replaceTag, type UnsupportedTag } from './story-tags';

/** The tags the active engine performs, each added to the current line on click. */
export function StoryTagsMenu({
  engine,
  target,
  disabled,
  insert,
}: {
  engine: EngineBackend | null;
  /** Which line a tag goes into, in words. */
  target: string;
  disabled: boolean;
  insert: (tag: string) => void;
}) {
  const { t } = useTranslation();
  const caps = expressionCaps(engine);
  const name = engineShortName(engine) || t('engineSidebar.tts');
  const label = `${t('cloneEmotion.title')} · ${t('audiobook.insert_reactions')}`;
  return (
    <ChipPopover
      label={label}
      icon={SmileIcon}
      disabled={disabled}
      className="h-7 max-w-full px-2"
      contentClassName="w-80"
      content={(close) => {
        const add = (tag: string) => {
          insert(tag);
          close();
        };
        return (
          <>
            <div className="flex items-center justify-between gap-2 px-1 pt-0.5 text-xs text-muted-foreground">
              <span className="min-w-0 truncate font-medium">{name}</span>
              <span className="shrink-0">{target}</span>
            </div>
            {caps.tags.length > 0 && (
              <div className="flex max-h-64 flex-wrap gap-1 overflow-y-auto px-1">
                {caps.tags.map((tag) => {
                  const tone = STORY_TONES.find((item) => item.tag === tag);
                  const Icon = tone?.icon;
                  return (
                    <Button key={tag} size="xs" variant="outline" onClick={() => add(tag)}>
                      {Icon && <Icon />}
                      {tone && t(`stories.tones.${tone.key}`)}
                      <span className="font-mono text-[10px] text-muted-foreground">{tag}</span>
                    </Button>
                  );
                })}
              </div>
            )}
            <div className="space-y-1 border-t border-border/50 px-1 pt-2">
              <EmotionInsert caps={caps} engine={name} disabled={disabled} insert={add} />
              {caps.emotion === 'none' && (
                <p className="text-xs text-muted-foreground">
                  {t('expression.unsupported', { engine: name })}
                </p>
              )}
            </div>
          </>
        );
      }}
    >
      {label}
    </ChipPopover>
  );
}

/** Under a line: the tags its engine can't perform, with what works instead. */
export function UnsupportedTagNotes({
  text,
  tags,
  disabled,
  onChange,
}: {
  text: string;
  tags: readonly UnsupportedTag[];
  disabled: boolean;
  onChange: (text: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <ul data-slot="unsupported-tags" className="mt-1 space-y-1">
      {tags.map(({ tag, suggestions }) => (
        <li key={tag} className="flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
          <TriangleAlertIcon className="size-3.5 shrink-0 text-warning" aria-hidden="true" />
          <span className="me-1">{t('audiobook.warn_unknown_tag', { tag })}</span>
          {suggestions.map((next) => {
            const action = `${t('dictation.replacements_to')} ${next}`;
            return (
              <Button
                key={next}
                size="xs"
                variant="outline"
                disabled={disabled}
                aria-label={action}
                title={action}
                className="font-mono text-[11px]"
                onClick={() => onChange(replaceTag(text, tag, next))}
              >
                {next}
              </Button>
            );
          })}
          <Button
            size="icon-xs"
            variant="ghost"
            disabled={disabled}
            aria-label={t('common.remove', { term: tag })}
            title={t('common.remove', { term: tag })}
            onClick={() => onChange(replaceTag(text, tag, ''))}
          >
            <XIcon />
          </Button>
        </li>
      ))}
    </ul>
  );
}
