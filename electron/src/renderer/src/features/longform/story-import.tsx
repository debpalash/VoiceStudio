import { ChevronRightIcon, FileUpIcon, ListIcon, WandSparklesIcon, XIcon } from 'lucide-react';
import { useDeferredValue, useMemo, useState, type DragEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { buildAutoCast } from '@shared/utils/autoCast';
import { Button } from '@/components/ui/button';
import { Kbd } from '@/components/ui/kbd';
import { cn } from '@/lib/utils';
import { castColor } from './cast-color';
import { quoteCount } from './character-detect';
import { DetectOffer, DetectStage, useDetection } from './character-detect-ui';
import type { VoiceProfile } from './character-voices';
import { SplitPresetPicker } from './split-preset-picker';
import { splitStoryText, type SplitMode } from '@shared/utils/splitStoryText';
import type { Character, Draft, Line } from './longform-session';

/** Speaker chips shown before the rest collapse into "+N". */
const SHOWN_SPEAKERS = 6;
/** The script formats auto-cast understands, shown as examples. */
/**
 * The script formats auto-cast reads, with a line in the reader's language.
 * Speaker tags and screenplay names work in any language; prose attribution
 * (`said Mara`) only knows English dialogue verbs, so it is shown in English.
 */
export function formatExamples(line: string, language: string) {
  const examples = [`[Mara] ${line}`, `MARA: ${line}`];
  if (language.startsWith('en')) examples.push('“Hello,” Mara said.');
  return examples;
}
const MAC = typeof navigator !== 'undefined' && /Mac|iP(hone|ad)/.test(navigator.platform);
const TEXT_FILE = /\.(txt|md|srt|vtt|epub|pdf)$/i;

/** What pasting `script` would add, worked out as the user types. */
export function scriptPreview(
  script: string,
  cast: Draft['cast'],
  profiles: readonly { id: string }[],
  preset: SplitMode,
  charLimit: number,
) {
  if (!script.trim()) return null;
  const cast_ = buildAutoCast(script, cast, [...profiles]);
  return {
    cast: cast_,
    speakers: cast_.speakers.map((name) => {
      const member = cast_.cast.find((c) => c.name.toLowerCase() === name.toLowerCase());
      return { name, color: member ? castColor(cast_.cast, member.id) : undefined };
    }),
    narrated: cast_.speakers.length === 1 && cast_.speakers[0].toLowerCase() === 'narrator',
    plainLines: splitStoryText(script, preset, charLimit).length,
    words: script.trim().split(/\s+/).length,
  };
}

/**
 * Turns pasted or dropped text into story lines: either cast (each speaker
 * found in the text gets a character and a voice) or plain lines split by
 * sentence, paragraph or chapter. Shows what each would add before it runs.
 */
export function StoryImport({
  draft,
  profiles,
  disabled,
  open,
  onOpenChange,
  preset,
  onPreset,
  charLimit,
  onCharLimit,
  onScript,
  onCast,
  onSplit,
  onDetected,
  onImportFile,
}: {
  draft: Draft;
  profiles: readonly VoiceProfile[];
  disabled: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  preset: SplitMode;
  onPreset: (preset: SplitMode) => void;
  charLimit: number;
  onCharLimit: (limit: number) => void;
  onScript: (text: string) => void;
  onCast: () => void;
  onSplit: () => void;
  /** A finished character detection, ready to join the story. */
  onDetected?: (result: { cast: Character[]; lines: Line[]; characters: number }) => void;
  onImportFile?: (file: File) => void;
}) {
  const { t, i18n } = useTranslation();
  const script = draft.importText;
  // Parsing a long paste on every keystroke would stall typing; the preview
  // follows a frame behind instead.
  const settled = useDeferredValue(script);
  const preview = useMemo(
    () => scriptPreview(settled, draft.cast, profiles, preset, charLimit),
    [settled, draft.cast, profiles, preset, charLimit],
  );
  const [dragging, setDragging] = useState(false);
  const run = useDetection(script);
  const quotes = useMemo(() => (onDetected ? quoteCount(settled) : 0), [settled, onDetected]);
  const empty = !script.trim();
  const blocked = disabled || empty;

  const fileFrom = (event: DragEvent) =>
    [...event.dataTransfer.files].find((file) => TEXT_FILE.test(file.name));
  const onDrop = (event: DragEvent) => {
    setDragging(false);
    const file = onImportFile && !disabled ? fileFrom(event) : undefined;
    if (!file) return;
    event.preventDefault();
    onImportFile?.(file);
  };

  return (
    <details
      data-slot="story-import"
      className="group studio-panel p-0"
      open={open || Boolean(run)}
      onToggle={(event) => onOpenChange(event.currentTarget.open)}
    >
      <summary className="flex cursor-pointer list-none items-center gap-3 rounded-[inherit] px-3 py-2.5 outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <ChevronRightIcon
          aria-hidden="true"
          className="size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-90"
        />
        <span className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
          <WandSparklesIcon className="size-3.5" aria-hidden="true" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-medium">{t('stories.importTitle')}</span>
          <span className="block truncate text-xs text-muted-foreground">
            {t('stories.importSubtitle')}
          </span>
        </span>
        {!open && !empty && (
          <span className="shrink-0 rounded-full bg-secondary px-2 py-0.5 text-[11px] text-muted-foreground">
            {t('stories.importPending')}
          </span>
        )}
      </summary>

      {run && onDetected ? (
        <div className="@container border-t border-border/50 p-3">
          <DetectStage
            run={run}
            draft={draft}
            profiles={profiles}
            disabled={disabled}
            onAdd={onDetected}
          />
        </div>
      ) : (
        <div className="space-y-3 border-t border-border/50 p-3">
          <div
            className="relative"
            onDragOver={(event) => {
              if (!onImportFile || disabled || !event.dataTransfer.types.includes('Files')) return;
              event.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={onDrop}
          >
            <textarea
              dir="auto"
              aria-label={t('stories.importTitle')}
              placeholder={t('stories.importPlaceholder')}
              className="min-h-36 w-full resize-y rounded-lg border border-border/60 bg-background/40 p-3 pb-7 text-sm leading-relaxed outline-none transition-colors placeholder:text-muted-foreground/70 focus-visible:border-ring focus-visible:ring-1 focus-visible:ring-ring"
              value={script}
              disabled={disabled}
              onChange={(event) => onScript(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !blocked) {
                  event.preventDefault();
                  onCast();
                }
              }}
            />
            {!empty && (
              <div className="pointer-events-none absolute inset-x-3 bottom-2 flex items-center justify-end gap-2 text-[11px] text-muted-foreground tabular-nums">
                {preview && t('stories.importWords', { words: preview.words.toLocaleString() })}
                <button
                  type="button"
                  className="pointer-events-auto inline-flex items-center gap-1 rounded px-1 hover:text-foreground disabled:opacity-50"
                  disabled={disabled}
                  onClick={() => onScript('')}
                >
                  <XIcon className="size-3" aria-hidden="true" />
                  {t('common.clear')}
                </button>
              </div>
            )}
            {dragging && (
              <div className="pointer-events-none absolute inset-0 flex items-center justify-center rounded-lg border-2 border-dashed border-primary bg-primary/10 text-sm font-medium text-primary">
                {t('stories.importDrop')}
              </div>
            )}
          </div>

          {empty ? (
            <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
              <span>{t('stories.importFormats')}</span>
              {formatExamples(t('stories.importExampleLine'), i18n.language).map((example) => (
                <code
                  key={example}
                  dir="ltr"
                  className="rounded-md border border-border/50 bg-background/40 px-1.5 py-0.5 font-mono text-[11px] text-foreground/80"
                >
                  {example}
                </code>
              ))}
              {onImportFile && (
                <label
                  className={cn(
                    'ms-auto inline-flex cursor-pointer items-center gap-1.5 rounded-md px-2 py-1 text-foreground/90 hover:bg-accent has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring',
                    disabled && 'pointer-events-none opacity-50',
                  )}
                >
                  <FileUpIcon className="size-3.5" aria-hidden="true" />
                  {t('stories.importOpenFile')}
                  <input
                    type="file"
                    className="sr-only"
                    accept=".txt,.md,.srt,.vtt,.epub,.pdf"
                    disabled={disabled}
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      event.target.value = '';
                      if (file) onImportFile(file);
                    }}
                  />
                </label>
              )}
            </div>
          ) : (
            preview && (
              <div
                data-slot="import-preview"
                aria-live="polite"
                className="flex flex-wrap items-center gap-1.5 text-xs"
              >
                <span className="text-muted-foreground">
                  {preview.narrated
                    ? t('stories.importNarrated')
                    : t('stories.importSpeakers', { count: preview.speakers.length })}
                </span>
                {!preview.narrated &&
                  preview.speakers.slice(0, SHOWN_SPEAKERS).map((speaker) => (
                    <span
                      key={speaker.name}
                      dir="auto"
                      className="inline-flex items-center gap-1 rounded-full border border-border/50 px-2 py-0.5"
                    >
                      <span
                        aria-hidden="true"
                        className="size-1.5 rounded-full bg-muted-foreground/50"
                        style={speaker.color ? { backgroundColor: speaker.color } : undefined}
                      />
                      {speaker.name}
                    </span>
                  ))}
                {!preview.narrated && preview.speakers.length > SHOWN_SPEAKERS && (
                  <span className="text-muted-foreground">
                    +{preview.speakers.length - SHOWN_SPEAKERS}
                  </span>
                )}
              </div>
            )
          )}

          {!empty && onDetected && (
            <DetectOffer script={script} quotes={quotes} disabled={disabled} />
          )}

          <div className="flex flex-wrap items-center gap-2 border-t border-border/40 pt-3">
            <Button
              size="sm"
              disabled={blocked}
              onClick={onCast}
              aria-keyshortcuts={MAC ? 'Meta+Enter' : 'Control+Enter'}
            >
              <WandSparklesIcon />
              {t('stories.autocast')}
              {preview && (
                <span
                  aria-hidden="true"
                  className="rounded bg-primary-foreground/15 px-1 text-[11px] tabular-nums"
                >
                  {preview.cast.tracks.length.toLocaleString()}
                </span>
              )}
            </Button>
            <Kbd className="hidden sm:inline-flex" aria-hidden="true">
              {MAC ? '⌘ ↵' : 'Ctrl ↵'}
            </Kbd>
            <span className="mx-1 hidden h-5 w-px bg-border/60 sm:block" aria-hidden="true" />
            <Button size="sm" variant="outline" disabled={blocked} onClick={onSplit}>
              <ListIcon />
              {t('stories.splitIntoTracks')}
              {preview && (
                <span
                  aria-hidden="true"
                  className="rounded bg-secondary px-1 text-[11px] tabular-nums text-muted-foreground"
                >
                  {preview.plainLines.toLocaleString()}
                </span>
              )}
            </Button>
            <SplitPresetPicker
              preset={preset}
              onPreset={onPreset}
              charLimit={charLimit}
              onCharLimit={onCharLimit}
              disabled={disabled}
            />
          </div>
          <p className="text-[11px] leading-relaxed text-muted-foreground">
            {t('stories.importActionsHint')}
          </p>
        </div>
      )}
    </details>
  );
}
