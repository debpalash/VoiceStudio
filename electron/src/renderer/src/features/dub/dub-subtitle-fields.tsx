import { useId } from 'react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { useLanguageName } from '@/lib/use-language-name';
import { Button } from '@/components/ui/button';
import { dubInputSelection, setDubInputSelection } from './dub-input-selection';

/** Original and translated SRT inputs, each with its own labelled field (#4718). */
export function DubSubtitleFields({
  canPair,
  locked,
  target,
}: {
  canPair: boolean;
  locked: boolean;
  target: string;
}) {
  const hintId = useId();
  const { t } = useTranslation();
  const languageName = useLanguageName();
  const selected = useStore(dubInputSelection, (state) => state);
  const { captions, subtitlesInTarget } = selected;
  const pickSubtitle = (file: File, translated: boolean) => {
    const primaryIsTranslated = subtitlesInTarget === true;
    // A dropped file whose role is not yet confirmed is kept as the original
    // when the user picks its translation, instead of being replaced.
    const original =
      !primaryIsTranslated && (selected.srtLanguageChosen || translated) ? captions : undefined;
    const translation = primaryIsTranslated ? captions : selected.translatedCaptions;
    const nextOriginal = translated ? original : file;
    const nextTranslation = translated ? file : translation;
    const paired = canPair && nextOriginal && nextTranslation;
    if (!canPair && (translated ? original : translation)) return;
    setDubInputSelection({
      captions: paired ? nextOriginal : file,
      translatedCaptions: paired ? nextTranslation : undefined,
      subtitlesInTarget: !paired && translated,
      srtChoice: true,
      srtLanguageChosen: true,
      step: 2,
    });
  };
  return (
    <div className="grid gap-3 sm:grid-cols-2" data-slot="dub-subtitle-fields">
      {([false, true] as const).map((translated) => {
        const label = translated ? 'dub.srt_translated_file' : 'dub.srt_original_file';
        const filename = translated
          ? (subtitlesInTarget ? captions : selected.translatedCaptions)?.name
          : selected.srtLanguageChosen && !subtitlesInTarget
            ? captions?.name
            : undefined;
        const otherRoleSelected =
          selected.srtLanguageChosen &&
          captions &&
          (translated ? !subtitlesInTarget : subtitlesInTarget === true);
        return (
          <div key={label} className="min-w-0 space-y-1 rounded-lg border border-border/50 p-3">
            <label className="block text-xs font-medium">
              {t(label)}
              <input
                type="file"
                aria-describedby={hintId + label}
                accept=".srt,application/x-subrip"
                disabled={locked || (!canPair && Boolean(otherRoleSelected))}
                className="mt-1 block w-full min-w-0 text-xs"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  event.target.value = '';
                  if (file) pickSubtitle(file, translated);
                }}
              />
            </label>
            <p id={hintId + label} className="text-xs text-muted-foreground">
              {translated
                ? t('dub.srt_target_hint', { language: languageName(target) })
                : t('dub.srt_source_hint')}
            </p>
            {filename && <p className="break-all text-xs">{filename}</p>}
            {((translated && selected.translatedCaptions) || (!canPair && filename)) && (
              <Button
                size="xs"
                variant="ghost"
                disabled={locked}
                aria-label={t('common.clear') + ': ' + filename}
                onClick={() =>
                  setDubInputSelection(
                    !canPair
                      ? {
                          captions: undefined,
                          translatedCaptions: undefined,
                          subtitlesInTarget: false,
                          srtChoice: undefined,
                          srtLanguageChosen: false,
                          step: 0,
                        }
                      : { translatedCaptions: undefined },
                  )
                }
              >
                {t('common.clear')}
              </Button>
            )}
          </div>
        );
      })}
    </div>
  );
}
