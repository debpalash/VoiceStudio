import { emotionEdit } from './emotion-insert';
import { StoryStems } from './story-stems';
import { previewStoryLine } from './story-preview';
import { storyVoicesReady } from './story-inputs';
import { DEFAULT_SPLIT_MODE, splitStoryText, type SplitMode } from '@shared/utils/splitStoryText';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { buildAutoCast } from '@shared/utils/autoCast';
import { SAMPLE_STORY_CAST, SAMPLE_STORY_LINES, SAMPLE_STORY_NAME } from '@shared/data/sampleStory';
import { useTranslation } from 'react-i18next';
import {
  BookmarkPlusIcon,
  PlusIcon,
  SparklesIcon,
  UsersIcon,
  WandSparklesIcon,
} from 'lucide-react';
import { mergePronounCast, pronounCast } from './cast-cleanup';
import { IconAction } from './story-chips';
import {
  clipAt,
  formatLineTime,
  linesChangedSinceRender,
  linesInFailedChapters,
  timingContext,
  STORY_PLAYBACK,
} from './story-timeline-model';
import { noteSelectedStoryLine, trackOf, useStoryTimeline } from './story-timeline-data';
import { splitStoryLine, toggleMark } from './story-edit-tools';
import { StoryInspector } from './story-inspector';
import { StoryTagsMenu } from './story-tag-notes';
import { useEngines } from '@/hooks/use-engines';
import { usePlaybackValue } from '@/lib/audio/playback-clock';
import { MemoStoryBlock } from './story-block';
import { Button } from '@/components/ui/button';
import { StoryImport } from './story-import';
import { PipelineFailure } from '@/components/pipeline-failure';
import { describeError } from '@/lib/api/client';
import { reorder } from '@shared/utils/storyReorder';
import { isChapterLine } from '@shared/utils/storyExport';
import { canMergeStoryLines, mergeStoryLineWithNext } from './story-merge';
import type { Draft } from './longform-session';
import { revokeObjectUrl } from '@/lib/audio/object-url';
interface Props {
  draft: Draft;
  profiles: { id: string; name: string }[];
  disabled: boolean;
  canSynthesize?: boolean;
  onChange: (patch: Partial<Draft>) => void;
  onBusy?: (busy: boolean) => void;
  /** Loads a text file into the paste box (the page owns file reading). */
  onImportFile?: (file: File) => void;
}

function insertStoryToken(text: string, caret: number, token: string) {
  const before = text.slice(0, caret);
  const after = text.slice(caret);
  const left = before && !/\s$/.test(before) ? before + ' ' : before;
  const right = after && !/^\s/.test(after) ? ' ' + after : after;
  return left + token + right;
}

function applyInlineVoice(text: string, start: number, end: number, profileId: string) {
  const before = text.slice(0, start);
  const selected = text.slice(start, end);
  const after = text.slice(end);
  const token = `[voice:${profileId}]`;
  return selected
    ? `${before}${token}${selected}[voice:default]${after}`
    : `${before}${token}${after}`;
}
/**
 * Which lines name their speaker. Like a screenplay, a name is shown when the
 * speaker changes and again after each chapter heading; a run of lines by the
 * same speaker shows it once.
 */
export function speakerChangeFlags(lines: Draft['lines']) {
  // A sentinel, not null: legacy lines store `character: null`, and two such
  // lines in a row are the same speaker.
  const START = Symbol('start');
  let previous: string | undefined | null | typeof START = START;
  return lines.map((line) => {
    if (isChapterLine(line.text)) {
      previous = START;
      return false;
    }
    const changed = previous === START || (line.character ?? null) !== (previous ?? null);
    previous = line.character;
    return changed;
  });
}

