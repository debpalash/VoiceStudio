// @ts-expect-error shared JSX component has no declaration file
import VoiceSelector from '@shared/components/VoiceSelector';
import { XIcon } from 'lucide-react';
import { memo, useEffect, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Slider } from '@/components/ui/slider';
import { useProfiles } from '@/hooks/use-profiles';
import {
  cloneSettingsStore,
  patchCloneSettings,
  setCloneSetting,
  useCloneSetting,
} from '@/lib/store/clone-settings';

export const VoiceBlend = memo(function VoiceBlend({ disabled }: { disabled: boolean }) {
  const { t } = useTranslation();
  const selectedProfileId = useCloneSetting('selectedProfileId');
  const blendProfileId = useCloneSetting('blendProfileId');
  const blendWeight = useCloneSetting('blendWeight');
  const profiles = useProfiles();
  const { primary, candidates } = useMemo(
    () => ({
      primary: profiles.data?.find((p) => p.id === selectedProfileId),
      candidates: (profiles.data ?? []).filter(
        (p) =>
          p.id !== selectedProfileId && (p.ref_audio_path || (p.is_locked && p.locked_audio_path)),
      ),
    }),
    [profiles.data, selectedProfileId],
  );
  const secondary = candidates.find((p) => p.id === blendProfileId);
  const percent = Math.round(blendWeight * 100);
  useEffect(() => {
    // Only a successful, settled and enabled profile query proves absence.
    // An existing voice without a recording may become usable after editing.
    if (
      !disabled &&
      blendProfileId &&
      profiles.isSuccess &&
      profiles.isEnabled &&
      profiles.fetchStatus === 'idle' &&
      !profiles.isPlaceholderData &&
      profiles.data &&
      !profiles.data.some((profile) => profile.id === blendProfileId) &&
      cloneSettingsStore.state.blendProfileId === blendProfileId
    ) {
      setCloneSetting('blendProfileId', '');
    }
  }, [
    disabled,
    blendProfileId,
    profiles.isSuccess,
    profiles.isEnabled,
    profiles.fetchStatus,
    profiles.isPlaceholderData,
    profiles.data,
  ]);
  if (!blendProfileId && (!primary || !candidates.length)) return null;
  return (
    <div className="rounded-lg border border-border/70 p-3 space-y-2">
      <div className="flex items-center gap-2">
        <span className="shrink-0 text-sm font-medium">{t('clone.blend_voices')}</span>
        <div className="min-w-0 flex-1">
          <VoiceSelector
            value={blendProfileId}
            profiles={candidates}
            gallery={false}
            engineDefault={false}
            menuPortal
            disabled={disabled || !primary || !candidates.length}
            ariaLabel={t('clone.blend_voices')}
            placeholder={t('convert.pick_voice')}
            onChange={(id: string) => patchCloneSettings({ blendProfileId: id, blendWeight: 0.5 })}
          />
        </div>
        {blendProfileId && (
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={t('common.clear')}
            disabled={disabled}
            onClick={() => setCloneSetting('blendProfileId', '')}
          >
            <XIcon />
          </Button>
        )}
      </div>
      {primary && secondary && (
        <>
          <div className="flex justify-between gap-2 text-xs text-muted-foreground">
            <span className="truncate">
              {primary.name} · {100 - percent}%
            </span>
            <span className="truncate">
              {secondary.name} · {percent}%
            </span>
          </div>
          <Slider
            min={5}
            max={95}
            step={5}
            value={[percent]}
            thumbProps={{ 'aria-label': secondary.name }}
            disabled={disabled}
            onValueChange={(value) =>
              setCloneSetting('blendWeight', (Array.isArray(value) ? value[0] : value) / 100)
            }
          />
        </>
      )}
    </div>
  );
});
