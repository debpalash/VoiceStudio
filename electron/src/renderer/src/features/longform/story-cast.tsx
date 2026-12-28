import { MissingVoiceLabel } from './missing-voice-label';
import { useContext, useLayoutEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { FingerprintIcon, PlusIcon, TrashIcon, UsersIcon } from 'lucide-react';
import { ChipPopover } from './story-chips';
import { VoicePickList } from './voice-pick-list';
import { SettingsSection } from './settings-section';
import { castColor } from './cast-color';
import { useTraits } from './character-detect-ui';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { Draft } from './longform-session';

interface Props {
  draft: Draft;
  profiles: { id: string; name: string }[];
  disabled: boolean;
  onChange: (patch: Partial<Draft>) => void;
}

export function StoryCast({ draft, profiles, disabled, onChange }: Props) {
  const { t } = useTranslation();
  const missingVoice = useContext(MissingVoiceLabel);
  const traits = useTraits();
  // Voice picks can land a moment after they are made (a gallery voice is saved
  // first), so they apply to the cast as it is then, not as it was.
  const latest = useRef(draft);
  useLayoutEffect(() => {
    latest.current = draft;
  });
  return (
    <SettingsSection
      title={t('stories.cast')}
      icon={UsersIcon}
      meta={draft.cast.length || undefined}
    >
      {!draft.cast.length && (
        <p className="text-xs text-muted-foreground">{t('stories.castEmpty')}</p>
      )}
      {draft.cast.map((character) => {
        const voiceName = character.profileId
          ? (profiles.find((p) => p.id === character.profileId)?.name ??
            missingVoice ??
            t('modelSettings.unavailable'))
          : t('stories.defaultVoice');
        const about = traits(character);
        return (
          <div key={character.id} data-slot="cast-member" className="space-y-0.5">
            <div className="flex items-center gap-1">
              <span
                aria-hidden="true"
                className="size-2.5 shrink-0 rounded-full bg-muted-foreground/40"
                style={{ backgroundColor: castColor(draft.cast, character.id) }}
              />
              <Input
                aria-label={t('stories.characterName')}
                className="h-8 min-w-0 flex-1"
                value={character.name}
                disabled={disabled}
                onChange={(e) =>
                  onChange({
                    cast: draft.cast.map((c) =>
                      c.id === character.id ? { ...c, name: e.target.value } : c,
                    ),
                  })
                }
              />
              <ChipPopover
                label={t('stories.voiceChip', { name: voiceName })}
                icon={FingerprintIcon}
                tone={character.profileId ? 'default' : 'muted'}
                disabled={disabled}
                className="h-8 max-w-32 px-2"
                contentClassName="w-72"
                content={(close) => (
                  <VoicePickList
                    label={t('stories.voiceChip', { name: character.name })}
                    defaultLabel={t('stories.defaultVoice')}
                    profiles={profiles}
                    value={character.profileId}
                    disabled={disabled}
                    autoFocus
                    onSelect={(profileId) => {
                      onChange({
                        cast: latest.current.cast.map((c) =>
                          c.id === character.id ? { ...c, profileId } : c,
                        ),
                      });
                      close();
                    }}
                  />
                )}
              >
                {voiceName}
              </ChipPopover>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={t('stories.removeCharacter')}
                title={t('stories.removeCharacter')}
                disabled={disabled}
                onClick={() =>
                  onChange({
                    cast: draft.cast.filter((c) => c.id !== character.id),
                    lines: draft.lines.map((line) =>
                      line.character === character.id ? { ...line, character: undefined } : line,
                    ),
                  })
                }
              >
                <TrashIcon />
              </Button>
            </div>
            {about && (
              <p
                dir="auto"
                className="truncate ps-4 text-[11px] text-muted-foreground"
                title={about}
              >
                {about}
              </p>
            )}
          </div>
        );
      })}
      <Button
        variant="ghost"
        size="sm"
        disabled={disabled}
        onClick={() =>
          onChange({
            cast: [
              ...draft.cast,
              {
                id: crypto.randomUUID(),
                name: t('stories.character'),
                profileId: null,
              },
            ],
          })
        }
      >
        <PlusIcon />
        {t('stories.addCharacter')}
      </Button>
    </SettingsSection>
  );
}
