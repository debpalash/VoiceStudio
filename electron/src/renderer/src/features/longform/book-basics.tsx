import { useId, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { BookOpenTextIcon, FileAudioIcon, FingerprintIcon, LanguagesIcon } from 'lucide-react';
import { Input } from '@/components/ui/input';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { EngineLanguagePicker } from '@/features/clone/engine-language-picker';
import type { Draft, Mode } from './longform-session';
import { outputLanguageOptions } from './output-languages';
import { SettingRow, VoicePickerButton } from './setting-row';
import { StorySpeed } from './story-speed';

const FORMATS = ['m4b', 'mp3'] as const;

/**
 * The sidebar's first panel: what the book is called, who reads it, how fast
 * (Stories), in which language and file format, one setting per line.
 */
export function BookBasics({
  mode,
  draft,
  profiles,
  disabled,
  onChange,
}: {
  mode: Mode;
  draft: Draft;
  profiles: readonly { id: string; name: string }[];
  disabled: boolean;
  onChange: (patch: Partial<Draft>) => void;
}) {
  const { t } = useTranslation();
  const titleId = useId();
  const languageOptions = useMemo(() => outputLanguageOptions(draft.language), [draft.language]);
  return (
    <div className="space-y-2 studio-panel p-3">
      <SettingRow icon={BookOpenTextIcon} label={t('audiobook.meta_title')} labelId={titleId}>
        <Input
          aria-labelledby={titleId}
          className="h-8"
          value={draft.title}
          disabled={disabled}
          placeholder={t(mode === 'stories' ? 'stories.untitled' : 'audiobook.untitled')}
          onChange={(e) => onChange({ title: e.target.value })}
        />
      </SettingRow>
      <SettingRow icon={FingerprintIcon} label={t('stories.voiceLabel')}>
        <VoicePickerButton
          label={t('stories.voiceLabel')}
          profiles={profiles}
          value={draft.voice}
          disabled={disabled}
          required
          onSelect={(voice) => onChange({ voice })}
        />
      </SettingRow>
      {mode === 'stories' ? (
        <StorySpeed draft={draft} disabled={disabled} onChange={onChange} />
      ) : null}
      <SettingRow icon={LanguagesIcon} label={t('clone.language')}>
        <EngineLanguagePicker
          operation={mode === 'stories' ? 'longform' : 'audiobook'}
          value={draft.language}
          options={languageOptions}
          disabled={disabled}
          onValueChange={(language) => onChange({ language })}
        />
      </SettingRow>
      <SettingRow icon={FileAudioIcon} label={t('audiobook.format')}>
        <ToggleGroup
          aria-label={t('audiobook.format')}
          value={[draft.format]}
          disabled={disabled}
          onValueChange={(values) => {
            const format = FORMATS.find((candidate) => candidate === values[0]);
            if (format) onChange({ format });
          }}
          spacing={0}
          className="grid w-44 grid-cols-2 gap-0.5 rounded-lg bg-muted/40 p-0.5 ring-1 ring-inset ring-border/50"
        >
          {FORMATS.map((format) => (
            <ToggleGroupItem
              key={format}
              value={format}
              size="sm"
              className="h-7 w-full rounded-md text-muted-foreground hover:bg-background/60 aria-pressed:bg-background aria-pressed:text-foreground aria-pressed:shadow-sm"
            >
              {t('audiobook.format_' + format)}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      </SettingRow>
    </div>
  );
}
