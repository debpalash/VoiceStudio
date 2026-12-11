import { useRef, type ReactNode } from 'react';
import { FileTextIcon } from 'lucide-react';
import { languageOptions } from '@/lib/language-options';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { LanguagePicker } from '@/features/clone/language-picker';
import { TRANSLATION_TARGET_LABELS } from '@/lib/translation-targets';
import { cn } from '@/lib/utils';
import { LANG_CODES } from '@shared/utils/languages';
import { DubFieldRow } from './dub-section';
import { setDubProduction, setDubTarget, type DubSession } from './dub-session';
import { setDubInputSelection, type DubInputSelection } from './dub-input-selection';

interface Props {
  session: DubSession;
  selected: DubInputSelection;
  locked: boolean;
  sourceName: string;
  speakersRow: ReactNode;
  subtitleControl: ReactNode;
  /** Opens the file picker that replaces the original SRT. */
  onChooseCaptions?: () => void;
}

/** One labelled place per subtitle file, so it is clear which file goes where (#4718). */
function SrtFileBox({
  title,
  hint,
  name,
  action,
  clear,
}: {
  title: string;
  hint?: string;
  name?: string;
  action: ReactNode;
  clear?: ReactNode;
}) {
  return (
    <section
      aria-label={title}
      data-slot="dub-srt-file"
      className="space-y-1.5 rounded-lg border border-border/60 bg-background/30 p-3 text-xs"
    >
      <h4 className="font-medium">{title}</h4>
      {hint && <p className="text-muted-foreground">{hint}</p>}
      {name && (
        <div className="flex items-center gap-2">
          <FileTextIcon
            aria-hidden="true"
            className="size-3.5 shrink-0 text-emerald-600 dark:text-emerald-400"
          />
          <span className="min-w-0 flex-1 break-all">{name}</span>
          {clear}
        </div>
      )}
      {action}
    </section>
  );
}

