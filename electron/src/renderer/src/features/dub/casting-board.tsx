import { useState } from 'react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { AudioLinesIcon, UserRoundIcon } from 'lucide-react';
import { toast } from 'sonner';
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectSeparator,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { ProfileAvatar } from '@/components/profile-avatar';
import type { Profile } from '@/lib/api/types';
import { cn } from '@/lib/utils';
import { presetIcon, presetLabel } from '@/lib/voice-presets';
import { formatTimestamp } from '@shared/utils/timeFormat';
import { PRESETS } from '@shared/utils/constants';
import { autoProfileId, castParts, castSpeakers } from '@shared/utils/segments';
import { DubInfoTip } from './dub-info-tip';
import { DubInspectorSection } from './dub-inspector';
import type { DubSegment } from './dub-session';
import { DubSpeakerName } from './dub-speaker-name';
import { dubSpeakerNames, speakerLabel } from './dub-speaker-names';

const DEFAULT_VOICE = '__default__';

interface VoiceChoice {
  value: string;
  label: string;
  kind: 'default' | 'profile' | 'preset' | 'auto';
  profile?: Profile;
  preset?: string;
}

/** One colour per speaker, in order, so a speaker reads the same across the board. */
const SPEAKER_TONES = [
  'bg-sky-500/15 text-sky-600 dark:text-sky-300',
  'bg-violet-500/15 text-violet-600 dark:text-violet-300',
  'bg-amber-500/15 text-amber-700 dark:text-amber-300',
  'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
  'bg-rose-500/15 text-rose-600 dark:text-rose-300',
  'bg-cyan-500/15 text-cyan-700 dark:text-cyan-300',
];
const SHARE_TONES = [
  'bg-sky-500',
  'bg-violet-500',
  'bg-amber-500',
  'bg-emerald-500',
  'bg-rose-500',
  'bg-cyan-500',
];

/** A voice's mark: the profile's picture, the preset's icon, or the source speaker. */
function VoiceIcon({ choice, size = 'sm' }: { choice: VoiceChoice; size?: 'sm' | 'md' }) {
  const box = size === 'md' ? 'size-7 rounded-lg' : 'size-5 rounded-md';
  const glyph = size === 'md' ? 'size-4' : 'size-3.5';
  if (choice.profile)
    return (
      <ProfileAvatar
        name={choice.profile.name}
        imageUrl={choice.profile.image_url}
        className={cn(box, 'shrink-0 text-[10px]')}
      />
    );
  const Icon =
    choice.kind === 'preset'
      ? presetIcon(choice.preset ?? '')
      : choice.kind === 'auto'
        ? AudioLinesIcon
        : UserRoundIcon;
  return (
    <span
      aria-hidden="true"
      className={cn(
        box,
        'grid shrink-0 place-items-center',
        choice.kind === 'preset'
          ? 'bg-primary/12 text-primary'
          : choice.kind === 'auto'
            ? 'bg-success/12 text-success'
            : 'bg-muted text-muted-foreground',
      )}
    >
      <Icon className={glyph} />
    </span>
  );
}

/**
 * Who speaks in which voice. Each speaker is a card: a coloured initial, the
 * editable name, how many lines and how much speech they have, their share of
 * the talking, and the voice they are cast in. Below, every voice is a tile
 * that can be dropped onto a speaker.
 */