export function StoryEditor({
  draft,
  profiles,
  disabled,
  canSynthesize = true,
  onChange,
  onBusy,
  onImportFile,
}: Props) {
  const { t } = useTranslation();
  const controller = useRef<AbortController | null>(null);
  const lineInputs = useRef(new Map<string, HTMLTextAreaElement>());
  // Line rows skip re-rendering when their own props are unchanged (a
  // keystroke in one line must not re-render 400 others), so their handlers
  // can be from an older render: they read the draft from here, never from
  // the render that created them.
  const latest = useRef(draft);
  useLayoutEffect(() => {
    latest.current = draft;
  });
  const [preview, setPreview] = useState<{ id: string; url: string } | null>(null);
  const [previewing, setPreviewing] = useState<string | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  useEffect(
    () => () => {
      if (preview) revokeObjectUrl(preview.url);
    },
    [preview],
  );
  useEffect(() => {
    setPreview(null);
  }, [
    draft.lines,
    draft.cast,
    draft.voice,
    draft.language,
    draft.voiceCast,
    draft.overrides,
    draft.globalSpeed,
  ]);
  const audition = async (line: Draft['lines'][number]) => {
    if (disabled || !canSynthesize || controller.current) return;
    const current = new AbortController();
    controller.current = current;
    setPreviewing(line.id);
    setPreviewError(null);
    onBusy?.(true);
    try {
      const blob = await previewStoryLine(latest.current, line, current.signal, profiles);
      if (!current.signal.aborted) setPreview({ id: line.id, url: URL.createObjectURL(blob) });
    } catch (cause) {
      if (!current.signal.aborted) setPreviewError(describeError(cause));
    } finally {
      if (controller.current === current) {
        controller.current = null;
        setPreviewing(null);
        onBusy?.(false);
      }
    }
  };
  const script = draft.importText;
  const setScript = (importText: string) => onChange({ importText });
  const [preset, setPreset] = useState<SplitMode>(DEFAULT_SPLIT_MODE);
  const [charLimit, setCharLimit] = useState(500);
  const [inputOpen, setInputOpen] = useState(Boolean(script));
  useEffect(() => {
    if (script) setInputOpen(true);
  }, [script]);
  const [notice, setNotice] = useState('');
  const autoCast = () => {
    const result = buildAutoCast(script, draft.cast, profiles);
    if (!result.tracks.length) {
      setNotice(t('stories.autocastEmpty'));
      return;
    }
    onChange({
      cast: result.cast,
      lines: [
        ...draft.lines,
        ...result.tracks.map((line) => ({
          ...line,
          id: crypto.randomUUID(),
          profileId: null,
        })),
      ],
    });
    setScript('');
    setInputOpen(false);
    setNotice(
      t('stories.autocastDone', {
        lines: result.tracks.length,
        count: result.speakers.length,
      }),
    );
  };
  const update = (id: string, patch: Partial<Draft['lines'][number]>) =>
    onChange({
      lines: latest.current.lines.map((line) => (line.id === id ? { ...line, ...patch } : line)),
    });
  const insertIntoLine = (line: Draft['lines'][number], token: string) => {
    const input = lineInputs.current.get(line.id);
    const caret = input?.selectionStart ?? line.text.length;
    const end = input?.selectionEnd ?? caret;
    const edit = token.startsWith('[emotion:') ? emotionEdit(line.text, caret, end, token) : null;
    const text = edit
      ? line.text.slice(0, caret) + edit.snippet + line.text.slice(end)
      : insertStoryToken(line.text, caret, token);
    update(line.id, { text });
    requestAnimationFrame(() => {
      const next = lineInputs.current.get(line.id);
      if (!next) return;
      const tokenStart = text.indexOf(token, Math.max(0, caret - 1));
      const nextCaret = edit?.caret ?? (tokenStart < 0 ? text.length : tokenStart + token.length);
      next.focus();
      next.setSelectionRange(nextCaret, nextCaret);
    });
  };
  const setInlineVoice = (line: Draft['lines'][number], profileId: string) => {
    const input = lineInputs.current.get(line.id);
    const start = input?.selectionStart ?? line.text.length;
    const end = input?.selectionEnd ?? start;
    const text = applyInlineVoice(line.text, start, end, profileId);
    update(line.id, { text });
    requestAnimationFrame(() => {
      const next = lineInputs.current.get(line.id);
      if (!next) return;
      const nextCaret = start + `[voice:${profileId}]`.length + (end - start);
      next.focus();
      next.setSelectionRange(nextCaret, nextCaret);
    });
  };
  const splitAtCaret = (id: string) => {
    const caret = lineInputs.current.get(id)?.selectionStart ?? 0;
    const lines = splitStoryLine(latest.current.lines, id, caret);
    if (lines) onChange({ lines });
  };
  const speakerChanges = speakerChangeFlags(draft.lines);
  const pronouns = pronounCast(draft.cast);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = draft.lines.find((line) => line.id === selectedId) ?? null;
  const { activeTts } = useEngines();
  // Tags from the menu above the script go into the current line, or the last one.
  const tagLine = selected ?? draft.lines.at(-1);
  const timeline = useStoryTimeline(draft);
  const changedLines = useMemo(
    () =>
      draft.output
        ? linesChangedSinceRender(
            draft.lines,
            draft.globalSpeed,
            draft.outputScript,
            timingContext(draft),
          )
        : new Set<string>(),
    [
      draft.output,
      draft.lines,
      draft.globalSpeed,
      draft.outputScript,
      draft.cast,
      draft.voice,
      draft.language,
    ],
  );
  // Lines whose chapter failed in the last render: Generate fills them in.
  const failedLines = useMemo(
    () =>
      draft.output
        ? linesInFailedChapters(
            draft.lines,
            draft.globalSpeed,
            draft.outputScript,
            draft.outputChapters,
            timingContext(draft),
          )
        : new Set<string>(),
    [
      draft.output,
      draft.lines,
      draft.globalSpeed,
      draft.outputScript,
      draft.outputChapters,
      draft.cast,
      draft.voice,
      draft.language,
    ],
  );
  const activeId = usePlaybackValue(STORY_PLAYBACK, (clock) =>
    // Only a measured timeline says which line the audio is on.
    draft.output && timeline.measured && clock.time > 0
      ? (clipAt(timeline.clips, clock.time)?.id ?? null)
      : null,
  );
  const add = (text = '') =>
    onChange({
      lines: [...draft.lines, { id: crypto.randomUUID(), text, profileId: null }],
    });
  const loadSample = () =>
    onChange({
      title: SAMPLE_STORY_NAME,
      projectId: null,
      cast: SAMPLE_STORY_CAST.map((character, index) => ({
        id: character.id,
        name: character.name,
        profileId: profiles.length ? profiles[index % profiles.length].id : null,
      })),
      lines: SAMPLE_STORY_LINES.map((line) => ({
        id: crypto.randomUUID(),
        character: line.character,
        text: line.text,
        profileId: null,
      })),
    });
  return (
    // Deliberately not min-h-0: the page column is what scrolls. A root that could
    // shrink would let a tall script spill over the pinned generate controls.
    <div data-slot="story-editor" className="@container/editor space-y-4 flex-1">
      {previewError && (
        <PipelineFailure fallback={previewError} onDismiss={() => setPreviewError(null)} />
      )}
      <StoryImport
        draft={draft}
        profiles={profiles}
        disabled={disabled}
        open={inputOpen}
        onOpenChange={setInputOpen}
        preset={preset}
        onPreset={setPreset}
        charLimit={charLimit}
        onCharLimit={setCharLimit}
        onScript={setScript}
        onCast={autoCast}
        onSplit={() => {
          const parts = splitStoryText(script, preset, charLimit);
          onChange({
            lines: [
              ...draft.lines,
              ...parts.map((text) => ({ id: crypto.randomUUID(), text, profileId: null })),
            ],
            importText: '',
          });
          setInputOpen(false);
          setNotice(t('stories.lines', { count: parts.length }));
        }}
        onDetected={(result) => {
          onChange({
            cast: result.cast,
            lines: [...draft.lines, ...result.lines],
            importText: '',
          });
          setInputOpen(false);
          setNotice(
            t('stories.detectAdded', {
              lines: result.lines.length.toLocaleString(),
              count: result.characters.toLocaleString(),
            }),
          );
        }}
        onImportFile={onImportFile}
      />
      {notice && (
        <p role="status" className="-mt-2 px-1 text-xs text-muted-foreground">
          {notice}
        </p>
      )}
      {pronouns.length > 0 && (
        <div
          data-slot="pronoun-cast"
          className="flex items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-500/8 px-3 py-1.5 text-xs"
        >
          <UsersIcon className="size-3.5 shrink-0 text-amber-500" aria-hidden="true" />
          <span className="min-w-0 flex-1">
            {t('stories.pronounCast', { names: pronouns.map((m) => m.name).join(', ') })}
          </span>
          <Button
            size="xs"
            variant="outline"
            disabled={disabled}
            onClick={() => {
              const fixed = mergePronounCast(draft);
              if (fixed) onChange(fixed);
            }}
          >
            <WandSparklesIcon />
            {t('stories.pronounCastFix')}
          </Button>
        </div>
      )}

      {draft.lines.length === 0 && (
        <div className="flex min-h-72 flex-col items-center justify-center rounded-2xl border border-border/60 bg-linear-to-b from-primary/8 to-card/40 px-5 py-8 text-center">
          <svg aria-hidden="true" viewBox="0 0 164 80" className="mb-4 w-40 max-w-full">
            {(
              [
                [12, 5, 'text-primary', [5, 12, 20, 9, 14, 6, 10, 4]],
                [62, 39, 'text-teal-600 dark:text-teal-300', [8, 14, 6, 11, 19, 12, 7, 4]],
              ] as const
            ).map(([x, y, color, levels]) => (
              <g key={x} transform={`translate(${x} ${y})`} className={color}>
                <rect width="90" height="34" rx="17" fill="currentColor" fillOpacity=".1" />
                <circle cx="17" cy="17" r="11" fill="currentColor" fillOpacity=".22" />
                <circle cx="17" cy="14" r="3" fill="currentColor" />
                <path d="M11 23a6 5 0 0 1 12 0Z" fill="currentColor" />
                {levels.map((height, index) => (
                  <rect
                    key={index}
                    x={36 + index * 6}
                    y={17 - height / 2}
                    width="3"
                    height={height}
                    rx="1.5"
                    fill="currentColor"
                  />
                ))}
              </g>
            ))}
          </svg>
          <h3 className="text-lg font-semibold tracking-tight">{t('stories.newStory')}</h3>
          <p className="mt-2 max-w-md text-sm leading-relaxed text-muted-foreground">
            {t('stories.emptyText')}
          </p>
          <div className="mt-5 flex flex-wrap justify-center gap-2">
            <Button
              variant="secondary"
              disabled={disabled}
              title={t('audiobook.load_sample_hint')}
              onClick={loadSample}
            >
              <SparklesIcon />
              {t('audiobook.load_sample')}
            </Button>
            <Button disabled={disabled} onClick={() => add()}>
              <PlusIcon />
              {t('stories.addFirst')}
            </Button>
          </div>
        </div>
      )}

      {draft.lines.length > 0 && (
        <div
          data-slot="story-workspace"
          className="@min-[40rem]/editor:grid @min-[40rem]/editor:grid-cols-[minmax(0,1fr)_15rem] @min-[40rem]/editor:items-start @min-[60rem]/editor:grid-cols-[minmax(0,1fr)_18rem]"
        >
          <div className="@container/script min-w-0 space-y-4 @min-[40rem]/editor:pe-3">
            {tagLine && (
              <StoryTagsMenu
                engine={activeTts}
                target={t('stories.lineOf', {
                  index: draft.lines.indexOf(tagLine) + 1,
                  count: draft.lines.length,
                })}
                disabled={disabled || isChapterLine(tagLine.text)}
                insert={(tag) => insertIntoLine(tagLine, tag)}
              />
            )}
            <div
              data-slot="story-script"
              className="space-y-1"
              onFocus={(event) => {
                const id = (event.target as HTMLElement)
                  .closest<HTMLElement>('[data-line-id]')
                  ?.getAttribute('data-line-id');
                if (id) {
                  setSelectedId(id);
                  noteSelectedStoryLine(id);
                }
              }}
              onKeyDown={(event) => {
                // Ctrl/⌘+B splits the line at its caret, like a blade at the playhead.
                if (
                  !(event.ctrlKey || event.metaKey) ||
                  event.altKey ||
                  event.shiftKey ||
                  event.key.toLowerCase() !== 'b'
                )
                  return;
                const id = (event.target as HTMLElement)
                  .closest<HTMLElement>('[data-line-id]')
                  ?.getAttribute('data-line-id');
                if (!id || disabled) return;
                event.preventDefault();
                splitAtCaret(id);
              }}
            >
              {draft.lines.map((line, index) => (
                <MemoStoryBlock
                  key={line.id}
                  line={line}
                  index={index}
                  count={draft.lines.length}
                  canMerge={canMergeStoryLines(line, draft.lines[index + 1]) && !previewing}
                  engine={activeTts}
                  showSpeaker={speakerChanges[index]}
                  start={formatLineTime(timeline.starts[index])}
                  active={activeId === line.id}
                  changed={changedLines.has(line.id)}
                  failed={failedLines.has(line.id)}
                  draft={draft}
                  profiles={profiles}
                  disabled={disabled}
                  canPreview={
                    canSynthesize && storyVoicesReady({ ...draft, lines: [line] }, profiles)
                  }
                  previewing={previewing === line.id}
                  previewUrl={preview?.id === line.id ? preview.url : null}
                  inputRef={(node) => {
                    if (node) lineInputs.current.set(line.id, node);
                    else lineInputs.current.delete(line.id);
                  }}
                  onUpdate={(patch) => update(line.id, patch)}
                  onPreview={() => void audition(line)}
                  onStopPreview={() => controller.current?.abort()}
                  onInsert={(token) => insertIntoLine(line, token)}
                  onInlineVoice={(profileId) => setInlineVoice(line, profileId)}
                  onMove={(direction) =>
                    onChange({
                      lines:
                        direction < 0
                          ? reorder(
                              latest.current.lines,
                              line.id,
                              latest.current.lines[index - 1].id,
                            )
                          : reorder(
                              latest.current.lines,
                              latest.current.lines[index + 1].id,
                              line.id,
                            ),
                    })
                  }
                  onRemove={() =>
                    onChange({ lines: latest.current.lines.filter((l) => l.id !== line.id) })
                  }
                  onSplit={() => splitAtCaret(line.id)}
                  onToggleMark={() =>
                    onChange({ lines: toggleMark(latest.current.lines, line.id) })
                  }
                  onMerge={() => {
                    if (disabled || controller.current) return;
                    const lines = mergeStoryLineWithNext(latest.current.lines, line.id);
                    if (lines) onChange({ lines });
                  }}
                />
              ))}
            </div>
            <div className="flex items-center gap-1">
              <Button variant="ghost" size="sm" disabled={disabled} onClick={() => add()}>
                <PlusIcon />
                {t('stories.addLine')}
              </Button>
              <IconAction
                size="icon-sm"
                label={t('stories.addChapter')}
                icon={BookmarkPlusIcon}
                disabled={disabled}
                onClick={() =>
                  add(
                    '# ' +
                      t('stories.chapterN', {
                        n: draft.lines.filter((line) => line.text.startsWith('# ')).length + 1,
                      }),
                  )
                }
              />
            </div>
          </div>
          <aside
            aria-label={t('stories.inspector')}
            data-slot="story-inspector"
            className="studio-scrollbar sticky top-0 hidden max-h-[calc(100dvh-7rem)] overflow-y-auto rounded-xl border border-foreground/15! bg-card/50 p-3 @min-[40rem]/editor:block"
          >
            <StoryInspector
              draft={draft}
              profiles={profiles}
              line={selected}
              clips={timeline.clips}
              disabled={disabled}
              canPreview={
                Boolean(selected) &&
                canSynthesize &&
                storyVoicesReady({ ...draft, lines: selected ? [selected] : [] }, profiles)
              }
              previewing={Boolean(selected) && previewing === selected?.id}
              trackOf={(character) => trackOf(draft.cast, character)}
              onUpdate={(patch) => selected && update(selected.id, patch)}
              onPreview={() => selected && void audition(selected)}
              onStopPreview={() => controller.current?.abort()}
            />
          </aside>
        </div>
      )}
      {draft.lines.length > 0 && (
        <StoryStems
          draft={draft}
          profiles={profiles}
          disabled={disabled || !canSynthesize}
          onBusy={onBusy}
        />
      )}
    </div>
  );
}
