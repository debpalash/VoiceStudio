import { useState } from 'react';
import { Menu } from '@base-ui/react/menu';
import { MergeIcon, MoreHorizontalIcon, PencilIcon, UserRoundIcon } from 'lucide-react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { buttonVariants } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { isImeComposing } from '@/lib/ime';
import { dubSpeakerNames, renameDubSpeaker, speakerLabel } from './dub-speaker-names';

const ITEM =
  'flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-disabled:opacity-40 data-highlighted:bg-accent';

/** A cast row's speaker: its name, with rename and merge behind one menu. */
export function DubSpeakerName({
  jobId,
  speaker,
  others,
  disabled,
  onMerge,
  plain = false,
}: {
  jobId: string | null | undefined;
  speaker: string;
  /** The speakers this one can be merged into. */
  others: string[];
  disabled: boolean;
  onMerge?: (from: string, into: string) => void;
  /** On a speaker card: the full width and a stronger name, with no person icon (the card has an avatar). */
  plain?: boolean;
}) {
  const { t } = useTranslation();
  const names = useStore(dubSpeakerNames);
  const label = speakerLabel(names, jobId, speaker);
  const [draft, setDraft] = useState<string | null>(null);
  if (draft !== null)
    return (
      <Input
        autoFocus
        dir="auto"
        aria-label={t('segmentEditing.speaker_rename')}
        className={plain ? 'h-7 min-w-0 text-sm' : 'h-8 min-w-0 max-w-[45%] shrink-0 text-xs'}
        maxLength={40}
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={() => {
          renameDubSpeaker(jobId, speaker, draft);
          setDraft(null);
        }}
        onKeyDown={(event) => {
          if (isImeComposing(event)) return;
          if (event.key === 'Enter') event.currentTarget.blur();
          if (event.key === 'Escape') {
            event.stopPropagation();
            setDraft(null);
          }
        }}
      />
    );
  return (
    <span
      className={
        plain
          ? 'flex min-w-0 items-center gap-1 text-sm font-semibold'
          : 'flex min-w-0 max-w-[45%] shrink-0 items-center gap-1 text-xs font-medium'
      }
    >
      {!plain && (
        <UserRoundIcon aria-hidden="true" className="size-3.5 shrink-0 text-muted-foreground" />
      )}
      <span className="truncate" title={label === speaker ? speaker : `${label} (${speaker})`}>
        {label}
      </span>
      {jobId && (
        <Menu.Root>
          <Menu.Trigger
            disabled={disabled}
            aria-label={t('segmentEditing.speaker_actions', { speaker: label })}
            className={buttonVariants({ variant: 'ghost', size: 'icon-xs' })}
          >
            <MoreHorizontalIcon />
          </Menu.Trigger>
          <Menu.Portal>
            <Menu.Positioner sideOffset={6} align="start" className="z-50">
              <Menu.Popup className="min-w-48 rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-lg outline-none">
                <Menu.Item className={ITEM} onClick={() => setDraft(label)}>
                  <PencilIcon className="size-4" />
                  {t('segmentEditing.speaker_rename')}
                </Menu.Item>
                {onMerge &&
                  others.map((other) => (
                    <Menu.Item key={other} className={ITEM} onClick={() => onMerge(speaker, other)}>
                      <MergeIcon className="size-4" />
                      {t('segmentEditing.speaker_merge', {
                        speaker: speakerLabel(names, jobId, other),
                      })}
                    </Menu.Item>
                  ))}
              </Menu.Popup>
            </Menu.Positioner>
          </Menu.Portal>
        </Menu.Root>
      )}
    </span>
  );
}