export function CastingBoard({
  segments,
  profiles,
  disabled,
  onAssign,
  jobId,
  onMerge,
}: {
  /** The project the speakers belong to; names are remembered per project. */
  jobId?: string | null;
  onMerge?: (from: string, into: string) => void;
  segments: DubSegment[];
  profiles: Profile[];
  disabled: boolean;
  onAssign: (speaker: string, profileId: string) => void;
}) {
  const { t } = useTranslation();
  const names = useStore(dubSpeakerNames);
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  const speakers = castSpeakers(segments) as string[];
  if (!speakers.length) return null;

  const currentVoice = (speaker: string) =>
    segments.find((segment) => segment.speaker_id === speaker)?.profile_id ||
    segments
      .flatMap(
        (segment) => castParts(segment) as Array<{ speaker_id?: string; profile_id?: string }>,
      )
      .find((part) => part.speaker_id === speaker)?.profile_id ||
    '';

  // Lines and seconds of speech per speaker, for the cards' stats and share bars.
  const stats = new Map(speakers.map((speaker) => [speaker, { lines: 0, seconds: 0 }]));
  // A merged line credits every speaker in its parts, its time split by how
  // much of the text each part holds (parts carry no timestamps of their own).
  for (const segment of segments) {
    if (!segment.text.trim()) continue;
    const parts = segment.merge_parts?.length
      ? segment.merge_parts
      : [{ speaker_id: segment.speaker_id, textStart: 0, textEnd: 1 }];
    const size = (part: { textStart: number; textEnd: number }) =>
      Math.max(0, part.textEnd - part.textStart);
    const whole = parts.reduce((sum, part) => sum + size(part), 0) || 1;
    const length = Math.max(0, segment.end - segment.start);
    const credited = new Set<string>();
    for (const part of parts) {
      const entry = part.speaker_id ? stats.get(part.speaker_id) : undefined;
      if (!entry || !part.speaker_id) continue;
      if (!credited.has(part.speaker_id)) entry.lines += 1;
      credited.add(part.speaker_id);
      entry.seconds += (length * size(part)) / whole;
    }
  }
  const totalSeconds = [...stats.values()].reduce((sum, entry) => sum + entry.seconds, 0);

  const baseChoices: VoiceChoice[] = [
    { value: DEFAULT_VOICE, label: t('dub.default'), kind: 'default' },
    ...profiles.map((profile) => ({
      value: profile.id,
      label: profile.name,
      kind: 'profile' as const,
      profile,
    })),
    ...PRESETS.map((preset) => ({
      value: `preset:${preset.id}`,
      label: presetLabel(t, preset.id, preset.name),
      kind: 'preset' as const,
      preset: preset.id,
    })),
  ];

  // The voice extracted from this speaker in the source is always a choice,
  // not only while it is still selected: otherwise one override could never
  // be undone (#3582). The backend resolves `auto:` for every source speaker.
  const autoChoice = (speaker: string): VoiceChoice => ({
    value: autoProfileId(speaker),
    label: `${t('dub.auto')} · ${speaker}`,
    kind: 'auto',
  });
  const choicesFor = (speaker: string) => [autoChoice(speaker), ...baseChoices];

  const assign = (speaker: string, raw: string) => {
    const value = raw === DEFAULT_VOICE ? '' : raw;
    const choice = choicesFor(speaker).find((item) => item.value === raw || item.value === value);
    if (!choice) return;
    onAssign(speaker, value);
    toast.success(t('dub.casting_assigned', { voice: choice.label, speaker }));
  };

  return (
    <div data-slot="dub-cast" className="space-y-3">
      <div role="list" aria-label={t('dub.cast')} className="space-y-1">
        {speakers.map((speaker, order) => {
          const choices = choicesFor(speaker);
          const value = currentVoice(speaker) || DEFAULT_VOICE;
          const selected =
            choices.find((choice) => choice.value === value) ||
            choices.find((choice) => choice.value === DEFAULT_VOICE) ||
            choices[0];
          const label = speakerLabel(names, jobId, speaker);
          const { lines, seconds } = stats.get(speaker) ?? { lines: 0, seconds: 0 };
          const share = totalSeconds ? seconds / totalSeconds : 0;
          const tone = order % SPEAKER_TONES.length;
          const summary = t('dub.cast_speaker_stats', {
            lines,
            time: formatTimestamp(seconds, { decimals: 0 }),
          });
          return (
            <div
              key={speaker}
              role="listitem"
              data-speaker={speaker}
              className={cn(
                // No card around a speaker: the avatar starts each one, and the only
                // outlined thing in the row is the voice it can be changed to.
                '-mx-2 space-y-2 rounded-lg border border-transparent p-2 transition-[background-color,border-color,box-shadow] duration-150',
                dropTarget === speaker && 'border-primary/60 bg-primary/8 ring-2 ring-primary/25',
              )}
              onDragOver={(event) => {
                if (disabled) return;
                event.preventDefault();
                event.dataTransfer.dropEffect = 'copy';
              }}
              onDragEnter={() => !disabled && setDropTarget(speaker)}
              onDragLeave={(event) => {
                if (!event.currentTarget.contains(event.relatedTarget as Node | null))
                  setDropTarget((currentTarget) =>
                    currentTarget === speaker ? null : currentTarget,
                  );
              }}
              onDrop={(event) => {
                event.preventDefault();
                setDropTarget(null);
                if (!disabled) assign(speaker, event.dataTransfer.getData('text/plain'));
              }}
            >
              <div className="flex min-w-0 items-center gap-2.5">
                <span
                  aria-hidden="true"
                  className={cn(
                    'grid size-8 shrink-0 place-items-center rounded-full text-sm font-semibold',
                    SPEAKER_TONES[tone],
                  )}
                >
                  {/* A detected speaker (SPEAKER_00) shows its number; a named one its initial. */}
                  {/^speaker[\s_-]*\d+$/i.test(label.trim())
                    ? order + 1
                    : (label.trim()[0] || '?').toLocaleUpperCase()}
                </span>
                <div className="grid min-w-0 flex-1">
                  <DubSpeakerName
                    jobId={jobId}
                    speaker={speaker}
                    others={speakers.filter((other) => other !== speaker)}
                    disabled={disabled}
                    onMerge={onMerge}
                    plain
                  />
                  <p className="truncate text-[11px] text-muted-foreground tabular-nums">
                    {summary}
                  </p>
                </div>
              </div>
              {/* A share of the talking only means something beside another speaker's. */}
              {speakers.length > 1 && (
                <span
                  role="meter"
                  aria-label={summary}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={Math.round(share * 100)}
                  className="block h-1 overflow-hidden rounded-full bg-muted"
                >
                  <span
                    className={cn('block h-full rounded-full', SHARE_TONES[tone])}
                    style={{ width: `${Math.max(share * 100, lines ? 4 : 0)}%` }}
                  />
                </span>
              )}
              <Select
                items={choices}
                value={value}
                disabled={disabled}
                onValueChange={(next) => typeof next === 'string' && assign(speaker, next)}
              >
                <SelectTrigger
                  className="h-9 w-full min-w-0 gap-2 rounded-lg border-border/60 bg-muted/30 ps-1.5 hover:bg-muted/50"
                  aria-label={t('dub.casting_assign_to', { speaker })}
                >
                  <SelectValue>
                    <VoiceIcon choice={selected} />
                    <span className="truncate font-medium">{selected.label}</span>
                  </SelectValue>
                </SelectTrigger>
                <SelectContent align="start">
                  <SelectItem value={autoProfileId(speaker)}>
                    <VoiceIcon choice={autoChoice(speaker)} />
                    {autoChoice(speaker).label}
                  </SelectItem>
                  <SelectItem value={DEFAULT_VOICE}>
                    <VoiceIcon choice={baseChoices[0]} />
                    {t('dub.default')}
                  </SelectItem>
                  {profiles.length > 0 && (
                    <SelectGroup>
                      <SelectLabel>{t('dub.clone_profiles')}</SelectLabel>
                      {baseChoices
                        .filter((choice) => choice.kind === 'profile')
                        .map((choice) => (
                          <SelectItem key={choice.value} value={choice.value}>
                            <VoiceIcon choice={choice} />
                            {choice.label}
                          </SelectItem>
                        ))}
                    </SelectGroup>
                  )}
                  <SelectSeparator />
                  <SelectGroup>
                    <SelectLabel>{t('dub.design_presets')}</SelectLabel>
                    {baseChoices
                      .filter((choice) => choice.kind === 'preset')
                      .map((choice) => (
                        <SelectItem key={choice.value} value={choice.value}>
                          <VoiceIcon choice={choice} />
                          {choice.label}
                        </SelectItem>
                      ))}
                  </SelectGroup>
                </SelectContent>
              </Select>
            </div>
          );
        })}
      </div>
      {/* How to cast stays one hover, focus or tap away, not a paragraph. */}
      <DubInspectorSection
        title={t('dub.casting_voices')}
        end={<DubInfoTip text={t('dub.casting_drag_hint')} />}
      >
        <div
          role="list"
          aria-label={t('dub.casting_voices')}
          className="grid grid-cols-[repeat(auto-fill,minmax(7.5rem,1fr))] gap-1"
        >
          {baseChoices.map((choice) => (
            <span
              key={choice.value}
              role="listitem"
              draggable={!disabled}
              onDragStart={(event) => {
                event.dataTransfer.setData('text/plain', choice.value);
                event.dataTransfer.effectAllowed = 'copy';
              }}
              className={cn(
                // Quiet chips: eight outlined boxes read as eight buttons to press.
                'flex h-8 min-w-0 items-center gap-2 rounded-md bg-muted/30 ps-1.5 pe-2 text-xs font-medium transition-colors',
                disabled ? 'opacity-60' : 'cursor-grab hover:bg-accent active:cursor-grabbing',
              )}
              title={choice.label}
            >
              <VoiceIcon choice={choice} />
              <span className="truncate">{choice.label}</span>
            </span>
          ))}
        </div>
      </DubInspectorSection>
    </div>
  );
}
