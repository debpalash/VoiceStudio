import { EmotionInsert } from './emotion-insert';
import { useEngines } from '@/hooks/use-engines';
import { engineShortName, expressionCaps } from '@/lib/expression';
import { memo, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import {
  AnnoyedIcon,
  ArrowDownIcon,
  ArrowUpIcon,
  CircleCheckIcon,
  CircleQuestionMarkIcon,
  FingerprintIcon,
  FlagIcon,
  LaughIcon,
  MergeIcon,
  PauseIcon,
  PlayIcon,
  ScissorsIcon,
  SlidersHorizontalIcon,
  TrashIcon,
  UserIcon,
  WindIcon,
  ZapIcon,
  EllipsisIcon,
} from 'lucide-react';
import { isChapterLine } from '@shared/utils/storyExport';
import { Button } from '@/components/ui/button';
import { WaveformPlayer } from '@/components/waveform-player';
import { cn } from '@/lib/utils';
import type { Draft } from './longform-session';
import { castColor } from './cast-color';
import { AutoSizeTextarea, ChipPopover, ChoiceList, IconAction } from './story-chips';
import { VoicePickList } from './voice-pick-list';
import { formatSpeed } from './story-timeline-model';
import { splitGaps } from './story-edit-tools';

type Line = Draft['lines'][number];
type Profile = { id: string; name: string };

const STORY_TONES = [
  { tag: '[laughter]', icon: LaughIcon, key: 'laugh' },
  { tag: '[sigh]', icon: WindIcon, key: 'sigh' },
  { tag: '[question-en]', icon: CircleQuestionMarkIcon, key: 'question' },
  { tag: '[surprise-wa]', icon: ZapIcon, key: 'surprise' },
  { tag: '[confirmation-en]', icon: CircleCheckIcon, key: 'confirm' },
  { tag: '[dissatisfaction-hnn]', icon: AnnoyedIcon, key: 'dissatisfaction' },
] as const;

/** A line keeps its own speed only when it is a positive number (see linesWithOwnSpeed). */
export const hasOwnSpeed = (line: Line) => typeof line.speed === 'number' && line.speed > 0;

function PopoverHeading({ children, aside }: { children: ReactNode; aside?: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2 px-1 pt-0.5 text-xs font-medium text-muted-foreground">
      <span>{children}</span>
      {aside}
    </div>
  );
}

/**
 * One script line, laid out like a screenplay: the speaker sits in a gutter
 * (named only when it changes, always tinted with the cast colour), the text
 * fills the rest. Voice and tone/speed chips appear under the text only when
 * the line overrides them; otherwise they live in the hover/focus toolbar with
 * the other line actions, so default lines stay clean. A `# Title` line is a chapter
 * marker, so it renders as a compact heading without the voice controls.
 */
export function StoryBlock({
  line,
  index,
  count,
  draft,
  profiles,
  disabled,
  canMerge,
  canPreview,
  showSpeaker = true,
  start,
  active = false,
  changed = false,
  failed = false,
  previewing,
  previewUrl,
  inputRef,
  onUpdate,
  onPreview,
  onStopPreview,
  onInsert,
  onInlineVoice,
  onMove,
  onRemove,
  onMerge,
  onSplit,
  onToggleMark,
}: {
  line: Line;
  index: number;
  count: number;
  draft: Draft;
  profiles: Profile[];
  disabled: boolean;
  canMerge: boolean;
  canPreview: boolean;
  /** False when the previous line has the same speaker, so the name is shown only on a change. */
  showSpeaker?: boolean;
  /** Estimated start time, shown in the gutter like a timeline position. */
  start?: string;
  /** The line the render player is speaking now. */
  active?: boolean;
  /** The line sounds different from the last render (edited, re-cast or added since). */
  changed?: boolean;
  /** In a chapter the last render failed: the line has no audio yet. */
  failed?: boolean;
  previewing: boolean;
  previewUrl: string | null;
  inputRef: (node: HTMLTextAreaElement | null) => void;
  onUpdate: (patch: Partial<Line>) => void;
  onPreview: () => void;
  onStopPreview: () => void;
  onInsert: (token: string) => void;
  onInlineVoice: (profileId: string) => void;
  onMove: (direction: -1 | 1) => void;
  onRemove: () => void;
  onMerge: () => void;
  /** Split the line in two at its caret. */
  onSplit?: () => void;
  /** Flag the line for review, or clear its flag. */
  onToggleMark?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const heading = isChapterLine(line.text);
  const canSplit = splitGaps(line.text).length > 0;
  const character = draft.cast.find((c) => c.id === line.character);
  const color = castColor(draft.cast, character?.id);
  // Same lookup order as storyVoicesReady: a removed profile reads as
  // unavailable instead of falling through to a voice that will not be used.
  const voiceId = line.profileId || character?.profileId;
  const voice = voiceId ? profiles.find((p) => p.id === voiceId) : undefined;
  const voiceName = voiceId
    ? (voice?.name ?? t('modelSettings.unavailable'))
    : t('stories.defaultVoice');
  const speakerName = character?.name || t('stories.speakerNone');
  const ownSpeed = hasOwnSpeed(line);
  // Where the tone chip sat when its popup opened. Setting a first speed
  // moves the chip under the text; doing that while the popup is open would
  // remount it mid-drag and close it, so the chip stays put until it closes.
  const [tonePinned, setTonePinned] = useState<boolean | null>(null);
  // Touch screens have no hover: the ⋯ button opens the actions instead.
  const [actionsOpen, setActionsOpen] = useState(false);
  const toneUnderText = tonePinned ?? ownSpeed;
  const speed = line.speed ?? draft.globalSpeed;
  const speedText = formatSpeed(speed, i18n.language);
  const speakerChip = (
    <ChipPopover
      label={t('stories.speakerChip', { name: speakerName })}
      icon={UserIcon}
      tone="muted"
      disabled={disabled}
      className={cn(
        'h-7 max-w-full px-1 text-[11px] font-semibold uppercase tracking-wide',
        !showSpeaker &&
          'opacity-0 group-focus-within/block:opacity-100 group-hover/block:opacity-100 data-popup-open:opacity-100 [@media(hover:none)]:opacity-100',
      )}
      style={color ? { color } : undefined}
      content={(close) => (
        <>
          <PopoverHeading>{t('stories.speaker')}</PopoverHeading>
          <ChoiceList
            label={t('stories.speaker')}
            options={[{ id: '', name: t('stories.speakerNone') }, ...draft.cast]}
            value={character ? character.id : ''}
            disabled={disabled}
            onSelect={(id) => {
              onUpdate({ character: id || undefined });
              close();
            }}
          />
        </>
      )}
    >
      {speakerName}
    </ChipPopover>
  );
  const voiceChip = (
    <ChipPopover
      label={t('stories.voiceChip', { name: voiceName })}
      icon={FingerprintIcon}
      tone={line.profileId ? 'default' : 'muted'}
      disabled={disabled}
      contentClassName="w-72"
      content={(close) => (
        <>
          <PopoverHeading>{t('stories.lineVoice')}</PopoverHeading>
          <VoicePickList
            label={t('stories.lineVoice')}
            defaultLabel={t('stories.defaultVoice')}
            profiles={profiles}
            value={line.profileId}
            disabled={disabled}
            autoFocus
            onSelect={(profileId) => {
              onUpdate({ profileId });
              close();
            }}
          />
          {profiles.length > 0 && (
            <div className="space-y-1.5 border-t border-border/50 pt-2">
              <PopoverHeading>{t('stories.inlineVoice')}</PopoverHeading>
              <p className="px-1 text-xs text-muted-foreground">{t('stories.inlineVoiceHint')}</p>
              <div className="flex flex-wrap gap-1 px-1">
                {profiles.map((profile) => (
                  <Button
                    key={profile.id}
                    size="xs"
                    variant="outline"
                    disabled={disabled}
                    onClick={() => {
                      onInlineVoice(profile.id);
                      close();
                    }}
                  >
                    {profile.name}
                  </Button>
                ))}
                <Button
                  size="xs"
                  variant="ghost"
                  disabled={disabled}
                  onClick={() => {
                    onInlineVoice('default');
                    close();
                  }}
                >
                  {t('stories.resetInlineVoice')}
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    >
      {line.profileId ? voiceName : undefined}
    </ChipPopover>
  );
  const toneChip = (
    <ChipPopover
      label={t('stories.toneChip', { speed: speedText })}
      onOpenChange={(open) => setTonePinned(open ? toneUnderText : null)}
      icon={SlidersHorizontalIcon}
      tone={ownSpeed ? 'accent' : 'muted'}
      disabled={disabled}
      contentClassName="w-72"
      content={(close) => (
        <>
          <PopoverHeading>{t('stories.tune')}</PopoverHeading>
          <StoryDirections
            disabled={disabled}
            insert={(tag) => {
              onInsert(tag);
              close();
            }}
          />
          <div className="space-y-1 border-t border-border/50 px-1 pt-2">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span className="font-medium">{t('stories.speed')}</span>
              <span className="tabular-nums text-foreground/90">{speedText}</span>
            </div>
            <input
              className="w-full accent-primary"
              aria-label={t('stories.speed')}
              type="range"
              min="0.5"
              max="2"
              step="0.05"
              value={speed}
              disabled={disabled}
              onChange={(e) => onUpdate({ speed: Number(e.target.value) })}
            />
            <Button
              size="xs"
              variant="ghost"
              disabled={disabled || !ownSpeed}
              onClick={() => onUpdate({ speed: null })}
            >
              {t('stories.reset')}
            </Button>
          </div>
        </>
      )}
    >
      {ownSpeed ? speedText : undefined}
    </ChipPopover>
  );
  return (
    <div
      data-slot="story-block"
      data-kind={heading ? 'heading' : 'line'}
      data-line-id={line.id}
      data-active={active || undefined}
      className={cn(
        'group/block relative rounded-lg border border-transparent transition-colors [contain-intrinsic-size:auto_2.5rem] [content-visibility:auto] focus-within:border-border/60 focus-within:bg-muted/15 hover:border-border/60 hover:bg-muted/15',
        heading
          ? 'ps-3 pe-9 py-1.5'
          : 'grid grid-cols-1 gap-x-3 ps-1 pe-9 py-1 @min-[25rem]/script:grid-cols-[10rem_minmax(0,1fr)]',
        heading && index > 0 && 'mt-4',
        !heading && showSpeaker && index > 0 && 'mt-1.5',
        active && 'border-primary/40 bg-primary/8',
      )}
    >
      {!heading && (
        <span
          aria-hidden="true"
          data-slot="speaker-bar"
          className="absolute inset-y-1.5 start-0 w-0.5 rounded-full bg-border"
          style={color ? { backgroundColor: color } : undefined}
        />
      )}
      {!heading && (
        <div className="flex min-w-0 items-start gap-2 pt-px">
          {failed && !changed && (
            <span
              role="img"
              data-slot="line-failed"
              aria-label={t('stories.lineFailed')}
              title={t('stories.lineFailed')}
              className="absolute start-2 top-[0.7rem] size-1.5 rounded-full bg-destructive"
            />
          )}
          {changed && (
            <span
              role="img"
              data-slot="line-changed"
              aria-label={t('stories.lineChanged')}
              title={t('stories.lineChanged')}
              className="absolute start-2 top-[0.7rem] size-1.5 rounded-full bg-amber-500"
            />
          )}
          <span
            data-slot="line-start"
            title={t('stories.lineStart')}
            className="relative w-10 shrink-0 pt-2 text-end font-mono text-[10px] leading-none tabular-nums text-muted-foreground/60"
          >
            {line.marked && (
              <FlagIcon
                role="img"
                data-slot="line-mark"
                aria-label={t('stories.marked')}
                className="absolute -start-1 top-1.5 size-3 fill-primary text-primary"
              />
            )}
            {start}
          </span>
          <span className="min-w-0">{speakerChip}</span>
        </div>
      )}
      <div className="min-w-0">
        <AutoSizeTextarea
          inputRef={inputRef}
          aria-label={t(heading ? 'stories.chapterHeading' : 'stories.linePlaceholder')}
          placeholder={heading ? undefined : t('stories.linePlaceholder')}
          className={cn(
            'pe-2',
            heading
              ? 'text-base font-semibold leading-7 tracking-tight'
              : 'py-0.5 text-sm leading-[1.55]',
          )}
          value={line.text}
          disabled={disabled}
          onChange={(e) => onUpdate({ text: e.target.value })}
        />
        {!heading && (line.profileId || toneUnderText) && (
          <div data-slot="line-overrides" className="mt-1 flex flex-wrap items-center gap-1">
            {line.profileId && voiceChip}
            {toneUnderText && toneChip}
          </div>
        )}
        {previewing && (
          <div className="mt-1.5 flex items-center gap-2 text-xs text-muted-foreground">
            <span role="status">{t('common.loading')}</span>
            <Button size="xs" variant="ghost" onClick={onStopPreview}>
              {t('common.stop')}
            </Button>
          </div>
        )}
        {previewUrl && (
          <div className="mt-2">
            <WaveformPlayer showWaveform={false} src={previewUrl} source="story-line-preview" />
          </div>
        )}
      </div>
      {/* The row keeps an empty strip at its end for the ⋯ button, so the
          actions never sit over words being clicked or selected: they expand
          leftwards only while the pointer or keyboard focus is on ⋯ or on the
          actions themselves (or a popup of theirs is open). Inside the row,
          which skips layout while off-screen and so clips anything outside it. */}
      <div
        data-slot="line-actions"
        className="group/actions pointer-events-none absolute top-0.5 end-1 z-10 flex flex-row-reverse items-center"
        onMouseLeave={() => setActionsOpen(false)}
      >
        {/* Only ⋯ and an open toolbar take the pointer: the hidden toolbar's
            box must not reveal it, or catch clicks meant for the words. No gap
            between them, so moving from ⋯ to the actions keeps them open. */}
        <IconAction
          label={t('stories.lineActions')}
          icon={EllipsisIcon}
          className="pointer-events-auto opacity-0 transition-opacity group-hover/block:opacity-60 group-hover/actions:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-60"
          onClick={() => setActionsOpen((open) => !open)}
        />
        <div
          role="toolbar"
          aria-label={t('stories.lineActions')}
          className={cn(
            'pointer-events-none flex items-center gap-0.5 rounded-lg border border-border/60 bg-background/95 p-0.5 opacity-0 shadow-sm transition-opacity group-hover/actions:pointer-events-auto group-hover/actions:opacity-100 focus-within:pointer-events-auto focus-within:opacity-100 has-data-popup-open:pointer-events-auto has-data-popup-open:opacity-100',
            actionsOpen && 'pointer-events-auto opacity-100',
          )}
        >
          {!heading && (
            <>
              {!line.profileId && voiceChip}
              {!toneUnderText && toneChip}
              <IconAction
                label={t('stories.preview')}
                icon={PlayIcon}
                disabled={disabled || !canPreview}
                onClick={onPreview}
              />
              <IconAction
                label={t('stories.insertPause')}
                icon={PauseIcon}
                disabled={disabled}
                onClick={() => onInsert('[pause 0.5s]')}
              />
              {onSplit && (
                <IconAction
                  label={t('stories.splitLine')}
                  hint={!canSplit ? t('stories.splitHint') : undefined}
                  icon={ScissorsIcon}
                  disabled={disabled || !canSplit}
                  onClick={onSplit}
                />
              )}
              {onToggleMark && (
                <IconAction
                  label={t(line.marked ? 'stories.unmarkLine' : 'stories.markLine')}
                  icon={FlagIcon}
                  variant={line.marked ? 'secondary' : 'ghost'}
                  disabled={disabled}
                  onClick={onToggleMark}
                />
              )}
              <IconAction
                label={t('stories.mergeNext')}
                hint={!canMerge ? t('stories.mergeNextHint') : undefined}
                icon={MergeIcon}
                disabled={disabled || !canMerge}
                onClick={onMerge}
              />
            </>
          )}
          <IconAction
            label={t('stories.moveUp')}
            icon={ArrowUpIcon}
            disabled={disabled || index === 0}
            onClick={() => onMove(-1)}
          />
          <IconAction
            label={t('stories.moveDown')}
            icon={ArrowDownIcon}
            disabled={disabled || index === count - 1}
            onClick={() => onMove(1)}
          />
          <IconAction
            label={t('stories.removeLine')}
            icon={TrashIcon}
            disabled={disabled}
            onClick={onRemove}
          />
        </div>
      </div>
    </div>
  );
}

type StoryBlockProps = Parameters<typeof StoryBlock>[0];

/**
 * Whether a row would render the same: its data props match, and of the draft
 * only the cast and book speed (all a row reads) are unchanged. Handlers are
 * ignored; StoryEditor's read the current draft, so an older one is safe.
 */
export function sameStoryBlock(a: StoryBlockProps, b: StoryBlockProps) {
  for (const key of Object.keys(b) as (keyof StoryBlockProps)[]) {
    if (key === 'draft' || typeof b[key] === 'function') continue;
    if (a[key] !== b[key]) return false;
  }
  return a.draft.cast === b.draft.cast && a.draft.globalSpeed === b.draft.globalSpeed;
}

/** A StoryBlock that re-renders only when what it shows changes. */
export const MemoStoryBlock = memo(StoryBlock, sameStoryBlock);

function StoryDirections({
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
