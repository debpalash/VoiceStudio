import { useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import { queryKeys } from '@/lib/query';
import { ChevronDownIcon, PencilIcon, WandSparklesIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ProfileAvatar } from '@/components/profile-avatar';
import { AudioPreviewButton } from '@/components/audio-preview-button';
import { profileAudioUrl } from '@/lib/api/client';
import type { Profile } from '@/lib/api/types';
import type { useGenerateClone } from '@/hooks/use-generate';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';

export function DesignVoicePicker({
  designProfiles,
  activeProfile,
  isGenerating,
  designBlocker,
  engineName,
  onSelect,
  onEdit,
}: {
  designProfiles: Profile[];
  activeProfile: Profile | null;
  isGenerating: boolean;
  designBlocker: ReturnType<typeof useGenerateClone>['designBlocker'];
  engineName: string;
  onSelect: (profile: Profile) => void;
  onEdit: (id: string) => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [pickerOpen, setPickerOpen] = useState(false);
  const selectedVoice = useRef<HTMLButtonElement>(null);
  return (
    <Popover open={pickerOpen} onOpenChange={setPickerOpen}>
      <PopoverTrigger
        render={<Button variant="ghost" className="h-10 min-w-0 justify-start gap-2 px-1.5" />}
        disabled={isGenerating || designProfiles.length === 0}
        aria-description={t('cloneFlow.change_voice')}
      >
        {activeProfile ? (
          <ProfileAvatar name={activeProfile.name} imageUrl={activeProfile.image_url} />
        ) : (
          <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary/12 text-primary ring-1 ring-foreground/15">
            <WandSparklesIcon className="size-4" />
          </span>
        )}
        <span className="sr-only">{t('clone.voice_kicker')}</span>
        <span className="max-w-60 truncate font-semibold">
          {activeProfile?.name ?? t('nav.design')}
        </span>
        {designProfiles.length > 0 && <ChevronDownIcon className="text-muted-foreground" />}
      </PopoverTrigger>
      <PopoverContent
        initialFocus={selectedVoice}
        aria-label={t('clone.saved_profiles')}
        className="studio-scrollbar max-h-[min(22rem,var(--available-height))] w-72 max-w-[90vw] overflow-y-auto bg-popover! p-2"
      >
        <div className="space-y-0.5">
          {designProfiles.map((profile) => (
            <div key={profile.id} className="flex items-center gap-1">
              <Button
                className="min-w-0 flex-1 justify-start truncate font-normal"
                ref={
                  activeProfile?.id === profile.id ||
                  (!activeProfile && profile === designProfiles[0])
                    ? selectedVoice
                    : undefined
                }
                variant={activeProfile?.id === profile.id ? 'secondary' : 'ghost'}
                size="sm"
                aria-pressed={activeProfile?.id === profile.id}
                disabled={isGenerating}
                onClick={() => {
                  setPickerOpen(false);
                  onSelect(profile);
                }}
              >
                {profile.name}
              </Button>
              <Button
                variant="ghost"
                size="icon-xs"
                aria-label={t('paneActions.edit') + ': ' + profile.name}
                onClick={() => {
                  setPickerOpen(false);
                  onEdit(profile.id);
                }}
              >
                <PencilIcon />
              </Button>
              <AudioPreviewButton
                src={profileAudioUrl(profile.id, profile.audio_url)}
                source={'design-profile-' + profile.id}
                activity={!profile.ref_audio_path ? 'synthesis' : undefined}
                disabled={!profile.ref_audio_path && Boolean(designBlocker)}
                disabledLabel={
                  designBlocker === 'design'
                    ? t('designWorkspace.engine_cannot_design', {
                        engine: engineName,
                      })
                    : t('engines.none_ready_title')
                }
                onReady={
                  !profile.ref_audio_path
                    ? () =>
                        void client.invalidateQueries({
                          queryKey: queryKeys.profiles,
                        })
                    : undefined
                }
              />
            </div>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  );
}
