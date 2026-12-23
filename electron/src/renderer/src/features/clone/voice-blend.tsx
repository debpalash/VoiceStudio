// @ts-expect-error shared JSX component has no declaration file
import VoiceSelector from '@shared/components/VoiceSelector';
import { XIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Slider } from '@/components/ui/slider';
import { useProfiles } from '@/hooks/use-profiles';
import { patchCloneSettings, setCloneSetting, useCloneSettings } from '@/lib/store/clone-settings';

export function VoiceBlend({ disabled }: { disabled: boolean }) {
  const { t } = useTranslation();
  const { selectedProfileId, blendProfileId, blendWeight } = useCloneSettings();
  const profiles = useProfiles();
  const primary = profiles.data?.find((p) => p.id === selectedProfileId);
  const candidates = (profiles.data ?? []).filter(
    (p) => p.id !== selectedProfileId && (p.ref_audio_path || (p.is_locked && p.locked_audio_path)),
  );
  const secondary = candidates.find((p) => p.id === blendProfileId);
  const percent = Math.round(blendWeight * 100);
  if (!primary || !candidates.length) return null;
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
            disabled={disabled}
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
      {secondary && (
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
}