export function DubSourceOptions({
  session,
  selected,
  locked,
  sourceName,
  speakersRow,
  subtitleControl,
  onChooseCaptions,
}: Props) {
  const { t, i18n } = useTranslation();
  const targetName = languageOptions([session.target], i18n.language, t('languagePicker.auto'))[0]?.label ?? session.target;
  const translatedInput = useRef<HTMLInputElement>(null);
  const { media, captions, step, separateBackground, subtitlesInTarget, narrationWanted } =
    selected;
  const option = (
    name: string,
    value: boolean,
    checked: boolean,
    title: string,
    hint: string,
    change: () => void,
  ) => (
    <label
      className={cn(
        'flex cursor-pointer items-start gap-2 rounded-lg border p-3 text-xs',
        checked ? 'border-primary/50 bg-primary/5' : 'border-border/50 bg-background/30',
      )}
    >
      <input
        type="radio"
        name={name}
        value={String(value)}
        checked={checked}
        disabled={locked}
        onChange={change}
        className="mt-0.5 accent-primary"
      />
      <span>
        <span className="block font-medium">{title}</span>
        <span className="mt-1 block text-muted-foreground">{hint}</span>
      </span>
    </label>
  );
  return (
    <>
      {step === 1 && (
        <div className="space-y-2">
          <p className="break-all text-xs text-emerald-600 dark:text-emerald-400">
            ✓ {media?.name}
          </p>
          <p className="text-xs text-muted-foreground">{t('dub.flow_no_processing')}</p>
          <h3 className="text-sm font-medium">{t('dub.flow_subtitles')}</h3>
          {option(
            'srt',
            true,
            selected.srtChoice === true,
            t('dub.import_srt'),
            t('dub.skip_asr_hint'),
            () => setDubInputSelection({ srtChoice: true }),
          )}
          {option(
            'srt',
            false,
            selected.srtChoice === false,
            t('nav.transcribe'),
            t('dub.transcribe_hint'),
            () =>
              setDubInputSelection({
                srtChoice: false,
                captions: undefined,
                translatedCaptions: undefined,
                subtitlesInTarget: false,
                srtLanguageChosen: false,
              }),
          )}
          {selected.srtChoice && subtitleControl}
          {captions && <p className="break-all text-xs">✓ {captions.name}</p>}
        </div>
      )}
      {(step === 1 || step === 2) && (
        <div className="space-y-2">
          <DubFieldRow label={t('dub.source_language')}>
            <LanguagePicker
              ariaLabel={t('dub.source_language')}
              value={sourceName}
              options={[t('dub.num_speakers_auto'), ...LANG_CODES.map((x) => x.label)]}
              disabled={locked}
              onValueChange={(value) => {
                setDubProduction({
                  sourceLanguage: LANG_CODES.find((x) => x.label === value)?.code,
                });
                setDubInputSelection({ srtLanguageChosen: false });
              }}
            />
          </DubFieldRow>
          <DubFieldRow label={t('dub.target_language')}>
            <LanguagePicker
              ariaLabel={t('dub.target_language')}
              value={session.target}
              options={TRANSLATION_TARGET_LABELS}
              disabled={locked}
              onValueChange={(value) => {
                setDubTarget(value);
                setDubInputSelection({ srtLanguageChosen: false });
              }}
            />
          </DubFieldRow>
          {selected.srtChoice === false && speakersRow}
        </div>
      )}
      {step === 2 && (
        <div className="space-y-2">
          <SrtFileBox
            title={t('dub.srt_original_box')}
            hint={t('dub.srt_original_hint')}
            name={captions?.name}
            action={
              onChooseCaptions && (
                <Button size="xs" variant="outline" disabled={locked} onClick={onChooseCaptions}>
                  {t('dub.srt_change_file')}
                </Button>
              )
            }
          />
          <h3 className="text-sm font-medium">{t('dub.flow_srt_language')}</h3>
          {option(
            'srtLanguage',
            false,
            selected.srtLanguageChosen === true && !subtitlesInTarget,
            t('dub.flow_srt_original', { language: sourceName }),
            t('dub.srt_source_hint'),
            () => setDubInputSelection({ subtitlesInTarget: false, srtLanguageChosen: true }),
          )}
          {option(
            'srtLanguage',
            true,
            selected.srtLanguageChosen === true && subtitlesInTarget === true,
            t('dub.flow_srt_target', { language: targetName }),
            t('dub.srt_target_hint', { language: targetName }),
            () =>
              setDubInputSelection({
                translatedCaptions: undefined,
                subtitlesInTarget: true,
                srtLanguageChosen: true,
              }),
          )}
          {(media || (session.jobId && !session.subtitleOnly)) && !subtitlesInTarget && (
            <SrtFileBox
              title={t('dub.srt_translated_box', { language: targetName })}
              hint={t('dub.srt_translated_hint', { language: targetName })}
              name={selected.translatedCaptions?.name}
              clear={
                <Button
                  size="xs"
                  variant="ghost"
                  disabled={locked}
                  onClick={() => setDubInputSelection({ translatedCaptions: undefined })}
                >
                  {t('common.clear')}
                </Button>
              }
              action={
                <>
                  <input
                    ref={translatedInput}
                    type="file"
                    accept=".srt,application/x-subrip"
                    aria-label={t('dub.srt_translated_box', { language: targetName })}
                    disabled={locked}
                    className="hidden"
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      event.target.value = '';
                      // A translated file means the original holds the spoken language.
                      if (file)
                        setDubInputSelection({
                          translatedCaptions: file,
                          subtitlesInTarget: false,
                          srtLanguageChosen: true,
                        });
                    }}
                  />
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={locked}
                    onClick={() => translatedInput.current?.click()}
                  >
                    {t(
                      selected.translatedCaptions
                        ? 'dub.srt_change_file'
                        : 'dub.srt_choose_translated',
                    )}
                  </Button>
                </>
              }
            />
          )}
        </div>
      )}
      {step === 3 && (
        <div className="space-y-2">
          <h3 className="text-sm font-medium">{t('dub.keep_background')}</h3>
          {option(
            'background',
            false,
            separateBackground === false,
            t('dub.flow_background_no'),
            t('dub.keep_background_hint'),
            () => setDubInputSelection({ separateBackground: false }),
          )}
          {option(
            'background',
            true,
            separateBackground !== false,
            t('dub.flow_background_yes'),
            t('dub.flow_background_cost'),
            () => setDubInputSelection({ separateBackground: true }),
          )}
        </div>
      )}
      {step === 4 && (
        <div className="space-y-2">
          <h3 className="text-sm font-medium">{t('dub.flow_script')}</h3>
          {option(
            'script',
            true,
            narrationWanted === true,
            t('dub.narration_prepare'),
            t('dub.narration_intro'),
            () => setDubInputSelection({ narrationWanted: true }),
          )}
          {narrationWanted && (
            <p className="text-xs text-warning">{t('dub.narration_active_hint')}</p>
          )}
          {option(
            'script',
            false,
            !narrationWanted,
            t('dub.narration_use_captions'),
            t('dub.flow_individual_hint'),
            () => setDubInputSelection({ narrationWanted: false }),
          )}
          <p className="text-xs text-muted-foreground">{t('dub.narration_need_text')}</p>
        </div>
      )}
    </>
  );
}
