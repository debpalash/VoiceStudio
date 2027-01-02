import { MissingVoiceLabel } from './missing-voice-label';
import { ChevronDownIcon, type LucideIcon } from 'lucide-react';
import { useContext, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ProfileAvatar } from '@/components/profile-avatar';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { cn } from '@/lib/utils';
import { VoicePickList, type VoiceGroup } from './voice-pick-list';

/** The look every value control in a setting row shares: one height, one fill. */
export const SETTING_FIELD =
  'h-7 w-full min-w-0 rounded-md border-0 bg-muted/40! px-2 text-xs hover:bg-muted/70! focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 data-popup-open:bg-muted/70';

/**
 * One sidebar setting on a single line: icon and label on the left, its
 * control on the right (the Batch sidebar's layout). The label is a span (the
 * sidebar styles every `label` as a heading); `labelId` lets a field name
 * itself after it with `aria-labelledby`, otherwise give the control its own
 * accessible name.
 */
export function SettingRow({
  icon: Icon,
  label,
  labelId,
  wide,
  className,
  children,
}: {
  icon: LucideIcon;
  label: string;
  labelId?: string;
  /** A long label that takes the room a small control (a switch) leaves. */
  wide?: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div
      data-slot="setting-row"
      className={cn('flex min-h-7 items-center gap-2 text-xs', className)}
    >
      <span
        data-slot="setting-label"
        className={cn(
          'flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground',
          // Most labels fit the shared column; a longer translation widens
          // its own row rather than being clipped.
          wide ? 'min-w-0 flex-1' : 'min-w-[5.5rem] max-w-[45%] shrink-0 whitespace-nowrap',
        )}
      >
        <Icon className="size-3.5 shrink-0" aria-hidden="true" />
        <span id={labelId} title={label} className="min-w-0 truncate">
          {label}
        </span>
      </span>
      <div className={cn('flex min-w-0', wide ? 'shrink-0 justify-end' : 'flex-1 justify-start')}>
        {children}
      </div>
    </div>
  );
}

/**
 * The book voice as a compact button that opens the searchable voice list
 * (your voices and the Voice Gallery), for a one-line setting row.
 */
export function VoicePickerButton({
  label,
  profiles,
  value,
  disabled,
  defaultLabel,
  required = false,
  extra,
  onSelect,
}: {
  label: string;
  profiles: readonly { id: string; name: string }[];
  value: string | null;
  disabled?: boolean;
  /** What no choice means here (defaults to the engine's own voice). */
  defaultLabel?: string;
  /** A voice must be chosen: no "no choice" row, which generation would refuse. */
  required?: boolean;
  extra?: VoiceGroup;
  onSelect: (profileId: string | null) => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const missingVoice = useContext(MissingVoiceLabel);
  const fallback = required
    ? t('cloneFlow.choose_voice')
    : (defaultLabel ?? t('voiceSelector.engineDefault'));
  const current = profiles.find((profile) => profile.id === value);
  const name = value
    ? (current?.name ??
      extra?.options.find((option) => option.id === value)?.name ??
      missingVoice ??
      t('modelSettings.unavailable'))
    : fallback;
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        disabled={disabled}
        aria-label={`${label}: ${name}`}
        className={cn(SETTING_FIELD, 'inline-flex items-center gap-2 outline-none')}
      >
        {current && <ProfileAvatar name={current.name} className="size-4 shrink-0 text-[8px]" />}
        <span className={cn('min-w-0 truncate', !current && 'text-muted-foreground')}>{name}</span>
        <ChevronDownIcon
          className="ms-auto size-3.5 shrink-0 text-muted-foreground"
          aria-hidden="true"
        />
      </PopoverTrigger>
      <PopoverContent align="end" className="w-72 border border-foreground/15! p-2">
        <VoicePickList
          label={label}
          defaultLabel={required ? undefined : fallback}
          profiles={profiles}
          extra={extra}
          value={value}
          disabled={disabled}
          autoFocus
          onSelect={(profileId) => {
            onSelect(profileId);
            setOpen(false);
          }}
        />
      </PopoverContent>
    </Popover>
  );
}
