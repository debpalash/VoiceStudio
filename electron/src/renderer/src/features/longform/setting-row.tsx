import { ChevronDownIcon, type LucideIcon } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ProfileAvatar } from '@/components/profile-avatar';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { cn } from '@/lib/utils';
import { VoicePickList, type VoiceGroup } from './voice-pick-list';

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
      className={cn('flex min-h-8 items-center gap-3 text-xs', className)}
    >
      <span
        className={cn(
          'flex items-center gap-2 font-medium text-muted-foreground',
          wide ? 'min-w-0 flex-1' : 'min-w-24 shrink-0 whitespace-nowrap',
        )}
      >
        <Icon className="size-4 shrink-0" aria-hidden="true" />
        <span id={labelId} className={cn(wide && 'min-w-0')}>
          {label}
        </span>
      </span>
      <div className={cn('flex min-w-0 justify-end', wide ? 'shrink-0' : 'flex-1')}>{children}</div>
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
  const fallback = required
    ? t('cloneFlow.choose_voice')
    : (defaultLabel ?? t('voiceSelector.engineDefault'));
  const current = profiles.find((profile) => profile.id === value);
  const name = value
    ? (current?.name ??
      extra?.options.find((option) => option.id === value)?.name ??
      t('modelSettings.unavailable'))
    : fallback;
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        disabled={disabled}
        aria-label={`${label}: ${name}`}
        className="inline-flex h-8 min-w-0 max-w-full items-center gap-2 rounded-lg px-2 text-sm outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 data-popup-open:bg-muted"
      >
        {current && <ProfileAvatar name={current.name} className="size-5 shrink-0" />}
        <span className={cn('truncate', !current && 'text-muted-foreground')}>{name}</span>
        <ChevronDownIcon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
      </PopoverTrigger>
      <PopoverContent align="end" className="w-72 p-2">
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
